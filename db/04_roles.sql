-- 04_roles.sql — ролевая модель базы данных. Запускать от имени postgres.
-- Роли доступа и учебные учётные записи (пароли замените в промышленной эксплуатации).

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'organizer_role') THEN CREATE ROLE organizer_role NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'buyer_role')     THEN CREATE ROLE buyer_role     NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'readonly_role')  THEN CREATE ROLE readonly_role  NOLOGIN; END IF;
END $$;

-- Организатор: ведёт каталог и видит продажи
GRANT SELECT, INSERT, UPDATE ON events, venues, orders, order_seats, tickets TO organizer_role;
GRANT SELECT ON seats, seat_holds TO organizer_role;

-- Покупатель: смотрит каталог и оформляет заказы
GRANT SELECT ON events, venues, seats TO buyer_role;
GRANT SELECT, INSERT, UPDATE ON seat_holds TO buyer_role;
GRANT SELECT, INSERT ON orders, order_seats, tickets TO buyer_role;

-- Только чтение: аналитик / аудитор
GRANT SELECT ON users, venues, seats, events, orders, order_seats, tickets,
                order_logs, notifications, seat_holds, risk_events, security_audit TO readonly_role;
GRANT SELECT ON vw_event_seat_status, vw_event_sales, vw_buyer_tickets TO readonly_role, organizer_role;

GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO organizer_role, buyer_role;

-- Учебные учётные записи для проверки прав
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_organizer') THEN
        CREATE ROLE app_organizer LOGIN PASSWORD 'Org_2026!' IN ROLE organizer_role; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_buyer') THEN
        CREATE ROLE app_buyer LOGIN PASSWORD 'Buyer_2026!' IN ROLE buyer_role; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_analyst') THEN
        CREATE ROLE app_analyst LOGIN PASSWORD 'Read_2026!' IN ROLE readonly_role; END IF;
END $$;

-- Пример отзыва прав
-- REVOKE UPDATE ON orders FROM organizer_role;
