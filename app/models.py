from sqlalchemy import Column, Integer, String, Numeric, Boolean, Text, ForeignKey, TIMESTAMP, UniqueConstraint, Index, text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base

class User(Base):
    __tablename__ = "users"
    id            = Column(Integer, primary_key=True)
    email         = Column(String(255), unique=True, nullable=False)
    username      = Column(String(100), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role          = Column(String(20), default="buyer")
    city          = Column(String(100))
    first_name    = Column(String(100))
    phone         = Column(String(30))
    created_at    = Column(TIMESTAMP, server_default=func.now())

class Venue(Base):
    __tablename__ = "venues"
    id            = Column(Integer, primary_key=True)
    name          = Column(String(255), nullable=False)
    city          = Column(String(100))
    address       = Column(String(255))
    total_rows    = Column(Integer, nullable=False)
    seats_per_row = Column(Integer, nullable=False)
    created_by    = Column(Integer, ForeignKey("users.id"))

class Seat(Base):
    __tablename__ = "seats"
    id          = Column(Integer, primary_key=True)
    venue_id    = Column(Integer, ForeignKey("venues.id"), nullable=False)
    row_number  = Column(Integer, nullable=False)
    seat_number = Column(Integer, nullable=False)
    zone        = Column(String(50), default="Стандарт")
    __table_args__ = (UniqueConstraint("venue_id", "row_number", "seat_number"),)

class Event(Base):
    __tablename__ = "events"
    id             = Column(Integer, primary_key=True)
    title          = Column(String(255), nullable=False)
    description    = Column(Text)
    category       = Column(String(50))
    event_date     = Column(TIMESTAMP, nullable=False)
    venue_id       = Column(Integer, ForeignKey("venues.id"), nullable=False)
    organizer_id   = Column(Integer, ForeignKey("users.id"), nullable=False)
    price_standard = Column(Numeric(10,2), default=0)
    price_vip      = Column(Numeric(10,2), default=0)
    status         = Column(String(20), default="active")
    created_at     = Column(TIMESTAMP, server_default=func.now())
    duration_minutes = Column(Integer, default=120)
    sales_start_at = Column(TIMESTAMP)
    expected_rps   = Column(Integer, default=100)
    demand_class   = Column(String(30), default="normal")
    waiting_room_enabled = Column(Boolean, default=False)
    max_active_sessions  = Column(Integer, default=500)
    queue_release_per_minute = Column(Integer, default=60)

class Order(Base):
    __tablename__ = "orders"
    id          = Column(Integer, primary_key=True)
    buyer_id    = Column(Integer, ForeignKey("users.id"), nullable=False)
    event_id    = Column(Integer, ForeignKey("events.id"), nullable=False)
    total_price = Column(Numeric(10,2), nullable=False)
    status      = Column(String(20), default="pending")   # pending | paid | expired | cancelled | refunded
    created_at  = Column(TIMESTAMP, server_default=func.now())
    payment_expires_at = Column(TIMESTAMP)                  # до какого времени можно оплатить
    idempotency_key    = Column(String(64), unique=True)    # защита от повторной отправки заказа
    hold_token         = Column(String(64))                 # какой резерв мест относится к заказу
    channel_id         = Column(Integer, ForeignKey("sales_channels.id"))
    buyer_name         = Column(String(200))
    buyer_phone        = Column(String(30))
    consent_personal_data = Column(Boolean, nullable=False, default=False)

class OrderSeat(Base):
    __tablename__ = "order_seats"
    id          = Column(Integer, primary_key=True)
    order_id    = Column(Integer, ForeignKey("orders.id"), nullable=False)
    seat_id     = Column(Integer, ForeignKey("seats.id"), nullable=False)
    event_id    = Column(Integer, ForeignKey("events.id"), nullable=False)
    is_reserved = Column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("seat_id", "event_id"),)

class Ticket(Base):
    __tablename__ = "tickets"
    id            = Column(Integer, primary_key=True)
    order_id      = Column(Integer, ForeignKey("orders.id"), nullable=False)
    seat_id       = Column(Integer, ForeignKey("seats.id"), nullable=False)
    event_id      = Column(Integer, ForeignKey("events.id"), nullable=False)
    ticket_number = Column(String(50), unique=True, nullable=False)
    pdf_path      = Column(String(255))
    created_at    = Column(TIMESTAMP, server_default=func.now())
    status        = Column(String(20), default="valid")     # valid | used | cancelled
    used_at       = Column(TIMESTAMP)

