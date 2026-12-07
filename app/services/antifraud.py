"""Простой антифрод на эвристических правилах (без машинного обучения).

Оценка риска 0–100. Пороги соответствуют таблице из ТЗ:
  0–30   — пропуск;
  31–60  — усиленная проверка (не более 4 билетов в заказе);
  61–100 — блокировка попытки резервирования.
"""
from datetime import datetime, timedelta
import hashlib

from fastapi import Request
from sqlalchemy.orm import Session

from app import models

SUSPICIOUS_AGENTS = ("curl", "python", "selenium", "headless", "puppeteer", "playwright", "bot", "scrapy")


def assess(db: Session, request: Request, email: str, action: str, seats_count: int,
           event_id: int = 0, delay_ms: int = 0, mouse_events: int = 0, key_events: int = 0) -> dict:
    ip = request.client.host if request.client else "unknown"
    ua = (request.headers.get("user-agent") or "")[:255]
    now = datetime.now()
    score, reasons = 0, []

    # 1. Частота попыток с одного IP за минуту
    recent = db.query(models.RiskEvent).filter(
        models.RiskEvent.ip_address == ip,
        models.RiskEvent.created_at >= now - timedelta(seconds=60)).count()
    if recent >= 20:
        score += 60; reasons.append(f"{recent} попыток за минуту с одного IP")
    elif recent >= 8:
        score += 35; reasons.append(f"{recent} попыток за минуту с одного IP")

    # 2. Много неудачных (заблокированных) попыток за 5 минут
    blocked = db.query(models.RiskEvent).filter(
        models.RiskEvent.ip_address == ip, models.RiskEvent.decision == "block",
        models.RiskEvent.created_at >= now - timedelta(minutes=5)).count()
    if blocked >= 3:
        score += 30; reasons.append("повторные блокировки за последние 5 минут")

    # 3. Подозрительный User-Agent
    ua_l = ua.lower()
    if not ua_l:
        score += 40; reasons.append("пустой User-Agent")
    elif any(k in ua_l for k in SUSPICIOUS_AGENTS):
        score += 40; reasons.append("User-Agent похож на скрипт или headless-браузер")

    # 4. Параметры заказа: много билетов сразу
    if seats_count >= 6:
        score += 25; reasons.append("запрошено максимальное число мест")
    elif seats_count >= 5:
        score += 15; reasons.append("запрошено 5 мест")

    # 5. Много резервирований с одного email за час
    if email:
        by_email = db.query(models.RiskEvent).filter(
            models.RiskEvent.email == email, models.RiskEvent.action == action,
            models.RiskEvent.created_at >= now - timedelta(hours=1)).count()
        if by_email >= 10:
            score += 30; reasons.append("много резервирований с одного email за час")

    # Клиентские поведенческие сигналы передаются интерфейсом при резервировании.
    if delay_ms > 0 and delay_ms < 150:
        score += 25; reasons.append("слишком малая задержка до действия")
    if delay_ms >= 1500 and mouse_events == 0 and key_events == 0:
        score += 15; reasons.append("нет событий пользователя перед действием")
    if mouse_events == 0 and key_events > 0 and delay_ms > 0:
        score += 10; reasons.append("необычная комбинация событий ввода")

    score = min(score, 100)
    if score <= 30:
        decision = "allow"
    elif score <= 60:
        decision = "limit" if seats_count > 4 else "allow"
        if seats_count > 4:
            reasons.append("усиленная проверка: лимит 4 билета")
    else:
        decision = "block"

    if event_id:
        session_hash = hashlib.sha256(f"{ip}|{ua}".encode()).hexdigest()
        db.add(models.BehaviorSignal(event_id=event_id, ip_address=ip, session_hash=session_hash,
                                     delay_ms=max(0, delay_ms), mouse_events=max(0, mouse_events),
                                     key_events=max(0, key_events), created_at=now))
    db.add(models.RiskEvent(ip_address=ip, user_agent=ua, email=email, action=action,
                            score=score, decision=decision, reasons="; ".join(reasons),
                            behavior_delay_ms=max(0, delay_ms), mouse_events=max(0, mouse_events),
                            key_events=max(0, key_events), created_at=now))   # время задаём в приложении, чтобы окна «за минуту» не зависели от часового пояса СУБД
    db.commit()
    return {"score": score, "decision": decision, "reasons": reasons}
