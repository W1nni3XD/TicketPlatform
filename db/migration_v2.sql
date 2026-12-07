-- Миграция базы данных ticketplatform до версии 2 (резервирование мест, оплата, билеты, антифрод).
-- Скрипт можно выполнять повторно: все команды безопасны (IF NOT EXISTS).
-- Запускать в pgAdmin: Query Tool -> вставить -> F5.

BEGIN;

-- 1. Новые столбцы существующих таблиц
ALTER TABLE orders  ADD COLUMN IF NOT EXISTS payment_expires_at TIMESTAMP;
ALTER TABLE orders  ADD COLUMN IF NOT EXISTS idempotency_key    VARCHAR(64);
ALTER TABLE orders  ADD COLUMN IF NOT EXISTS hold_token         VARCHAR(64);
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS status  VARCHAR(20) DEFAULT 'valid';
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS used_at TIMESTAMP;

CREATE UNIQUE INDEX IF NOT EXISTS orders_idempotency_key_key ON orders (idempotency_key);

-- 2. Временное резервирование мест (замена Redis)
CREATE TABLE IF NOT EXISTS seat_holds (
    id          SERIAL PRIMARY KEY,
    event_id    INTEGER NOT NULL REFERENCES events(id),
    seat_id     INTEGER NOT NULL REFERENCES seats(id),
    hold_token  VARCHAR(64) NOT NULL,
    status      VARCHAR(20) NOT NULL DEFAULT 'HELD',
    created_at  TIMESTAMP DEFAULT now(),
    expires_at  TIMESTAMP NOT NULL,
    extensions  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_seat_holds_hold_token ON seat_holds (hold_token);
-- Не более одного активного резерва на место: защита от двойного резервирования
CREATE UNIQUE INDEX IF NOT EXISTS uq_seat_holds_active ON seat_holds (event_id, seat_id) WHERE status = 'HELD';

-- 3. Журнал проверок антифрода
CREATE TABLE IF NOT EXISTS risk_events (
    id          SERIAL PRIMARY KEY,
    ip_address  VARCHAR(64),
    user_agent  VARCHAR(255),
    email       VARCHAR(255),
    action      VARCHAR(30),
    score       INTEGER NOT NULL,
    decision    VARCHAR(20) NOT NULL,
    reasons     TEXT,
    created_at  TIMESTAMP DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_risk_events_ip ON risk_events (ip_address, created_at);

COMMIT;
