from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import media, models  # noqa: F401  (models: register tables)
from .db import Base, SessionLocal, engine
from .migrate import run_migrations
from .realtime import hub
from .routers import admin, auth, inventory, menu, menu_import, orders, public, reports, tax
from .security import user_from_token
from .seed import seed

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    # MVP: create tables on boot. For production schema changes use Alembic.
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await run_migrations(engine)
    async with SessionLocal() as db:
        await seed(db)
        await menu_import.fail_interrupted(db)
    yield
    await engine.dispose()


app = FastAPI(title="QR Order SaaS", version="2.0.0", lifespan=lifespan)

for r in (public.router, auth.router, admin.router, menu.router, menu_import.router, orders.router,
          inventory.router, reports.router, tax.router):
    app.include_router(r)


@app.middleware("http")
async def response_headers(request: Request, call_next):
    res = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        res.headers.setdefault("Cache-Control", "no-store")
    elif path.startswith(("/uploads/", "/static/fonts/")):
        res.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # names never repeat
    else:
        res.headers.setdefault("Cache-Control", "no-cache")  # re-check, so updates show at once
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["X-Frame-Options"] = "SAMEORIGIN"
    res.headers["Referrer-Policy"] = "same-origin"
    return res


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(STATIC / "icons" / "icon-192.png")


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.websocket("/ws")
async def staff_socket(ws: WebSocket, token: str):
    """Live feed for kitchen/bar/cashier screens. Auth: ?token=<JWT>."""
    async with SessionLocal() as db:
        try:
            user = await user_from_token(token, db)
        except Exception:
            await ws.close(code=4401)
            return
    if user.tenant_id is None:
        await ws.close(code=4403)
        return
    await hub.connect(user.tenant_id, ws)
    try:
        while True:
            await ws.receive_text()  # keep-alive pings from the client
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(user.tenant_id, ws)


# ------------------------------------------------------------------ pages
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/uploads", StaticFiles(directory=media.root()), name="uploads")


def page(name: str):
    async def handler():
        return FileResponse(STATIC / f"{name}.html")
    return handler


app.get("/", include_in_schema=False)(lambda: RedirectResponse("/login"))
app.get("/login", include_in_schema=False)(page("login"))
app.get("/kitchen", include_in_schema=False)(page("kitchen"))
app.get("/cashier", include_in_schema=False)(page("cashier"))
app.get("/admin", include_in_schema=False)(page("admin"))
app.get("/signup", include_in_schema=False)(page("signup"))
app.get("/waiter", include_in_schema=False)(page("waiter"))
app.get("/tax", include_in_schema=False)(page("tax"))
app.get("/qr-cards", include_in_schema=False)(page("qr-cards"))


@app.get("/r/{uuid}", include_in_schema=False)
async def receipt_page(uuid: str):
    return FileResponse(STATIC / "receipt.html")


@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    # Served from the root so it may control every page
    return FileResponse(STATIC / "js" / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/m/{token}", include_in_schema=False)
async def customer_menu(token: str):
    return FileResponse(STATIC / "menu.html")
