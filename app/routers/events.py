from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime
from app.database import get_db
from app import models
from app.routers.auth import require_organizer

router = APIRouter(prefix="/events", tags=["events"])

class VenueInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    city: str = Field("", max_length=100)
    total_rows: int = Field(..., ge=1, le=50)
    seats_per_row: int = Field(..., ge=1, le=50)

class EventCreate(BaseModel):
    title:          str
    description:    Optional[str] = ""
    category:       Optional[str] = "Концерт"
    event_date:     datetime
    venue_id:       Optional[int] = None
    venue:          Optional[VenueInput] = None
    organizer_id:   Optional[int] = None   # игнорируется: организатор берётся из токена
    price_standard: float = Field(0, ge=0)
    price_vip:      float = Field(0, ge=0)
    duration_minutes: int = Field(120, ge=15, le=1440)
    sales_start_at: Optional[datetime] = None
    expected_rps: int = Field(100, ge=1, le=100000)
    demand_class: str = "normal"
    waiting_room_enabled: bool = False
    max_active_sessions: int = Field(500, ge=1, le=100000)
    queue_release_per_minute: int = Field(60, ge=1, le=10000)

class EventUpdate(BaseModel):
    title:          Optional[str] = None
    description:    Optional[str] = None
    category:       Optional[str] = None
    event_date:     Optional[datetime] = None
    price_standard: Optional[float] = Field(None, ge=0)
    price_vip:      Optional[float] = Field(None, ge=0)
    status:         Optional[str] = None
    duration_minutes: Optional[int] = Field(None, ge=15, le=1440)
    sales_start_at: Optional[datetime] = None
    expected_rps: Optional[int] = Field(None, ge=1, le=100000)
    demand_class: Optional[str] = None
    waiting_room_enabled: Optional[bool] = None
    max_active_sessions: Optional[int] = Field(None, ge=1, le=100000)
    queue_release_per_minute: Optional[int] = Field(None, ge=1, le=10000)

def _check_owner(event, user):
    """Организатор может менять только свои мероприятия; администратор — любые."""
    if user.role != "admin" and event.organizer_id != user.id:
        raise HTTPException(status_code=403, detail="Это мероприятие создано другим организатором")

def event_to_dict(event, db):
    """Конвертирует Event в словарь с city и venue_name для фронтенда"""
    venue = db.query(models.Venue).filter(models.Venue.id == event.venue_id).first()
    return {
        "id":             event.id,
        "title":          event.title,
        "description":    event.description or "",
        "category":       event.category or "Концерт",
        "event_date":     event.event_date.isoformat() if event.event_date else None,
        "venue_id":       event.venue_id,
        "venue_name":     venue.name    if venue else "—",
        "city":           venue.city    if venue else "—",
        "organizer_id":   event.organizer_id,
        "price_standard": float(event.price_standard or 0),
        "price_vip":      float(event.price_vip or 0),
        "status":         event.status,
        "duration_minutes": event.duration_minutes or 120,
        "sales_start_at": event.sales_start_at.isoformat() if event.sales_start_at else None,
        "expected_rps": event.expected_rps or 100,
        "demand_class": event.demand_class or "normal",
        "waiting_room_enabled": bool(event.waiting_room_enabled),
        "max_active_sessions": event.max_active_sessions or 500,
        "queue_release_per_minute": event.queue_release_per_minute or 60,
        "total_seats":    (venue.total_rows * venue.seats_per_row) if venue else 50
    }

# GET /events/ — все активные мероприятия
@router.get("/")
def get_events(category: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(models.Event).filter(models.Event.status == "active")
    if category:
        query = query.filter(models.Event.category == category)
    events = query.order_by(models.Event.event_date).all()
    return [event_to_dict(e, db) for e in events]

# GET /events/{id} — одно мероприятие
@router.get("/{event_id}")
def get_event(event_id: int, db: Session = Depends(get_db)):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    return event_to_dict(event, db)

# POST /events/ — создать мероприятие
@router.post("/")
def create_event(data: EventCreate, db: Session = Depends(get_db),
                 user: models.User = Depends(require_organizer)):
    if data.venue:
        venue = models.Venue(name=data.venue.name, city=data.venue.city, address="",
                             total_rows=data.venue.total_rows, seats_per_row=data.venue.seats_per_row,
                             created_by=user.id)
        db.add(venue)
        db.flush()
        for row in range(1, data.venue.total_rows + 1):
            for seat in range(1, data.venue.seats_per_row + 1):
                db.add(models.Seat(venue_id=venue.id, row_number=row, seat_number=seat,
                                   zone="VIP" if row <= 2 else "Стандарт"))
    else:
        venue = db.query(models.Venue).filter(models.Venue.id == data.venue_id).first()
        if not venue:
            raise HTTPException(status_code=404, detail="Зал не найден")

    event = models.Event(
        title          = data.title,
        description    = data.description,
        category       = data.category,
        event_date     = data.event_date,
        venue_id       = venue.id,
        organizer_id   = user.id,
        price_standard = data.price_standard,
        price_vip      = data.price_vip,
        status         = "active",
        duration_minutes = data.duration_minutes,
        sales_start_at = data.sales_start_at,
        expected_rps = data.expected_rps,
        demand_class = data.demand_class,
        waiting_room_enabled = data.waiting_room_enabled,
        max_active_sessions = data.max_active_sessions,
        queue_release_per_minute = data.queue_release_per_minute
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return {"message": "Мероприятие создано", "event_id": event.id}

# PATCH /events/{id}
@router.patch("/{event_id}")
def update_event(event_id: int, data: EventUpdate, db: Session = Depends(get_db),
                 user: models.User = Depends(require_organizer)):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    _check_owner(event, user)
    if data.status is not None and data.status not in ("active", "cancelled", "finished"):
        raise HTTPException(status_code=400, detail="Недопустимый статус мероприятия")
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(event, field, value)
    db.commit()
    db.refresh(event)
    return {"message": "Обновлено", "event_id": event.id}

# DELETE /events/{id}
@router.delete("/{event_id}")
def cancel_event(event_id: int, db: Session = Depends(get_db),
                 user: models.User = Depends(require_organizer)):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")
    _check_owner(event, user)
    event.status = "cancelled"
    db.commit()
    return {"message": "Мероприятие отменено"}