class OrderLog(Base):
    __tablename__ = "order_logs"
    id         = Column(Integer, primary_key=True)
    order_id   = Column(Integer, ForeignKey("orders.id"), nullable=False)
    old_status = Column(String(20))
    new_status = Column(String(20))
    changed_at = Column(TIMESTAMP, server_default=func.now())

class Notification(Base):
    __tablename__ = "notifications"
    id         = Column(Integer, primary_key=True)
    user_id    = Column(Integer, ForeignKey("users.id"), nullable=False)
    message    = Column(Text, nullable=False)
    is_read    = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, server_default=func.now())


class SeatHold(Base):
    """Временное резервирование места (seat hold). Заменяет Redis: TTL хранится в БД."""
    __tablename__ = "seat_holds"
    id          = Column(Integer, primary_key=True)
    event_id    = Column(Integer, ForeignKey("events.id"), nullable=False)
    seat_id     = Column(Integer, ForeignKey("seats.id"), nullable=False)
    hold_token  = Column(String(64), nullable=False, index=True)   # идентификатор «корзины» покупателя
    status      = Column(String(20), nullable=False, default="HELD")  # HELD | RELEASED | EXPIRED | CONVERTED
    created_at  = Column(TIMESTAMP, server_default=func.now())
    expires_at  = Column(TIMESTAMP, nullable=False)
    channel_id  = Column(Integer, ForeignKey("sales_channels.id"))
    extensions  = Column(Integer, nullable=False, default=0)
    # Не более одного АКТИВНОГО резерва на место: это и есть защита от двойного резервирования
    __table_args__ = (
        Index("uq_seat_holds_active", "event_id", "seat_id", unique=True,
              postgresql_where=text("status = 'HELD'"),
              sqlite_where=text("status = 'HELD'")),
    )


class RiskEvent(Base):
    """Журнал проверок антифрода."""
    __tablename__ = "risk_events"
    id         = Column(Integer, primary_key=True)
    ip_address = Column(String(64))
    user_agent = Column(String(255))
    email      = Column(String(255))
    action     = Column(String(30))      # hold | order
    score      = Column(Integer, nullable=False)
    decision   = Column(String(20), nullable=False)   # allow | limit | block
    reasons    = Column(Text)
    created_at = Column(TIMESTAMP, server_default=func.now())
    behavior_delay_ms = Column(Integer)
    mouse_events = Column(Integer, default=0)
    key_events = Column(Integer, default=0)


class SalesChannel(Base):
    __tablename__ = "sales_channels"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    code = Column(String(40), nullable=False)
    name = Column(String(100), nullable=False)
    commission_percent = Column(Numeric(5, 2), nullable=False, default=0)
    enabled = Column(Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("event_id", "code"),)


class ChannelQuota(Base):
    __tablename__ = "channel_quotas"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    channel_id = Column(Integer, ForeignKey("sales_channels.id"), nullable=False)
    quota = Column(Integer, nullable=False, default=0)
    min_quota = Column(Integer, nullable=False, default=0)
    max_quota = Column(Integer, nullable=False, default=0)
    locked = Column(Boolean, nullable=False, default=False)
    __table_args__ = (UniqueConstraint("event_id", "channel_id"),)


class QuotaChange(Base):
    __tablename__ = "quota_changes"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    channel_id = Column(Integer, ForeignKey("sales_channels.id"), nullable=False)
    old_quota = Column(Integer, nullable=False)
    new_quota = Column(Integer, nullable=False)
    reason = Column(String(255), nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"))
    changed_at = Column(TIMESTAMP, server_default=func.now())


class QueueEntry(Base):
    __tablename__ = "queue_entries"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    queue_token = Column(String(64), nullable=False, unique=True)
    status = Column(String(20), nullable=False, default="waiting")
    created_at = Column(TIMESTAMP, server_default=func.now())
    admitted_at = Column(TIMESTAMP)
    expires_at = Column(TIMESTAMP)


class BehaviorSignal(Base):
    __tablename__ = "behavior_signals"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    ip_address = Column(String(64))
    session_hash = Column(String(64))
    delay_ms = Column(Integer, nullable=False, default=0)
    mouse_events = Column(Integer, nullable=False, default=0)
    key_events = Column(Integer, nullable=False, default=0)
    created_at = Column(TIMESTAMP, server_default=func.now())
