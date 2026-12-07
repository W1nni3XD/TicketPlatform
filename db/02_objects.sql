-- 02_objects.sql — функции, процедуры, триггеры и представления (PL/pgSQL)
-- Запускать после 01_schema.sql. Безопасно запускать повторно.

-- ============ ФУНКЦИИ ============

-- Аудит изменений пользователей
CREATE OR REPLACE FUNCTION audit_users() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO security_audit(username, action, table_name, record_id)
        VALUES (NEW.username, 'СОЗДАН', 'users', NEW.id);
    ELSIF TG_OP = 'UPDATE' THEN
        INSERT INTO security_audit(username, action, table_name, record_id)
        VALUES (NEW.username, 'ИЗМЕНЁН', 'users', NEW.id);
    ELSIF TG_OP = 'DELETE' THEN
        INSERT INTO security_audit(username, action, table_name, record_id)
        VALUES (OLD.username, 'УДАЛЁН', 'users', OLD.id);
    END IF;
    RETURN NEW;
END;
$$;

-- Журнал смены статуса заказа
CREATE OR REPLACE FUNCTION log_order_status_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status IS DISTINCT FROM NEW.status THEN
        INSERT INTO order_logs (order_id, old_status, new_status, changed_at)
        VALUES (NEW.id, OLD.status, NEW.status, NOW());
    END IF;
    RETURN NEW;
END;
$$;

-- Запрет удаления оплаченных заказов
CREATE OR REPLACE FUNCTION prevent_paid_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'paid' THEN
        RAISE EXCEPTION 'Нельзя удалить оплаченный заказ #%', OLD.id;
    END IF;
    RETURN OLD;
END;
$$;

-- Уведомление покупателю при создании билета
CREATE OR REPLACE FUNCTION fn_ticket_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO notifications (user_id, message)
    SELECT o.buyer_id, 'Оформлен билет ' || NEW.ticket_number
    FROM orders o WHERE o.id = NEW.order_id;
    RETURN NEW;
END;
$$;

-- Статистика по мероприятиям
CREATE OR REPLACE FUNCTION get_event_stats()
RETURNS TABLE(event_title VARCHAR, event_date TIMESTAMP, total_orders BIGINT, total_revenue NUMERIC, seats_sold BIGINT)
LANGUAGE plpgsql AS $$
BEGIN
    RETURN QUERY
    SELECT e.title, e.event_date, COUNT(DISTINCT o.id), COALESCE(SUM(o.total_price), 0), COUNT(os.id)
    FROM events e
    LEFT JOIN orders o ON o.event_id = e.id AND o.status = 'paid'
    LEFT JOIN order_seats os ON os.order_id = o.id
    GROUP BY e.id, e.title, e.event_date
    ORDER BY e.event_date DESC;
END;
$$;

-- Заполняемость зала в процентах
CREATE OR REPLACE FUNCTION fn_occupancy_percent(p_event_id INTEGER) RETURNS NUMERIC LANGUAGE sql STABLE AS $$
    SELECT COALESCE(ROUND(100.0 * (
               SELECT COUNT(*) FROM order_seats os JOIN orders o ON o.id = os.order_id
               WHERE os.event_id = e.id AND o.status = 'paid'
           ) / NULLIF(v.total_rows * v.seats_per_row, 0), 1), 0)
    FROM events e JOIN venues v ON v.id = e.venue_id
    WHERE e.id = p_event_id;
$$;

-- Текстовый статус места: free / held / sold
CREATE OR REPLACE FUNCTION fn_seat_status(p_event_id INTEGER, p_seat_id INTEGER) RETURNS TEXT LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN EXISTS (SELECT 1 FROM order_seats os JOIN orders o ON o.id = os.order_id
                     WHERE os.event_id = p_event_id AND os.seat_id = p_seat_id AND o.status = 'paid') THEN 'sold'
        WHEN EXISTS (SELECT 1 FROM seat_holds h
                     WHERE h.event_id = p_event_id AND h.seat_id = p_seat_id
                       AND h.status = 'HELD' AND h.expires_at > LOCALTIMESTAMP) THEN 'held'
        ELSE 'free' END;
$$;

-- ============ ХРАНИМЫЕ ПРОЦЕДУРЫ ============

