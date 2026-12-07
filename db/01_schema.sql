-- 01_schema.sql — создание таблиц базы данных ticketplatform (PostgreSQL 14+)
-- Перед запуском создайте пустую базу:  CREATE DATABASE ticketplatform ENCODING 'UTF8';
-- Скрипт безопасно запускать повторно (IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    email         VARCHAR(255) NOT NULL UNIQUE,
    username      VARCHAR(100) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(20)  NOT NULL DEFAULT 'buyer' CHECK (role IN ('buyer', 'organizer', 'admin')),
    city          VARCHAR(100),
    created_at    TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS venues (
    id            SERIAL PRIMARY KEY,
    name          VARCHAR(255) NOT NULL,
    city          VARCHAR(100),
    address       VARCHAR(255),
    total_rows    INTEGER NOT NULL CHECK (total_rows > 0),
    seats_per_row INTEGER NOT NULL CHECK (seats_per_row > 0),
    created_by    INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS seats (
    id          SERIAL PRIMARY KEY,
    venue_id    INTEGER NOT NULL REFERENCES venues(id),
    row_number  INTEGER NOT NULL,
    seat_number INTEGER NOT NULL,
    zone        VARCHAR(50),
    UNIQUE (venue_id, row_number, seat_number)
);

CREATE TABLE IF NOT EXISTS events (
    id             SERIAL PRIMARY KEY,
    title          VARCHAR(255) NOT NULL,
    description    TEXT,
    category       VARCHAR(50),
    event_date     TIMESTAMP NOT NULL,
    venue_id       INTEGER NOT NULL REFERENCES venues(id),
    organizer_id   INTEGER NOT NULL REFERENCES users(id),
    price_standard NUMERIC(10,2) CHECK (price_standard >= 0),
    price_vip      NUMERIC(10,2) CHECK (price_vip >= 0),
    status         VARCHAR(20) DEFAULT 'active' CHECK (status IN ('active', 'cancelled', 'finished')),
    created_at     TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS orders (
    id                 SERIAL PRIMARY KEY,
    buyer_id           INTEGER NOT NULL REFERENCES users(id),
    event_id           INTEGER NOT NULL REFERENCES events(id),
    total_price        NUMERIC(10,2) NOT NULL CHECK (total_price >= 0),
    status             VARCHAR(20) DEFAULT 'pending'
                       CHECK (status IN ('pending', 'paid', 'expired', 'cancelled', 'refunded')),
    created_at         TIMESTAMP DEFAULT now(),
    payment_expires_at TIMESTAMP,
    idempotency_key    VARCHAR(64) UNIQUE,
    hold_token         VARCHAR(64)
);

-- Проданные места. UNIQUE(seat_id, event_id) — защита от двойной продажи на уровне СУБД
CREATE TABLE IF NOT EXISTS order_seats (
    id          SERIAL PRIMARY KEY,
    order_id    INTEGER NOT NULL REFERENCES orders(id),
    seat_id     INTEGER NOT NULL REFERENCES seats(id),
    event_id    INTEGER NOT NULL REFERENCES events(id),
    is_reserved BOOLEAN DEFAULT TRUE,
    UNIQUE (seat_id, event_id)
);

CREATE TABLE IF NOT EXISTS tickets (
    id            SERIAL PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(id),
    seat_id       INTEGER NOT NULL REFERENCES seats(id),
    event_id      INTEGER NOT NULL REFERENCES events(id),
    ticket_number VARCHAR(50) NOT NULL UNIQUE,
    pdf_path      VARCHAR(255),
    created_at    TIMESTAMP DEFAULT now(),
    status        VARCHAR(20) DEFAULT 'valid' CHECK (status IN ('valid', 'used', 'cancelled')),
    used_at       TIMESTAMP
);

-- Временное резервирование мест (замена Redis): место удерживается до expires_at
CREATE TABLE IF NOT EXISTS seat_holds (
    id         SERIAL PRIMARY KEY,
    event_id   INTEGER NOT NULL REFERENCES events(id),
    seat_id    INTEGER NOT NULL REFERENCES seats(id),
    hold_token VARCHAR(64) NOT NULL,
    status     VARCHAR(20) NOT NULL DEFAULT 'HELD' CHECK (status IN ('HELD', 'RELEASED', 'EXPIRED', 'CONVERTED')),
    created_at TIMESTAMP DEFAULT now(),
    expires_at TIMESTAMP NOT NULL,
    extensions INTEGER NOT NULL DEFAULT 0 CHECK (extensions BETWEEN 0 AND 3)
);
CREATE INDEX IF NOT EXISTS ix_seat_holds_hold_token ON seat_holds (hold_token);
-- Не более одного активного резерва на место
CREATE UNIQUE INDEX IF NOT EXISTS uq_seat_holds_active ON seat_holds (event_id, seat_id) WHERE status = 'HELD';

-- Журнал проверок антифрода
CREATE TABLE IF NOT EXISTS risk_events (
    id         SERIAL PRIMARY KEY,
    ip_address VARCHAR(64),
    user_agent VARCHAR(255),
    email      VARCHAR(255),
    action     VARCHAR(30),
    score      INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
    decision   VARCHAR(20) NOT NULL CHECK (decision IN ('allow', 'limit', 'block')),
    reasons    TEXT,
    created_at TIMESTAMP DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_risk_events_ip ON risk_events (ip_address, created_at);

-- Служебные таблицы: журнал статусов заказов, уведомления, аудит безопасности
CREATE TABLE IF NOT EXISTS order_logs (
    id         SERIAL PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(id),
    old_status VARCHAR(20),
    new_status VARCHAR(20),
    changed_at TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS notifications (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    message    TEXT NOT NULL,
    is_read    BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS security_audit (
    id         SERIAL PRIMARY KEY,
    username   VARCHAR(100),
    action     VARCHAR(50),
    table_name VARCHAR(100),
    record_id  INTEGER,
    ip_address VARCHAR(50),
    created_at TIMESTAMP DEFAULT now()
);
