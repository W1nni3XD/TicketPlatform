"""Квоты каналов продаж и виртуальная очередь на PostgreSQL."""
import secrets
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.routers.auth import require_organizer

router = APIRouter(prefix="/sales", tags=["sales"])
DEFAULT_CHANNELS = [
    ("site", "Сайт", 0.60, 0.0),
    ("box_office", "Касса площадки", 0.20, 0.0),
    ("partner_a", "Партнёрская платформа A", 0.10, 5.0),
    ("partner_b", "Партнёрская платформа B", 0.10, 5.0),
]


def _capacity(db: Session, event: models.Event) -> int:
    venue = db.query(models.Venue).filter(models.Venue.id == event.venue_id).first()
    return venue.total_rows * venue.seats_per_row if venue else 0


def ensure_default_channels(db: Session, event: models.Event):
    channels = db.query(models.SalesChannel).filter(models.SalesChannel.event_id == event.id).all()
    if channels:
        return channels
    capacity = _capacity(db, event)
    created = []
    remaining = capacity
    for i, (code, name, share, commission) in enumerate(DEFAULT_CHANNELS):
        amount = remaining if i == len(DEFAULT_CHANNELS) - 1 else int(capacity * share)
        remaining -= amount
        channel = models.SalesChannel(event_id=event.id, code=code, name=name,
                                      commission_percent=commission, enabled=True)
        db.add(channel)
        db.flush()
        db.add(models.ChannelQuota(event_id=event.id, channel_id=channel.id, quota=amount,
                                   min_quota=0, max_quota=capacity, locked=False))
        created.append(channel)
    db.commit()
    return created


def channel_counts(db: Session, event_id: int, channel_id: int):
    now = datetime.now()
    sold = (db.query(func.count(models.OrderSeat.id))
            .join(models.Order, models.Order.id == models.OrderSeat.order_id)
            .filter(models.Order.event_id == event_id, models.Order.channel_id == channel_id,
                    models.Order.status == "paid").scalar() or 0)
    held = (db.query(func.count(models.SeatHold.id))
            .filter(models.SeatHold.event_id == event_id, models.SeatHold.channel_id == channel_id,
                    models.SeatHold.status == "HELD", models.SeatHold.expires_at >= now).scalar() or 0)
    return sold, held


def _event(db: Session, event_id: int):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    return event


def _check_owner(event: models.Event, user: models.User):
    if user.role != "admin" and event.organizer_id != user.id:
        raise HTTPException(status_code=403, detail="Это мероприятие создано другим организатором")


def _channel_data(db: Session, event: models.Event):
    ensure_default_channels(db, event)
    result = []
    for channel in db.query(models.SalesChannel).filter(models.SalesChannel.event_id == event.id).order_by(models.SalesChannel.id):
        quota = db.query(models.ChannelQuota).filter(
            models.ChannelQuota.event_id == event.id,
            models.ChannelQuota.channel_id == channel.id).first()
        sold, held = channel_counts(db, event.id, channel.id)
        result.append({
            "id": channel.id, "code": channel.code, "name": channel.name,
            "commission_percent": float(channel.commission_percent or 0), "enabled": channel.enabled,
            "quota": quota.quota if quota else 0, "min_quota": quota.min_quota if quota else 0,
            "max_quota": quota.max_quota if quota else 0, "locked": quota.locked if quota else False,
            "sold": sold, "held": held,
            "available": max(0, (quota.quota if quota else 0) - sold - held),
        })
    return result


@router.get("/events/{event_id}/channels")
def get_channels(event_id: int, db: Session = Depends(get_db)):
    event = _event(db, event_id)
    return _channel_data(db, event)


class ChannelCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(..., min_length=2, max_length=100)
    quota: int = Field(0, ge=0)
    min_quota: int = Field(0, ge=0)
    max_quota: Optional[int] = Field(None, ge=0)
    commission_percent: float = Field(0, ge=0, le=100)


@router.post("/events/{event_id}/channels")
def create_channel(event_id: int, data: ChannelCreate, db: Session = Depends(get_db),
                   user: models.User = Depends(require_organizer)):
    event = _event(db, event_id)
    _check_owner(event, user)
    ensure_default_channels(db, event)
    if db.query(models.SalesChannel).filter_by(event_id=event_id, code=data.code).first():
        raise HTTPException(status_code=409, detail="Канал с таким кодом уже существует")
    capacity = _capacity(db, event)
    max_quota = data.max_quota if data.max_quota is not None else capacity
    if data.min_quota > data.quota or data.quota > max_quota:
        raise HTTPException(status_code=400, detail="Квота должна находиться между минимумом и максимумом")
    channel = models.SalesChannel(event_id=event_id, code=data.code, name=data.name,
                                 commission_percent=data.commission_percent)
    db.add(channel)
    db.flush()
    db.add(models.ChannelQuota(event_id=event_id, channel_id=channel.id, quota=data.quota,
                               min_quota=data.min_quota, max_quota=max_quota))
    db.add(models.QuotaChange(event_id=event_id, channel_id=channel.id, old_quota=0,
                              new_quota=data.quota, reason="Канал создан", changed_by=user.id))
    db.commit()
    return {"message": "Канал создан", "channel_id": channel.id}


