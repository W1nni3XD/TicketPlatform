"""Подпись QR-кода билета (HMAC-SHA256) и генерация PDF."""
import base64
import hashlib
import io
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.routers.auth import SECRET_KEY
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

_SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(("ticket-signing:" + SECRET_KEY).encode()).digest())
_PUBLIC_KEY = _SIGNING_KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

FONTS = Path(__file__).resolve().parents[1] / "static" / "fonts"
pdfmetrics.registerFont(TTFont("DV", str(FONTS / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DV-B", str(FONTS / "DejaVuSans-Bold.ttf")))


def sign(ticket_number: str, event_id: int, seat_id: int) -> str:
    msg = f"{ticket_number}|{event_id}|{seat_id}".encode()
    return base64.urlsafe_b64encode(_SIGNING_KEY.sign(msg)).decode().rstrip("=")


def public_key_b64() -> str:
    return base64.urlsafe_b64encode(_PUBLIC_KEY).decode().rstrip("=")


def qr_payload(ticket_number: str, event_id: int, seat_id: int) -> str:
    return f"TF1|{ticket_number}|{event_id}|{seat_id}|{sign(ticket_number, event_id, seat_id)}"


def verify_payload(payload: str):
    """Возвращает (ticket_number, event_id, seat_id) или None, если подпись неверна."""
    parts = payload.strip().split("|")
    if len(parts) != 5 or parts[0] != "TF1":
        return None
    try:
        number, event_id, seat_id, sig = parts[1], int(parts[2]), int(parts[3]), parts[4]
    except ValueError:
        return None
    try:
        raw_signature = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
        _SIGNING_KEY.public_key().verify(raw_signature, f"{number}|{event_id}|{seat_id}".encode())
    except (InvalidSignature, ValueError):
        return None
    return number, event_id, seat_id


def build_pdf(items: list[dict]) -> bytes:
    """items: список словарей с полями билета; одна страница A4 на билет."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    for it in items:
        c.setStrokeColorRGB(0.11, 0.78, 0.66); c.setLineWidth(3)
        c.roundRect(40, H - 560, W - 80, 500, 14)
        c.setFillColorRGB(0.11, 0.78, 0.66); c.setFont("DV-B", 26); c.drawString(65, H - 105, "TicketFlow")
        c.setFillColorRGB(0.5, 0.5, 0.5); c.setFont("DV", 11); c.drawRightString(W - 65, H - 100, "ЭЛЕКТРОННЫЙ БИЛЕТ")
        c.setFillColorRGB(0, 0, 0); c.setFont("DV-B", 20)
        c.drawString(65, H - 160, it["event_title"][:48])
        c.setFont("DV", 13)
        c.drawString(65, H - 190, f"Дата: {it['event_date']}")
        c.drawString(65, H - 212, f"Место проведения: {it['venue']}"[:75])
        c.setFont("DV-B", 15)
        c.drawString(65, H - 255, f"Ряд {it['row']}, место {it['seat']}   ({it['zone']})")
        c.setFont("DV", 12)
        c.drawString(65, H - 285, f"Владелец: {it['buyer']}")
        c.drawString(65, H - 305, f"Цена: {it['price']:.0f} ₽")
        c.drawString(65, H - 325, f"Номер билета: {it['ticket_number']}")
        widget = qr.QrCodeWidget(it["qr"], barLevel="M")
        x0, y0, x1, y1 = widget.getBounds()
        size = 160
        d = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
        d.add(widget)
        renderPDF.draw(d, c, W / 2 - size / 2, H - 560 + 60)
        c.setFont("DV", 9); c.setFillColorRGB(0.5, 0.5, 0.5)
        c.drawCentredString(W / 2, H - 560 + 45, "QR-код содержит цифровую подпись. Билет действителен один раз.")
        c.setFont("DV", 6.5)
        c.drawCentredString(W / 2, H - 560 + 30, it["qr"])   # текст QR для ручной проверки
        c.showPage()
    c.save()
    return buf.getvalue()
