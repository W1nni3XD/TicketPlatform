from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app import models

router = APIRouter(tags=["seats"])

# Получить все места для мероприятия (для схемы зала)
@router.get("/events/{event_id}/seats")
def get_seats(event_id: int, db: Session = Depends(get_db)):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Мероприятие не найдено")

    seats = db.query(models.Seat).filter(
        models.Seat.venue_id == event.venue_id
    ).order_by(models.Seat.row_number, models.Seat.seat_number).all()

    paid_ids = {r[0] for r in db.query(models.OrderSeat.seat_id).join(
        models.Order, models.Order.id == models.OrderSeat.order_id
    ).filter(models.OrderSeat.event_id == event_id, models.Order.status == "paid").all()}
    occupied_ids = {r[0] for r in db.query(models.SeatHold.seat_id).filter(
        models.SeatHold.event_id == event_id, models.SeatHold.status == "HELD",
        models.SeatHold.expires_at >= datetime.now()).all()}

    result = []
    for seat in seats:
        if seat.id in paid_ids:
            status = "sold"
        elif seat.id in occupied_ids:
            status = "reserved"
        else:
            status = "free"

        result.append({
            "id":          seat.id,
            "row_number":  seat.row_number,
            "seat_number": seat.seat_number,
            "zone":        seat.zone,
            "status":      status,
            "price":       float(event.price_vip) if seat.zone == "VIP"
                           else float(event.price_standard)
        })

    return result