class QuotaItem(BaseModel):
    channel_id: int
    quota: int = Field(..., ge=0)
    min_quota: int = Field(0, ge=0)
    max_quota: int = Field(..., ge=0)
    locked: bool = False


class QuotaUpdate(BaseModel):
    items: List[QuotaItem]


@router.put("/events/{event_id}/quotas")
def update_quotas(event_id: int, data: QuotaUpdate, db: Session = Depends(get_db),
                  user: models.User = Depends(require_organizer)):
    event = _event(db, event_id)
    _check_owner(event, user)
    ensure_default_channels(db, event)
    capacity = _capacity(db, event)
    channels = {c.id: c for c in db.query(models.SalesChannel).filter_by(event_id=event_id).all()}
    if len(data.items) != len(channels) or {i.channel_id for i in data.items} != set(channels):
        raise HTTPException(status_code=400, detail="Передайте квоты для всех каналов мероприятия")
    if sum(i.quota for i in data.items) != capacity:
        raise HTTPException(status_code=400, detail=f"Сумма квот должна равняться вместимости: {capacity}")
    for item in data.items:
        if item.min_quota > item.quota or item.quota > item.max_quota:
            raise HTTPException(status_code=400, detail="Квота выходит за заданные границы")
        sold, held = channel_counts(db, event_id, item.channel_id)
        if item.quota < sold + held:
            raise HTTPException(status_code=409, detail="Нельзя уменьшить квоту ниже числа проданных и удерживаемых мест")
    for item in data.items:
        quota = db.query(models.ChannelQuota).filter_by(event_id=event_id, channel_id=item.channel_id).first()
        old = quota.quota
        quota.quota, quota.min_quota, quota.max_quota, quota.locked = item.quota, item.min_quota, item.max_quota, item.locked
        if old != item.quota:
            db.add(models.QuotaChange(event_id=event_id, channel_id=item.channel_id, old_quota=old,
                                      new_quota=item.quota, reason="Изменено организатором", changed_by=user.id))
    db.commit()
    return {"message": "Квоты сохранены", "channels": _channel_data(db, event)}


@router.post("/events/{event_id}/optimize")
def optimize_quotas(event_id: int, db: Session = Depends(get_db),
                    user: models.User = Depends(require_organizer)):
    """Перераспределяет свободные места по продажам с поправкой на комиссию."""
    event = _event(db, event_id)
    _check_owner(event, user)
    rows = _channel_data(db, event)
    if not rows:
        raise HTTPException(status_code=400, detail="Нет каналов продаж")
    capacity = _capacity(db, event)
    locked_total = sum(r["quota"] for r in rows if r["locked"])
    adjustable = [r for r in rows if not r["locked"]]
    budget = capacity - locked_total
    if budget < 0 or not adjustable:
        raise HTTPException(status_code=400, detail="Невозможно перераспределить заданные квоты")
    weights = {}
    floors = {}
    caps = {}
    for row in adjustable:
        floor = max(row["min_quota"], row["sold"] + row["held"])
        cap = max(floor, row["max_quota"])
        floors[row["id"]] = floor
        caps[row["id"]] = cap
        speed = row["sold"] + 1
        weights[row["id"]] = speed / (1 + row["commission_percent"] / 100)
    if sum(floors.values()) > budget or sum(caps.values()) < budget:
        raise HTTPException(status_code=400, detail="Ограничения min/max не позволяют распределить всю вместимость")
    result = dict(floors)
    left = budget - sum(result.values())
    while left:
        active = [r for r in adjustable if result[r["id"]] < caps[r["id"]]]
        if not active:
            break
        weight_sum = sum(weights[r["id"]] for r in active)
        allocations = {r["id"]: max(1, int(left * weights[r["id"]] / weight_sum)) for r in active}
        moved = 0
        for row in active:
            key = row["id"]
            amount = min(left - moved, caps[key] - result[key], allocations[key])
            if amount > 0:
                result[key] += amount
                moved += amount
            if moved >= left:
                break
        if moved == 0:
            break
        left -= moved
    if left:
        raise HTTPException(status_code=400, detail="Не удалось распределить квоты с заданными ограничениями")
    for row in adjustable:
        quota = db.query(models.ChannelQuota).filter_by(event_id=event_id, channel_id=row["id"]).first()
        old = quota.quota
        new = result[row["id"]]
        quota.quota = new
        if old != new:
            db.add(models.QuotaChange(event_id=event_id, channel_id=row["id"], old_quota=old,
                                      new_quota=new, reason="Автоматическое перераспределение по темпу продаж и комиссии",
                                      changed_by=user.id))
    db.commit()
    return {"message": "Квоты перераспределены", "channels": _channel_data(db, event)}


