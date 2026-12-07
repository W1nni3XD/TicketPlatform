-- migration_v3.sql — параметры flash-sale, квоты каналов, очередь и поведенческий антифрод.
-- Выполнить один раз в pgAdmin после migration_v2.sql. Скрипт допускает повторный запуск.

BEGIN;

-- Поля профиля покупателя, используемые актуальной моделью User.
ALTER TABLE users ADD COLUMN IF NOT EXISTS first_name VARCHAR(100);
ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(30);

-- Настройки мероприятия и виртуальной очереди.
ALTER TABLE events ADD COLUMN IF NOT EXISTS duration_minutes INTEGER NOT NULL DEFAULT 120;
ALTER TABLE events ADD COLUMN IF NOT EXISTS sales_start_at TIMESTAMP;
ALTER TABLE events ADD COLUMN IF NOT EXISTS expected_rps INTEGER NOT NULL DEFAULT 100;
ALTER TABLE events ADD COLUMN IF NOT EXISTS demand_class VARCHAR(30) NOT NULL DEFAULT 'normal';
ALTER TABLE events ADD COLUMN IF NOT EXISTS waiting_room_enabled BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE events ADD COLUMN IF NOT EXISTS max_active_sessions INTEGER NOT NULL DEFAULT 500;
ALTER TABLE events ADD COLUMN IF NOT EXISTS queue_release_per_minute INTEGER NOT NULL DEFAULT 60;

-- Каналы создаются до добавления внешних ключей в заказы и резервы.
CREATE TABLE IF NOT EXISTS sales_channels (
    id SERIAL PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    code VARCHAR(40) NOT NULL,
    name VARCHAR(100) NOT NULL,
    commission_percent NUMERIC(5,2) NOT NULL DEFAULT 0,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_sales_channels_event_code UNIQUE (event_id, code)
);

CREATE TABLE IF NOT EXISTS channel_quotas (
    id SERIAL PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    channel_id INTEGER NOT NULL REFERENCES sales_channels(id),
    quota INTEGER NOT NULL DEFAULT 0 CHECK (quota >= 0),
    min_quota INTEGER NOT NULL DEFAULT 0 CHECK (min_quota >= 0),
    max_quota INTEGER NOT NULL DEFAULT 0 CHECK (max_quota >= 0),
    locked BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uq_channel_quotas_event_channel UNIQUE (event_id, channel_id)
);

CREATE TABLE IF NOT EXISTS quota_changes (
    id SERIAL PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    channel_id INTEGER NOT NULL REFERENCES sales_channels(id),
    old_quota INTEGER NOT NULL,
    new_quota INTEGER NOT NULL,
    reason VARCHAR(255) NOT NULL,
    changed_by INTEGER REFERENCES users(id),
    changed_at TIMESTAMP DEFAULT now()
);

ALTER TABLE orders ADD COLUMN IF NOT EXISTS channel_id INTEGER REFERENCES sales_channels(id);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS buyer_name VARCHAR(200);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS buyer_phone VARCHAR(30);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS consent_personal_data BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE seat_holds ADD COLUMN IF NOT EXISTS channel_id INTEGER REFERENCES sales_channels(id);

-- Поведенческие признаки, используемые простым правиловым скорингом.
ALTER TABLE risk_events ADD COLUMN IF NOT EXISTS behavior_delay_ms INTEGER NOT NULL DEFAULT 0;
ALTER TABLE risk_events ADD COLUMN IF NOT EXISTS mouse_events INTEGER NOT NULL DEFAULT 0;
ALTER TABLE risk_events ADD COLUMN IF NOT EXISTS key_events INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS behavior_signals (
    id SERIAL PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    ip_address VARCHAR(64),
    session_hash VARCHAR(64),
    delay_ms INTEGER NOT NULL DEFAULT 0,
    mouse_events INTEGER NOT NULL DEFAULT 0,
    key_events INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_behavior_signals_event_created
    ON behavior_signals (event_id, created_at);

-- FIFO-очередь на допуск к покупке; допускаемые места ограничиваются настройками события.
CREATE TABLE IF NOT EXISTS queue_entries (
    id SERIAL PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    queue_token VARCHAR(64) NOT NULL UNIQUE,
    status VARCHAR(20) NOT NULL DEFAULT 'waiting',
    created_at TIMESTAMP DEFAULT now(),
    admitted_at TIMESTAMP,
    expires_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_queue_entries_event_status_created
    ON queue_entries (event_id, status, created_at);

COMMIT;
