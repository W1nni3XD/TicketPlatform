from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.routers.auth import require_organizer, get_current_user
from app.services import tickets as ticket_service

router = APIRouter(prefix="/tickets", tags=["tickets"])


@router.get("/public-key")
def ticket_public_key():
    """Открытый ключ Ed25519 для автономной проверки QR-кодов контролёром."""
    return {"algorithm": "Ed25519", "public_key": ticket_service.public_key_b64()}


# ── GET /tickets/pdf — PDF-билеты заказа (по номеру билета и email покупателя) ──
@router.get("/pdf")
def ticket_pdf(ticket_number: str, email: str, db: Session = Depends(get_db)):
    ticket = db.query(models.Ticket).filter(models.Ticket.ticket_number == ticket_number).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")
    order = db.query(models.Order).filter(models.Order.id == ticket.order_id).first()
    buyer = db.query(models.User).filter(models.User.id == order.buyer_id).first()
    if not buyer or buyer.email.lower() != email.lower():
        raise HTTPException(status_code=403, detail="Email не совпадает с данными заказа")
    if order.status != "paid":
        raise HTTPException(status_code=400, detail="Заказ не оплачен")

    event = db.query(models.Event).filter(models.Event.id == order.event_id).first()
    venue = db.query(models.Venue).filter(models.Venue.id == event.venue_id).first()
    items = []
    for t in db.query(models.Ticket).filter(models.Ticket.order_id == order.id).order_by(models.Ticket.id).all():
        seat = db.query(models.Seat).filter(models.Seat.id == t.seat_id).first()
        price = float(event.price_vip if seat.zone == "VIP" else event.price_standard or 0)
        items.append({
            "event_title": event.title,
            "event_date":  event.event_date.strftime("%d.%m.%Y %H:%M"),
            "venue":       f"{venue.city}, {venue.name}",
            "row": seat.row_number, "seat": seat.seat_number, "zone": seat.zone,
            "buyer": buyer.email, "price": price, "ticket_number": t.ticket_number,
            "qr": ticket_service.qr_payload(t.ticket_number, t.event_id, t.seat_id),
        })
    pdf = ticket_service.build_pdf(items)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{ticket_number}.pdf"'})


@router.get('/mine')
def my_tickets(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    rows = (db.query(models.Ticket, models.Event, models.Venue, models.Seat)
            .join(models.Order, models.Ticket.order_id == models.Order.id)
            .join(models.Event, models.Ticket.event_id == models.Event.id)
            .join(models.Venue, models.Event.venue_id == models.Venue.id)
            .join(models.Seat, models.Ticket.seat_id == models.Seat.id)
            .filter(models.Order.buyer_id == user.id, models.Order.status == 'paid')
            .order_by(models.Event.event_date.desc(), models.Ticket.id.desc()).all())
    return [{'id': t.id, 'number': t.ticket_number, 'status': t.status,
             'event': e.title, 'date': e.event_date.isoformat(),
             'venue': v.name, 'city': v.city, 'row': s.row_number,
             'seat': s.seat_number, 'zone': s.zone} for t, e, v, s in rows]


@router.get('/mine/{ticket_id}/pdf')
def my_ticket_pdf(ticket_id: int, db: Session = Depends(get_db),
                  user: models.User = Depends(get_current_user)):
    ticket = (db.query(models.Ticket).join(models.Order, models.Ticket.order_id == models.Order.id)
              .filter(models.Ticket.id == ticket_id, models.Order.buyer_id == user.id,
                      models.Order.status == 'paid').first())
    if not ticket:
        raise HTTPException(status_code=404, detail='Билет не найден')
    return ticket_pdf(ticket.ticket_number, user.email, db)


# ── POST /tickets/validate — проверка билета на входе ──
class ValidateRequest(BaseModel):
    payload: str     # содержимое QR-кода


@router.post("/validate")
def validate_ticket(data: ValidateRequest, db: Session = Depends(get_db),
                    user: models.User = Depends(require_organizer)):
    parsed = ticket_service.verify_payload(data.payload)
    if not parsed:
        raise HTTPException(status_code=400, detail="Недействительный QR-код: подпись не совпадает")
    number, event_id, seat_id = parsed

    ticket = db.query(models.Ticket).filter(models.Ticket.ticket_number == number).first()
    if not ticket or ticket.event_id != event_id or ticket.seat_id != seat_id:
        raise HTTPException(status_code=404, detail="Билет не найден")
    order = db.query(models.Order).filter(models.Order.id == ticket.order_id).first()
    if order.status != "paid" or ticket.status == "cancelled":
        raise HTTPException(status_code=400, detail="Билет аннулирован (возврат или отмена)")

    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if user.role != "admin" and event.organizer_id != user.id:
        raise HTTPException(status_code=403, detail="Билет на мероприятие другого организатора")
    seat = db.query(models.Seat).filter(models.Seat.id == seat_id).first()
    info = {"ticket_number": number, "event_title": event.title,
            "seat": f"Ряд {seat.row_number}, место {seat.seat_number}", "zone": seat.zone}

    # Атомарная отметка: только один из одновременных сканов получит rowcount == 1
    res = db.execute(update(models.Ticket)
                     .where(models.Ticket.id == ticket.id, models.Ticket.status == "valid")
                     .values(status="used", used_at=datetime.now()))
    db.commit()
    if res.rowcount != 1:
        db.refresh(ticket)
        raise HTTPException(status_code=409, detail={
            "message": "Билет уже использован",
            "used_at": ticket.used_at.isoformat() if ticket.used_at else None, **info})
    return {"message": "Проход разрешён", **info}