@router.get("/events/{event_id}/quota-history")
def quota_history(event_id: int, db: Session = Depends(get_db),
                  user: models.User = Depends(require_organizer)):
    event = _event(db, event_id)
    _check_owner(event, user)
    rows = db.query(models.QuotaChange, models.SalesChannel.name).join(
        models.SalesChannel, models.SalesChannel.id == models.QuotaChange.channel_id
    ).filter(models.QuotaChange.event_id == event.id).order_by(models.QuotaChange.id.desc()).limit(100).all()
    return [{"channel": name, "old_quota": row.old_quota, "new_quota": row.new_quota,
             "reason": row.reason, "changed_at": row.changed_at.isoformat() if row.changed_at else None}
            for row, name in rows]


def promote_queue(db: Session, event: models.Event):
    if not event.waiting_room_enabled:
        return
    now = datetime.now()
    # Access is serialized through the event row on PostgreSQL.
    db.query(models.Event).filter(models.Event.id == event.id).with_for_update().first()
    db.query(models.QueueEntry).filter(models.QueueEntry.status == "admitted",
        models.QueueEntry.expires_at < now).update({"status": "expired"})
    active = db.query(models.QueueEntry).filter(
        models.QueueEntry.event_id == event.id, models.QueueEntry.status == "admitted",
        models.QueueEntry.expires_at >= now).count()
    slots = max(0, event.max_active_sessions - active)
    released_last_minute = db.query(models.QueueEntry).filter(
        models.QueueEntry.event_id == event.id, models.QueueEntry.status == "admitted",
        models.QueueEntry.admitted_at >= now - timedelta(minutes=1)).count()
    max_new = max(0, event.queue_release_per_minute - released_last_minute)
    entries = db.query(models.QueueEntry).filter(
        models.QueueEntry.event_id == event.id, models.QueueEntry.status == "waiting"
    ).order_by(models.QueueEntry.created_at, models.QueueEntry.id).limit(min(slots, max_new)).all()
    for entry in entries:
        entry.status = "admitted"
        entry.admitted_at = now
        entry.expires_at = now + timedelta(minutes=10)
    db.flush()


class QueueJoin(BaseModel):
    pass


@router.post("/events/{event_id}/queue")
def join_queue(event_id: int, db: Session = Depends(get_db)):
    event = _event(db, event_id)
    if not event.waiting_room_enabled:
        return {"status": "admitted", "queue_token": None, "position": 0}
    db.query(models.Event).filter(models.Event.id == event.id).with_for_update().first()
    token = secrets.token_urlsafe(24)
    db.add(models.QueueEntry(event_id=event_id, queue_token=token, status="waiting"))
    db.flush()
    promote_queue(db, event)
    db.commit()
    entry = db.query(models.QueueEntry).filter_by(queue_token=token).first()
    position = 0 if entry.status == "admitted" else db.query(models.QueueEntry).filter(
        models.QueueEntry.event_id == event_id, models.QueueEntry.status == "waiting",
        models.QueueEntry.created_at <= entry.created_at).count()
    return {"status": entry.status, "queue_token": token, "position": position,
            "expires_at": entry.expires_at.isoformat() if entry.expires_at else None}


@router.get("/queue/{queue_token}")
def queue_status(queue_token: str, db: Session = Depends(get_db)):
    entry = db.query(models.QueueEntry).filter_by(queue_token=queue_token).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Токен очереди не найден")
    event = _event(db, entry.event_id)
    promote_queue(db, event)
    db.commit()
    db.refresh(entry)
    position = 0 if entry.status == "admitted" else db.query(models.QueueEntry).filter(
        models.QueueEntry.event_id == event.id, models.QueueEntry.status == "waiting",
        models.QueueEntry.created_at <= entry.created_at).count()
    return {"status": entry.status, "position": position,
            "expires_at": entry.expires_at.isoformat() if entry.expires_at else None}


@router.post("/queue/{queue_token}/complete")
def complete_queue(queue_token: str, db: Session = Depends(get_db)):
    entry = db.query(models.QueueEntry).filter_by(queue_token=queue_token).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Токен очереди не найден")
    entry.status = "completed"
    event = _event(db, entry.event_id)
    promote_queue(db, event)
    db.commit()
    return {"message": "Сеанс завершён"}
