"""Логика временного резервирования мест (seat hold) на базе БД."""
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app import models

HOLD_MINUTES = 10        # срок резерва
EXTEND_MINUTES = 2       # на сколько продлевается резерв
MAX_EXTENSIONS = 3       # сколько раз можно продлить


def cleanup_expired(db: Session) -> dict:
    """Освобождает просроченные резервы и помечает просроченные неоплаченные заказы."""
    now = datetime.now()
    holds = db.execute(
        update(models.SeatHold)
        .where(models.SeatHold.status == "HELD", models.SeatHold.expires_at < now)
        .values(status="EXPIRED")
    ).rowcount
    orders = db.execute(
        update(models.Order)
        .where(models.Order.status == "pending",
               models.Order.payment_expires_at.is_not(None),
               models.Order.payment_expires_at < now)
        .values(status="expired")
    ).rowcount
    db.commit()
    return {"holds": holds, "orders": orders}


def active_holds(db: Session, token: str):
    now = datetime.now()
    return db.query(models.SeatHold).filter(
        models.SeatHold.hold_token == token,
        models.SeatHold.status == "HELD",
        models.SeatHold.expires_at >= now,
    ).all()


def new_expiry() -> datetime:
    return datetime.now() + timedelta(minutes=HOLD_MINUTES)