-- Освобождение просроченных резервов и неоплаченных заказов
CREATE OR REPLACE PROCEDURE sp_release_expired_holds() LANGUAGE plpgsql AS $$
DECLARE v_holds INTEGER; v_orders INTEGER;
BEGIN
    UPDATE seat_holds SET status = 'EXPIRED'
    WHERE status = 'HELD' AND expires_at < LOCALTIMESTAMP;
    GET DIAGNOSTICS v_holds = ROW_COUNT;

    UPDATE orders SET status = 'expired'
    WHERE status = 'pending' AND payment_expires_at IS NOT NULL AND payment_expires_at < LOCALTIMESTAMP;
    GET DIAGNOSTICS v_orders = ROW_COUNT;

    RAISE NOTICE 'Освобождено резервов: %, просрочено заказов: %', v_holds, v_orders;
END;
$$;

-- Возврат оплаченного заказа: места освобождаются, билеты аннулируются
CREATE OR REPLACE PROCEDURE sp_refund_order(p_order_id INTEGER) LANGUAGE plpgsql AS $$
DECLARE v_status VARCHAR;
BEGIN
    SELECT status INTO v_status FROM orders WHERE id = p_order_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Заказ #% не найден', p_order_id;
    END IF;
    IF v_status <> 'paid' THEN
        RAISE EXCEPTION 'Заказ #% нельзя вернуть: статус %', p_order_id, v_status;
    END IF;
    IF EXISTS (SELECT 1 FROM tickets WHERE order_id = p_order_id AND status = 'used') THEN
        RAISE EXCEPTION 'Заказ #% нельзя вернуть: билет уже использован', p_order_id;
    END IF;
    UPDATE orders  SET status = 'refunded'   WHERE id = p_order_id;
    UPDATE tickets SET status = 'cancelled'  WHERE order_id = p_order_id;
    DELETE FROM order_seats WHERE order_id = p_order_id;
END;
$$;

-- ============ ТРИГГЕРЫ ============

DROP TRIGGER IF EXISTS trigger_audit_users ON users;
CREATE TRIGGER trigger_audit_users AFTER INSERT OR UPDATE OR DELETE ON users
    FOR EACH ROW EXECUTE FUNCTION audit_users();

DROP TRIGGER IF EXISTS trigger_order_status ON orders;
CREATE TRIGGER trigger_order_status AFTER UPDATE ON orders
    FOR EACH ROW EXECUTE FUNCTION log_order_status_change();

DROP TRIGGER IF EXISTS trigger_protect_paid_orders ON orders;
CREATE TRIGGER trigger_protect_paid_orders BEFORE DELETE ON orders
    FOR EACH ROW EXECUTE FUNCTION prevent_paid_delete();

DROP TRIGGER IF EXISTS trigger_ticket_notify ON tickets;
CREATE TRIGGER trigger_ticket_notify AFTER INSERT ON tickets
    FOR EACH ROW EXECUTE FUNCTION fn_ticket_notify();

-- ============ ПРЕДСТАВЛЕНИЯ ============

-- Статус каждого места на каждом мероприятии
CREATE OR REPLACE VIEW vw_event_seat_status AS
SELECT e.id AS event_id, e.title, s.id AS seat_id, s.row_number, s.seat_number, s.zone,
       fn_seat_status(e.id, s.id) AS seat_status
FROM events e JOIN seats s ON s.venue_id = e.venue_id;

-- Продажи по мероприятиям
CREATE OR REPLACE VIEW vw_event_sales AS
SELECT e.id AS event_id, e.title, e.event_date,
       (SELECT COUNT(*) FROM orders o WHERE o.event_id = e.id AND o.status = 'paid')            AS paid_orders,
       (SELECT COALESCE(SUM(o.total_price), 0) FROM orders o
         WHERE o.event_id = e.id AND o.status = 'paid')                                          AS revenue,
       (SELECT COUNT(*) FROM order_seats os JOIN orders o ON o.id = os.order_id
         WHERE os.event_id = e.id AND o.status = 'paid')                                         AS seats_sold,
       v.total_rows * v.seats_per_row                                                            AS capacity,
       fn_occupancy_percent(e.id)                                                                AS occupancy_percent
FROM events e JOIN venues v ON v.id = e.venue_id;

-- Билеты покупателей
CREATE OR REPLACE VIEW vw_buyer_tickets AS
SELECT u.email, t.ticket_number, t.status AS ticket_status, e.title, e.event_date,
       s.row_number, s.seat_number, s.zone
FROM tickets t
JOIN orders o ON o.id = t.order_id
JOIN users  u ON u.id = o.buyer_id
JOIN events e ON e.id = t.event_id
JOIN seats  s ON s.id = t.seat_id;
