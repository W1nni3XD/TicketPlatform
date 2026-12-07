import secrets
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.routers.auth import require_admin
from app.routers.sales import channel_counts, ensure_default_channels, promote_queue
from app.services import antifraud
from app.services.holds import (EXTEND_MINUTES, MAX_EXTENSIONS, active_holds,
                                cleanup_expired, new_expiry)

router = APIRouter(prefix="/holds", tags=["holds"])

MAX_SEATS = 6


class HoldSeat(BaseModel):
    row:  int
    seat: int


class HoldCreate(BaseModel):
    event_id:   int
    seats:      List[HoldSeat]
    hold_token: Optional[str] = None   # если передан — прежний резерв заменяется новым
    email:      Optional[str] = ""
    channel_code: str = "site"
    queue_token: Optional[str] = None
    interaction_delay_ms: int = 0
    mouse_events: int = 0
    key_events: int = 0


def _state(token: str, holds):
    exp = min(h.expires_at for h in holds)
    return {
        "hold_token":   token,
        "expires_at":   exp.isoformat(),
        "seconds_left": max(0, int((exp - datetime.now()).total_seconds())),
        "extensions":   max(h.extensions for h in holds),
        "extensions_left": MAX_EXTENSIONS - max(h.extensions for h in holds),
        "seat_ids":     [h.seat_id for h in holds],
    }


@router.post("/")
def create_hold(data: HoldCreate, request: Request, db: Session = Depends(get_db)):
    """Атомарное резервирование выбранных мест на 10 минут (всё или ничего)."""
    if not data.seats:
        raise HTTPException(status_code=400, detail="Не выбрано ни одного места")
    if len(data.seats) > MAX_SEATS:
        raise HTTPException(status_code=400, detail=f"Не более {MAX_SEATS} мест за раз")
    if len({(s.row, s.seat) for s in data.seats}) != len(data.seats):
        raise HTTPException(status_code=400, detail="Одно и то же место выбрано дважды")

    event = db.query(models.Event).filter(models.Event.id == data.event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    if event.status != "active" or (event.event_date and event.event_date < datetime.now()):
        raise HTTPException(status_code=400, detail="Продажа билетов на это мероприятие закрыта")
    if event.sales_start_at and event.sales_start_at > datetime.now():
        raise HTTPException(status_code=403, detail="Продажи ещё не начались")

    # Антифрод: оценка риска до выдачи резерва
    risk = antifraud.assess(db, request, data.email or "", "hold", len(data.seats), event_id=event.id,
                            delay_ms=data.interaction_delay_ms, mouse_events=data.mouse_events,
                            key_events=data.key_events)
    if risk["decision"] == "block":
        raise HTTPException(status_code=429,
                            detail="Слишком много попыток. Подтвердите, что вы не робот, и повторите позже.")
    if risk["decision"] == "limit":
        raise HTTPException(status_code=400, detail="При усиленной проверке доступно не более 4 билетов")

    # Освобождаем просроченные резервы и прежний резерв этого же покупателя
    cleanup_expired(db)
    # Сериализуем проверки остатка квоты для одного события на PostgreSQL.
    db.query(models.Event).filter(models.Event.id == event.id).with_for_update().first()
    ensure_default_channels(db, event)
    db.query(models.Event).filter(models.Event.id == event.id).with_for_update().first()
    channel = db.query(models.SalesChannel).filter_by(event_id=event.id, code=data.channel_code, enabled=True).first()
    if not channel:
        raise HTTPException(status_code=400, detail="Канал продаж не найден или отключён")
    if event.waiting_room_enabled:
        entry = db.query(models.QueueEntry).filter_by(queue_token=data.queue_token, event_id=event.id,
                                                      status="admitted").first() if data.queue_token else None
        if not entry or not entry.expires_at or entry.expires_at < datetime.now():
            raise HTTPException(status_code=429, detail="Сначала получите пропуск в виртуальной очереди")
    token = data.hold_token or secrets.token_urlsafe(24)
    db.query(models.SeatHold).filter(
        models.SeatHold.hold_token == token, models.SeatHold.status == "HELD"
    ).update({"status": "RELEASED"})

    quota = db.query(models.ChannelQuota).filter_by(event_id=event.id, channel_id=channel.id).first()
    sold_count, held_count = channel_counts(db, event.id, channel.id)
    if not quota or len(data.seats) > quota.quota - sold_count - held_count:
        raise HTTPException(status_code=409, detail="В этом канале закончилась квота билетов")

    seat_objs = []
    for item in data.seats:
        seat = db.query(models.Seat).filter(
            models.Seat.venue_id == event.venue_id,
            models.Seat.row_number == item.row,
            models.Seat.seat_number == item.seat).first()
        if not seat:
            raise HTTPException(status_code=400, detail=f"Места ряд {item.row}, место {item.seat} нет в зале")
        sold = db.query(models.OrderSeat).filter(
            models.OrderSeat.event_id == event.id, models.OrderSeat.seat_id == seat.id).first()
        if sold:
            db.rollback()
            raise HTTPException(status_code=409, detail=f"Место ряд {item.row}, место {item.seat} уже продано")
        seat_objs.append(seat)

    expires = new_expiry()
    try:
        for seat in seat_objs:
            db.add(models.SeatHold(event_id=event.id, seat_id=seat.id, hold_token=token,
                                   status="HELD", expires_at=expires, channel_id=channel.id))
        db.commit()   # уникальный индекс по активным резервам отсекает гонку
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Место только что занято другим покупателем")
    return _state(token, active_holds(db, token))


@router.get("/risk-events")
def risk_events(limit: int = 50, db: Session = Depends(get_db), admin=Depends(require_admin)):
    rows = db.query(models.RiskEvent).order_by(models.RiskEvent.id.desc()).limit(min(limit, 200)).all()
    return [{"id": r.id, "ip": r.ip_address, "action": r.action, "email": r.email, "score": r.score,
             "decision": r.decision, "reasons": r.reasons,
             "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]


@router.get("/{token}")
def get_hold(token: str, db: Session = Depends(get_db)):
    cleanup_expired(db)
    holds = active_holds(db, token)
    if not holds:
        raise HTTPException(status_code=410, detail="Время бронирования истекло")
    return _state(token, holds)


@router.post("/{token}/extend")
def extend_hold(token: str, db: Session = Depends(get_db)):
    """Продление резерва на 2 минуты, не более 3 раз."""
    cleanup_expired(db)
    holds = active_holds(db, token)
    if not holds:
        raise HTTPException(status_code=410, detail="Время бронирования истекло")
    if max(h.extensions for h in holds) >= MAX_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Лимит продлений исчерпан")
    new_exp = max(h.expires_at for h in holds) + timedelta(minutes=EXTEND_MINUTES)
    for h in holds:
        h.expires_at = new_exp
        h.extensions += 1
    db.query(models.Order).filter(models.Order.hold_token == token, models.Order.status == "pending")\
        .update({"payment_expires_at": new_exp})
    db.commit()
    return _state(token, active_holds(db, token))


@router.delete("/{token}")
def release_hold(token: str, db: Session = Depends(get_db)):
    n = db.query(models.SeatHold).filter(
        models.SeatHold.hold_token == token, models.SeatHold.status == "HELD"
    ).update({"status": "RELEASED"})
    db.commit()
    return {"message": "Резерв снят", "released": n}
