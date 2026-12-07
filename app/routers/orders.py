from datetime import datetime
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import List, Optional

from app.database import get_db
from app import models
from app.routers.auth import hash_password, require_organizer
from app.services import antifraud
from app.services.holds import active_holds, cleanup_expired
from app.services.payment import payment_provider

router = APIRouter(prefix="/orders", tags=["orders"])



# ── Схемы ──
class OrderCreate(BaseModel):
    event_id:        int
    user_email:      str
    user_name:       str
    user_phone:      str
    consent_personal_data: bool = False
    hold_token:      str                      # резерв мест, полученный в POST /holds/
    idempotency_key: Optional[str] = None     # повторный запрос с тем же ключом вернёт тот же заказ


def gen_ticket_number() -> str:
    """Уникальный непредсказуемый номер билета, например TCK-2026-9F3A12BC."""
    return f"TCK-{datetime.now().year}-{secrets.token_hex(4).upper()}"


def _price(event, seat) -> float:
    return float(event.price_vip if seat.zone == "VIP" else event.price_standard or 0)


# ── POST /orders/ — создать заказ в статусе «ожидает оплаты» ──
@router.post("/")
def create_order(data: OrderCreate, request: Request, db: Session = Depends(get_db)):
    # Идемпотентность: тот же ключ — тот же заказ
    if data.idempotency_key:
        prev = db.query(models.Order).filter(models.Order.idempotency_key == data.idempotency_key).first()
        if prev:
            return _order_response(db, prev)

    if "@" not in data.user_email or len(data.user_email) > 255:
        raise HTTPException(status_code=400, detail="Некорректный email")
    if not data.consent_personal_data:
        raise HTTPException(status_code=400, detail="Необходимо согласие на обработку персональных данных")

    event = db.query(models.Event).filter(models.Event.id == data.event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    if event.status != "active":
        raise HTTPException(status_code=400, detail="Продажа билетов на это мероприятие закрыта")

    cleanup_expired(db)
    holds = [h for h in active_holds(db, data.hold_token) if h.event_id == event.id]
    if not holds:
        raise HTTPException(status_code=410, detail="Время бронирования истекло. Выберите места заново.")
    if db.query(models.Order).filter(models.Order.hold_token == data.hold_token,
                                     models.Order.status == "pending").first():
        raise HTTPException(status_code=409, detail="Для этого резерва заказ уже создан")

    antifraud_check = antifraud.assess(db, request, data.user_email, "order", len(holds), event_id=event.id)
    if antifraud_check["decision"] == "block":
        raise HTTPException(status_code=429, detail="Заказ отклонён системой защиты. Повторите позже.")

    total = 0.0
    for h in holds:
        seat = db.query(models.Seat).filter(models.Seat.id == h.seat_id).first()
        total += _price(event, seat)

    user = db.query(models.User).filter(models.User.email == data.user_email).first()
    if not user:
        user = models.User(email=data.user_email, username="guest_" + secrets.token_hex(4),
                           password_hash=hash_password(secrets.token_urlsafe(24)),
                           role="buyer", city="", first_name=data.user_name, phone=data.user_phone)
        db.add(user)
        db.flush()
    else:
        if data.user_name:
            user.first_name = data.user_name
        if data.user_phone:
            user.phone = data.user_phone

    order = models.Order(buyer_id=user.id, event_id=event.id, total_price=total, status="pending",
                         payment_expires_at=min(h.expires_at for h in holds),
                         idempotency_key=data.idempotency_key, hold_token=data.hold_token,
                         channel_id=holds[0].channel_id, buyer_name=data.user_name, buyer_phone=data.user_phone)
    db.add(order)
    try:
        db.commit()
    except IntegrityError:      # одновременный повтор с тем же ключом
        db.rollback()
        prev = db.query(models.Order).filter(models.Order.idempotency_key == data.idempotency_key).first()
        if prev:
            return _order_response(db, prev)
        raise HTTPException(status_code=409, detail="Не удалось создать заказ")
    return _order_response(db, order)


def _order_response(db, order):
    tickets = [t.ticket_number for t in db.query(models.Ticket).filter(models.Ticket.order_id == order.id)
               .order_by(models.Ticket.id).all()]
    return {
        "message":      "Заказ создан",
        "order_id":     order.id,
        "status":       order.status,
        "order_number": tickets[0] if tickets else None,
        "tickets":      tickets,
        "total_price":  float(order.total_price),
        "expires_at":   order.payment_expires_at.isoformat() if order.payment_expires_at else None,
    }


# ── POST /orders/{id}/pay — оплата через платёжный шлюз ──
class PayRequest(BaseModel):
    email: str


@router.post("/{order_id}/pay")
def pay_order(order_id: int, data: PayRequest, db: Session = Depends(get_db)):
    order = db.query(models.Order).filter(models.Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    buyer = db.query(models.User).filter(models.User.id == order.buyer_id).first()
    if not buyer or buyer.email.lower() != data.email.lower():
        raise HTTPException(status_code=403, detail="Email не совпадает с данными заказа")

    if order.status == "paid":                      # идемпотентность: повторная оплата ничего не меняет
        return _order_response(db, order)
    cleanup_expired(db)
    db.refresh(order)
    if order.status != "pending":
        raise HTTPException(status_code=410 if order.status == "expired" else 400,
                            detail="Время бронирования истекло" if order.status == "expired"
                            else "Заказ нельзя оплатить")

    holds = active_holds(db, order.hold_token)
    if not holds:
        order.status = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="Время бронирования истекло")

    result = payment_provider.charge(order.id, float(order.total_price), buyer.email)
    if not result.success:
        # Компенсация неуспешной оплаты: отменяем заказ и сразу освобождаем места.
        order.status = "cancelled"
        db.query(models.SeatHold).filter(
            models.SeatHold.hold_token == order.hold_token,
            models.SeatHold.status == "HELD"
        ).update({"status": "RELEASED"})
        db.commit()
        raise HTTPException(status_code=402, detail=result.message)

    # Успешная оплата: резерв -> продажа. UNIQUE(seat_id, event_id) страхует от двойной продажи.
    try:
        order.status = "paid"
        for h in holds:
            h.status = "CONVERTED"
            db.add(models.OrderSeat(order_id=order.id, seat_id=h.seat_id,
                                    event_id=order.event_id, is_reserved=True))
            db.add(models.Ticket(order_id=order.id, seat_id=h.seat_id, event_id=order.event_id,
                                 ticket_number=gen_ticket_number(), status="valid"))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Одно из мест уже продано")
    return _order_response(db, order)


# ── GET /orders/ — заказы для дашборда (организатор видит только свои мероприятия) ──
@router.get("/")
def get_orders(db: Session = Depends(get_db), user: models.User = Depends(require_organizer)):
    query = db.query(models.Order)
    if user.role != "admin":
        query = query.join(models.Event, models.Event.id == models.Order.event_id)\
                     .filter(models.Event.organizer_id == user.id)
    result = []
    for o in query.order_by(models.Order.created_at.desc()).all():
        buyer = db.query(models.User).filter(models.User.id == o.buyer_id).first()
        event = db.query(models.Event).filter(models.Event.id == o.event_id).first()
        seats_count = db.query(models.OrderSeat).filter(models.OrderSeat.order_id == o.id).count()
        if o.status == "pending" and o.hold_token:
            seats_count = db.query(models.SeatHold).filter(models.SeatHold.hold_token == o.hold_token).count()
        result.append({
            "id":            o.id,
            "created_at":    o.created_at.isoformat() if o.created_at else None,
            "user_email":    buyer.email    if buyer else "—",
            "user_name":     buyer.username if buyer else "—",
            "event_id":      o.event_id,
            "event_title":   event.title    if event else "—",
            "tickets_count": seats_count,
            "total_price":   float(o.total_price),
            "is_paid":       o.status == "paid",
            "is_cancelled":  o.status in ("cancelled", "refunded", "expired"),
            "status":        o.status,
        })
    return result


# ── GET /orders/event/{event_id}/seats — занятые и удерживаемые места ──
@router.get("/event/{event_id}/seats")
def get_event_seats(event_id: int, hold_token: Optional[str] = None, db: Session = Depends(get_db)):
    cleanup_expired(db)
    result = []
    sold = (db.query(models.Seat)
              .join(models.OrderSeat, models.OrderSeat.seat_id == models.Seat.id)
              .join(models.Order, models.Order.id == models.OrderSeat.order_id)
              .filter(models.OrderSeat.event_id == event_id, models.Order.status == "paid").all())
    for s in sold:
        result.append({"row_number": s.row_number, "seat_number": s.seat_number,
                       "seat_type": s.zone, "status": "booked"})
    held = (db.query(models.Seat, models.SeatHold.hold_token)
              .join(models.SeatHold, models.SeatHold.seat_id == models.Seat.id)
              .filter(models.SeatHold.event_id == event_id, models.SeatHold.status == "HELD",
                      models.SeatHold.expires_at >= datetime.now()).all())
    for s, tok in held:
        if hold_token and tok == hold_token:
            continue          # свои места покупателю занятыми не показываем
        result.append({"row_number": s.row_number, "seat_number": s.seat_number,
                       "seat_type": s.zone, "status": "held"})
    return result


# ── GET /orders/find-by-ticket — поиск заказа по номеру билета ──
@router.get("/find-by-ticket")
def find_by_ticket(ticket_number: str, email: str, db: Session = Depends(get_db)):
    ticket = db.query(models.Ticket).filter(models.Ticket.ticket_number == ticket_number).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    order = db.query(models.Order).filter(models.Order.id == ticket.order_id).first()
    buyer = db.query(models.User).filter(models.User.id == order.buyer_id).first()
    if not buyer or buyer.email.lower() != email.lower():
        raise HTTPException(status_code=403, detail="Email не совпадает с данными заказа")
    if order.status != "paid":
        raise HTTPException(status_code=400, detail="Этот заказ не оплачен или уже возвращён")

    event = db.query(models.Event).filter(models.Event.id == order.event_id).first()
    seat  = db.query(models.Seat).filter(models.Seat.id == ticket.seat_id).first()
    venue = db.query(models.Venue).filter(models.Venue.id == event.venue_id).first() if event else None
    return {
        "order_id":      order.id,
        "ticket_number": ticket.ticket_number,
        "event_title":   event.title if event else "—",
        "event_date":    event.event_date.isoformat() if event else None,
        "venue":         (venue.city + ", " + venue.name) if venue else "—",
        "seat":          f"Ряд {seat.row_number}, место {seat.seat_number}" if seat else "—",
        "seat_type":     seat.zone if seat else "Стандарт",
        "total_price":   float(order.total_price),
        "buyer_email":   buyer.email,
        "status":        order.status,
    }


# ── POST /orders/cancel-by-ticket — возврат заказа ──
class CancelByTicketRequest(BaseModel):
    ticket_number: str
    email:         str


@router.post("/cancel-by-ticket")
def cancel_by_ticket(data: CancelByTicketRequest, db: Session = Depends(get_db)):
    ticket = db.query(models.Ticket).filter(models.Ticket.ticket_number == data.ticket_number).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    order = db.query(models.Order).filter(models.Order.id == ticket.order_id).first()
    buyer = db.query(models.User).filter(models.User.id == order.buyer_id).first()
    if not buyer or buyer.email.lower() != data.email.lower():
        raise HTTPException(status_code=403, detail="Email не совпадает с данными заказа")
    if order.status != "paid":
        raise HTTPException(status_code=400, detail="Заказ не оплачен или уже возвращён")
    if db.query(models.Ticket).filter(models.Ticket.order_id == order.id,
                                      models.Ticket.status == "used").first():
        raise HTTPException(status_code=400, detail="Билет уже использован, возврат невозможен")

    event = db.query(models.Event).filter(models.Event.id == order.event_id).first()
    if event and event.event_date and event.event_date < datetime.now():
        raise HTTPException(status_code=400, detail="Мероприятие уже прошло, возврат невозможен")

    order.status = "refunded"
    db.query(models.Ticket).filter(models.Ticket.order_id == order.id).update({"status": "cancelled"})
    # Освобождаем места: удаляем связь, иначе UNIQUE(seat_id, event_id) не даст продать место повторно
    db.query(models.OrderSeat).filter(models.OrderSeat.order_id == order.id).delete()
    db.commit()
    return {"message": "Возврат оформлен", "order_id": order.id, "ticket_number": data.ticket_number}
