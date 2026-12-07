import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.database import engine, SessionLocal
from app.services.holds import cleanup_expired
from app import models
from app.routers import auth, events, venues, seats, orders, users, holds, tickets, sales

models.Base.metadata.create_all(bind=engine)

BASE_DIR = Path(__file__).resolve().parent

def _cleanup_job():
    db = SessionLocal()
    try:
        cleanup_expired(db)
    finally:
        db.close()


async def _cleanup_loop():
    """Фоновая задача: раз в 30 секунд освобождает просроченные резервы (замена Redis TTL)."""
    while True:
        try:
            await run_in_threadpool(_cleanup_job)
        except Exception as exc:     # сбой очистки не должен ронять приложение
            print("cleanup error:", exc)
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_cleanup_loop())
    yield
    task.cancel()


app = FastAPI(title="Ticket Platform", lifespan=lifespan)

# Интерфейс и API отдаются одним сервером (один origin), поэтому CORS не нужен.
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app.include_router(auth.router)
app.include_router(events.router)
app.include_router(venues.router)
app.include_router(seats.router)
app.include_router(orders.router)
app.include_router(users.router)
app.include_router(holds.router)
app.include_router(tickets.router)
app.include_router(sales.router)

@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(BASE_DIR / "static" / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/"})


# URL страницы -> имя шаблона
PAGES = {
    "/":          "index.html",
    "/afisha":    "Afisha.html",
    "/event":     "event.html",
    "/help":      "Help.html",
    "/return":    "return.html",
    "/login":     "login.html",
    "/register":  "register.html",
    "/register-buyer": "register_buyer.html",
    "/register2": "register2.html",
    "/dashboard": "dashboard.html",
    "/my-tickets": "my_tickets.html",
    "/validate":  "validate.html",
    "/sales-management": "sales.html",
}


def _make_page(template_name: str):
    def page(request: Request):
        return templates.TemplateResponse(request, template_name)
    return page


for _url, _tpl in PAGES.items():
    app.add_api_route(_url, _make_page(_tpl), methods=["GET"], include_in_schema=False)
