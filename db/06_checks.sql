-- 06_checks.sql — проверочные запросы к объектам БД. Выполняйте блоки по одному и делайте скриншоты результата.
-- Блоки с изменением данных заключены в BEGIN ... ROLLBACK, поэтому данные не портятся.

-- Проверка 1. Таблицы базы данных и число записей
SELECT relname AS table_name, n_live_tup AS rows_count FROM pg_stat_user_tables ORDER BY relname;

-- Проверка 2. Объекты базы данных: функции, процедуры, триггеры, представления
SELECT 'function'  AS type, proname AS name FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'public' AND p.prokind = 'f'
UNION ALL SELECT 'procedure', proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
 WHERE n.nspname = 'public' AND p.prokind = 'p'
UNION ALL SELECT 'trigger', tgname FROM pg_trigger WHERE NOT tgisinternal
UNION ALL SELECT 'view', viewname FROM pg_views WHERE schemaname = 'public'
ORDER BY 1, 2;

-- Проверка 3. Представление: статус мест мероприятия (свободно / удерживается / продано)
SELECT seat_status, COUNT(*) FROM vw_event_seat_status WHERE event_id = 1 GROUP BY seat_status;
SELECT * FROM vw_event_seat_status WHERE event_id = 2 AND seat_status <> 'free';

-- Проверка 4. Представление продаж и функция заполняемости
SELECT * FROM vw_event_sales ORDER BY event_id;
SELECT fn_occupancy_percent(1) AS occupancy_event_1;
SELECT * FROM get_event_stats();

-- Проверка 5. Представление билетов покупателей
SELECT * FROM vw_buyer_tickets ORDER BY ticket_number;

-- Проверка 6. Триггер журнала статусов заказа: после возврата заказа 2 есть запись в order_logs
SELECT * FROM order_logs ORDER BY id;

-- Проверка 7. Триггер уведомлений: для каждого билета создано уведомление
SELECT n.id, u.username, n.message FROM notifications n JOIN users u ON u.id = n.user_id ORDER BY n.id;

-- Проверка 8. Триггер аудита пользователей
SELECT * FROM security_audit ORDER BY id;

-- Проверка 9. Защита оплаченного заказа от удаления (ожидается ошибка)
BEGIN;
DELETE FROM orders WHERE id = 1;
ROLLBACK;

-- Проверка 10. Защита от двойной продажи: повторная вставка проданного места (ожидается ошибка UNIQUE)
BEGIN;
INSERT INTO order_seats (order_id, seat_id, event_id)
SELECT 1, seat_id, event_id FROM order_seats WHERE order_id = 1 LIMIT 1;
ROLLBACK;

-- Проверка 11. Защита от двойного резервирования: второй активный резерв того же места (ожидается ошибка)
BEGIN;
INSERT INTO seat_holds (event_id, seat_id, hold_token, expires_at)
SELECT event_id, seat_id, 'other-token', LOCALTIMESTAMP + INTERVAL '10 minutes' FROM seat_holds WHERE status = 'HELD' LIMIT 1;
ROLLBACK;

-- Проверка 12. Процедура освобождения просроченных резервов
BEGIN;
UPDATE seat_holds SET expires_at = LOCALTIMESTAMP - INTERVAL '1 minute' WHERE status = 'HELD';
CALL sp_release_expired_holds();
SELECT status, COUNT(*) FROM seat_holds GROUP BY status;
ROLLBACK;

-- Проверка 13. Процедура возврата заказа: повторный возврат (ожидается ошибка), возврат нового заказа
BEGIN;
CALL sp_refund_order(2);
ROLLBACK;

-- Проверка 14. Ограничения CHECK: недопустимый статус заказа (ожидается ошибка)
BEGIN;
UPDATE orders SET status = 'unknown' WHERE id = 3;
ROLLBACK;

-- Проверка 15. Права ролей: аналитик читает, но не изменяет данные
BEGIN;
SET LOCAL ROLE readonly_role;
SELECT COUNT(*) FROM orders;
UPDATE orders SET total_price = 0 WHERE id = 1;   -- ожидается ошибка: нет прав
ROLLBACK;

-- Проверка 16. Права ролей: покупатель не видит учётные записи пользователей (ожидается ошибка)
BEGIN;
SET LOCAL ROLE buyer_role;
SELECT * FROM users;
ROLLBACK;

-- Проверка 17. Журнал антифрода
SELECT id, ip_address, action, score, decision, reasons FROM risk_events ORDER BY id DESC;
