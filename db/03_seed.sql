-- 03_seed.sql — тестовые данные. Выполняется ТОЛЬКО на пустой базе (если в users уже есть записи, скрипт ничего не делает).
-- Учётные записи: admin / admin2025, organizer1 / org12345, buyer1 / buyer123, buyer2 / buyer123

DO $$
BEGIN
    IF (SELECT COUNT(*) FROM users) > 0 THEN
        RAISE NOTICE 'В таблице users уже есть данные — тестовое наполнение пропущено';
        RETURN;
    END IF;

    INSERT INTO users (id, email, username, password_hash, role, city) VALUES
      (1, 'admin@ticketflow.ru',  'admin',      '$2b$12$2x.KCG3YzGsClxX8bq1Kte/jBB.aQQR3S5RWXqFwg7zqVeqGQDtIS', 'admin',     'Старый Оскол'),
      (2, 'org@ticketflow.ru',    'organizer1', '$2b$12$GP3sCStkQePswVdH7v7dgemOpOzK1/qSK0r.wOIiGJgc6TWzrmLWa', 'organizer', 'Старый Оскол'),
      (3, 'buyer1@mail.ru',       'buyer1',     '$2b$12$aDYvZdMnGjzthzcOMxqyau.Qt6fNPZczf/hrHyqRR0JTuUBp9NMQO', 'buyer',     'Белгород'),
      (4, 'buyer2@mail.ru',       'buyer2',     '$2b$12$aDYvZdMnGjzthzcOMxqyau.Qt6fNPZczf/hrHyqRR0JTuUBp9NMQO', 'buyer',     'Курск');

    INSERT INTO venues (id, name, city, address, total_rows, seats_per_row, created_by)
    VALUES (1, 'Городской Дом культуры', 'Старый Оскол', 'ул. Ленина, 1', 5, 10, 2);

    -- Места зала: ряды 1–2 — зона VIP, остальные — Стандарт
    INSERT INTO seats (venue_id, row_number, seat_number, zone)
    SELECT 1, r, n, CASE WHEN r <= 2 THEN 'VIP' ELSE 'Стандарт' END
    FROM generate_series(1, 5) r, generate_series(1, 10) n;

    INSERT INTO events (id, title, description, category, event_date, venue_id, organizer_id, price_standard, price_vip, status) VALUES
      (1, 'Концерт «Осенний джаз»', 'Вечер живой музыки', 'Концерт', '2027-03-15 19:00', 1, 2, 1500, 3000, 'active'),
      (2, 'Спектакль «Ревизор»',    'Классика на сцене',   'Театр',   '2027-04-02 18:30', 1, 2, 1000, 2000, 'active'),
      (3, 'Лекция о космосе',       'Открытая лекция',     'Лекция',  '2027-05-10 17:00', 1, 2,  500,  800, 'active');

    -- Заказ 1: оплачен, 2 билета (VIP + стандарт)
    INSERT INTO orders (id, buyer_id, event_id, total_price, status) VALUES (1, 3, 1, 4500, 'paid');
    INSERT INTO order_seats (order_id, seat_id, event_id)
        SELECT 1, id, 1 FROM seats WHERE (row_number, seat_number) IN ((1, 1), (3, 4));
    INSERT INTO tickets (order_id, seat_id, event_id, ticket_number, status)
        SELECT 1, s.id, 1, 'TCK-2026-A000' || ROW_NUMBER() OVER (ORDER BY s.row_number), 'valid'
        FROM seats s WHERE (row_number, seat_number) IN ((1, 1), (3, 4));

    -- Заказ 2: оплачен, затем возвращён процедурой (в журнале order_logs появится запись)
    INSERT INTO orders (id, buyer_id, event_id, total_price, status) VALUES (2, 4, 1, 1500, 'paid');
    INSERT INTO order_seats (order_id, seat_id, event_id)
        SELECT 2, id, 1 FROM seats WHERE row_number = 4 AND seat_number = 5;
    INSERT INTO tickets (order_id, seat_id, event_id, ticket_number, status)
        SELECT 2, id, 1, 'TCK-2026-B0001', 'valid' FROM seats WHERE row_number = 4 AND seat_number = 5;
    CALL sp_refund_order(2);

    -- Заказ 3: ожидает оплаты, места удерживаются 10 минут
    INSERT INTO seat_holds (event_id, seat_id, hold_token, status, expires_at)
        SELECT 2, id, 'demo-hold-token', 'HELD', LOCALTIMESTAMP + INTERVAL '10 minutes'
        FROM seats WHERE row_number = 2 AND seat_number = 5;
    INSERT INTO orders (id, buyer_id, event_id, total_price, status, payment_expires_at, hold_token)
        VALUES (3, 4, 2, 2000, 'pending', LOCALTIMESTAMP + INTERVAL '10 minutes', 'demo-hold-token');

    INSERT INTO risk_events (ip_address, user_agent, email, action, score, decision, reasons) VALUES
      ('192.168.0.10', 'Mozilla/5.0', 'buyer1@mail.ru', 'hold',  0, 'allow', ''),
      ('10.0.0.99',    'python-requests/2.31', '', 'hold', 100, 'block', 'User-Agent похож на скрипт; много попыток за минуту');

    -- Выравниваем счётчики последовательностей после вставки с явными id
    PERFORM setval('users_id_seq',  (SELECT MAX(id) FROM users));
    PERFORM setval('venues_id_seq', (SELECT MAX(id) FROM venues));
    PERFORM setval('events_id_seq', (SELECT MAX(id) FROM events));
    PERFORM setval('orders_id_seq', (SELECT MAX(id) FROM orders));
END;
$$;
