"""Автоматическая проверка основных сценариев API (запускается без браузера).

Запуск из корня проекта:   python tests/smoke_test.py
По умолчанию используется временная база SQLite; чтобы проверить на PostgreSQL, задайте
переменную окружения DATABASE_URL (используйте отдельную пустую базу, не рабочую!).
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "test.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-smoke-tests-0123456789")

from fastapi.testclient import TestClient          # noqa: E402
from app.main import app                            # noqa: E402
from app.database import SessionLocal               # noqa: E402
from app import models                              # noqa: E402
from app.services.tickets import qr_payload         # noqa: E402

UA = {"user-agent": "Mozilla/5.0 Chrome"}
c = TestClient(app, raise_server_exceptions=False, headers=UA)
failed = 0


def check(name, cond, extra=""):
    global failed
    print(("OK    " if cond else "FAIL  ") + name, "" if cond else extra)
    failed += 0 if cond else 1


def expire_holds(token=None):
    db = SessionLocal()
    q = db.query(models.SeatHold)
    if token:
        q = q.filter(models.SeatHold.hold_token == token)
    q.update({"expires_at": datetime.now() - timedelta(seconds=1)})
    db.commit()
    db.close()


# ---------- страницы ----------
for page in ["/", "/afisha", "/event", "/help", "/return", "/login", "/register", "/register2", "/dashboard", "/validate"]:
    check("страница " + page, c.get(page).status_code == 200)

# ---------- регистрация и права ----------
r = c.post("/auth/register", json={"email": "o@a.ru", "username": "org", "password": "secret1", "role": "organizer"})
check("регистрация организатора", r.status_code == 200, r.text)
check("роль admin при регистрации запрещена", c.post("/auth/register", json={"email": "a@a.ru", "username": "adm", "password": "secret1", "role": "admin"}).status_code == 403)
check("слишком короткий пароль отклонён", c.post("/auth/register", json={"email": "q@a.ru", "username": "qqq", "password": "1", "role": "buyer"}).status_code == 400)
check("неверный пароль -> 401", c.post("/auth/login", json={"username": "org", "password": "wrong"}).status_code == 401)
H = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": "org", "password": "secret1"}).json()["access_token"]}
c.post("/auth/register", json={"email": "o2@a.ru", "username": "org2", "password": "secret1", "role": "organizer"})
H2 = {"Authorization": "Bearer " + c.post("/auth/login", json={"username": "org2", "password": "secret1"}).json()["access_token"]}

check("зал без входа -> 401", c.post("/venues/", json={"name": "Z", "total_rows": 3, "seats_per_row": 3}).status_code == 401)
check("зал 9999x9999 отклонён", c.post("/venues/", json={"name": "Z", "total_rows": 9999, "seats_per_row": 9999}, headers=H).status_code == 422)
check("зал создан", c.post("/venues/", json={"name": "Зал", "city": "О", "total_rows": 5, "seats_per_row": 10}, headers=H).status_code == 200)
ev = {"title": "Концерт", "event_date": "2030-01-01T10:00:00", "venue_id": 1, "price_standard": 100, "price_vip": 200}
check("мероприятие без входа -> 401", c.post("/events/", json=ev).status_code == 401)
check("мероприятие создано", c.post("/events/", json=ev, headers=H).status_code == 200)
check("чужое мероприятие нельзя отменить", c.delete("/events/1", headers=H2).status_code == 403)
check("список заказов без входа -> 401", c.get("/orders/").status_code == 401)
check("список покупателей без входа -> 401", c.get("/users/").status_code == 401)

# ---------- резервирование ----------
r = c.post("/holds/", json={"event_id": 1, "seats": [{"row": 3, "seat": 4}, {"row": 3, "seat": 5}]})
j = r.json()
check("резерв создан на ~10 минут", r.status_code == 200 and 595 <= j["seconds_left"] <= 600, r.text)
tok = j["hold_token"]
check("то же место другим покупателем -> 409", c.post("/holds/", json={"event_id": 1, "seats": [{"row": 3, "seat": 5}]}).status_code == 409)
check("удерживаемые места видны как занятые", {s["status"] for s in c.get("/orders/event/1/seats").json()} == {"held"})
check("свои места покупателю не скрыты как занятые", c.get("/orders/event/1/seats?hold_token=" + tok).json() == [])
e = c.post(f"/holds/{tok}/extend")
check("продление на 2 минуты", e.status_code == 200 and e.json()["seconds_left"] > 700, e.text)
c.post(f"/holds/{tok}/extend"); c.post(f"/holds/{tok}/extend")
check("четвёртое продление отклонено", c.post(f"/holds/{tok}/extend").status_code == 400)
expire_holds()
check("истёкший резерв -> 410", c.get(f"/holds/{tok}").status_code == 410)
check("место снова свободно", c.get("/orders/event/1/seats").json() == [])
check("место можно зарезервировать повторно", c.post("/holds/", json={"event_id": 1, "seats": [{"row": 3, "seat": 5}]}).status_code == 200)
expire_holds()

# ---------- заказ и оплата ----------
tok = c.post("/holds/", json={"event_id": 1, "seats": [{"row": 1, "seat": 1}, {"row": 4, "seat": 2}]}).json()["hold_token"]
body = {"event_id": 1, "user_email": "b@a.ru", "user_name": "B", "user_phone": "1", "consent_personal_data": True, "hold_token": tok, "idempotency_key": "k1"}
o = c.post("/orders/", json=body).json()
check("заказ в статусе pending, цена посчитана сервером (200+100)", o.get("status") == "pending" and o["total_price"] == 300.0, str(o))
check("повтор запроса с тем же ключом возвращает тот же заказ", c.post("/orders/", json=body).json()["order_id"] == o["order_id"])
check("оплата с чужим email -> 403", c.post(f"/orders/{o['order_id']}/pay", json={"email": "x@a.ru"}).status_code == 403)
p = c.post(f"/orders/{o['order_id']}/pay", json={"email": "b@a.ru"})
pj = p.json()
check("оплата: заказ paid, выпущено 2 билета", p.status_code == 200 and pj["status"] == "paid" and len(pj["tickets"]) == 2, p.text)
check("повторная оплата не дублирует билеты", c.post(f"/orders/{o['order_id']}/pay", json={"email": "b@a.ru"}).json()["tickets"] == pj["tickets"])
check("проданное место нельзя зарезервировать", c.post("/holds/", json={"event_id": 1, "seats": [{"row": 1, "seat": 1}]}).status_code == 409)

tk2 = c.post("/holds/", json={"event_id": 1, "seats": [{"row": 5, "seat": 5}]}).json()["hold_token"]
o2 = c.post("/orders/", json={**body, "user_email": "z+fail@a.ru", "hold_token": tk2, "idempotency_key": "k2"}).json()
check("отказ платежа (+fail) -> 402", c.post(f"/orders/{o2['order_id']}/pay", json={"email": "z+fail@a.ru"}).status_code == 402)
expire_holds(tk2)
check("оплата после истечения брони -> 410", c.post(f"/orders/{o2['order_id']}/pay", json={"email": "z+fail@a.ru"}).status_code == 410)
check("заказ получил статус expired", [x for x in c.get("/orders/", headers=H).json() if x["id"] == o2["order_id"]][0]["status"] == "expired")
check("организатор видит свои заказы", len(c.get("/orders/", headers=H).json()) >= 1)
check("другой организатор чужих заказов не видит", c.get("/orders/", headers=H2).json() == [])

# ---------- PDF и проверка билета ----------
t1 = pj["tickets"][0]
r = c.get(f"/tickets/pdf?ticket_number={t1}&email=b@a.ru")
check("PDF-билет сформирован", r.status_code == 200 and r.content[:4] == b"%PDF")
check("PDF с чужим email -> 403", c.get(f"/tickets/pdf?ticket_number={t1}&email=x@a.ru").status_code == 403)
db = SessionLocal(); tk = db.query(models.Ticket).filter(models.Ticket.ticket_number == t1).first()
payload = qr_payload(t1, tk.event_id, tk.seat_id); db.close()
check("проверка без входа -> 401", c.post("/tickets/validate", json={"payload": payload}).status_code == 401)
check("поддельная подпись -> 400", c.post("/tickets/validate", json={"payload": payload[:-3] + "abc"}, headers=H).status_code == 400)
check("первое сканирование: проход разрешён", c.post("/tickets/validate", json={"payload": payload}, headers=H).status_code == 200)
v2 = c.post("/tickets/validate", json={"payload": payload}, headers=H)
check("повторное сканирование -> 409", v2.status_code == 409 and v2.json()["detail"]["message"] == "Билет уже использован")

# ---------- возврат ----------
check("возврат заказа с использованным билетом запрещён", c.post("/orders/cancel-by-ticket", json={"ticket_number": pj["tickets"][1], "email": "b@a.ru"}).status_code == 400)
tk3 = c.post("/holds/", json={"event_id": 1, "seats": [{"row": 2, "seat": 2}]}).json()["hold_token"]
o3 = c.post("/orders/", json={**body, "hold_token": tk3, "idempotency_key": "k3", "user_email": "q@a.ru"}).json()
p3 = c.post(f"/orders/{o3['order_id']}/pay", json={"email": "q@a.ru"}).json()
check("возврат оплаченного заказа", c.post("/orders/cancel-by-ticket", json={"ticket_number": p3["tickets"][0], "email": "q@a.ru"}).status_code == 200)
check("место после возврата снова доступно", c.post("/holds/", json={"event_id": 1, "seats": [{"row": 2, "seat": 2}]}).status_code == 200)

# ---------- гонка ----------
codes = []
def hold():
    cc = TestClient(app, raise_server_exceptions=False, headers=UA)
    codes.append(cc.post("/holds/", json={"event_id": 1, "seats": [{"row": 5, "seat": 9}]}).status_code)
th = [threading.Thread(target=hold) for _ in range(8)]
[t.start() for t in th]; [t.join() for t in th]
print("коды ответов при 8 одновременных запросах:", sorted(codes))
check("гонка: резерв получает ровно один покупатель, ошибок 500 нет", codes.count(200) == 1 and 500 not in codes)

# ---------- антифрод ----------
bot = TestClient(app, raise_server_exceptions=False, headers={"user-agent": "python-requests/2.0"})
for _ in range(25):
    bot.post("/holds/", json={"event_id": 1, "seats": [{"row": 1, "seat": 3}]})
check("поток запросов с одного IP блокируется (429)", bot.post("/holds/", json={"event_id": 1, "seats": [{"row": 1, "seat": 3}]}).status_code == 429)
check("журнал антифрода доступен только администратору", c.get("/holds/risk-events", headers=H).status_code == 403)

print("\nПровалено проверок:", failed)
sys.exit(1 if failed else 0)
