"""AI menu import: upload pages -> background reading -> review -> publish."""
import asyncio
import json
import logging
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import ai_menu, audit, media, theme
from ..config import settings
from ..db import SessionLocal, get_db
from ..models import Category, MenuImport, MenuItem, Tenant, User, utcnow
from ..realtime import hub
from ..security import MANAGERS, tenant_staff

log = logging.getLogger("qr.menu_import")
router = APIRouter(prefix="/api", tags=["ai-menu"])
_tasks: set[asyncio.Task] = set()
SIZE_AR = json.loads((Path(__file__).parent.parent / "static/i18n/ar.json").read_text(encoding="utf-8"))["size"]
MAX_FILES = 20
MAX_TOTAL = 60 * 1024 * 1024


def ser_import(m: MenuImport, full: bool = True) -> dict:
    data = {"id": m.id, "status": m.status, "error": m.error, "pages": m.pages or [], "pages_done": m.pages_done,
            "warnings": m.warnings or [], "created_at": m.created_at}
    if full:
        data["draft"] = m.draft
    else:
        data["items"] = sum(len(c["items"]) for c in (m.draft or {}).get("categories", []))
    return data


async def owned(db: AsyncSession, import_id: int, tenant_id: int, lock: bool = False) -> MenuImport:
    m = await db.get(MenuImport, import_id, with_for_update=lock or None, populate_existing=True)
    if not m or m.tenant_id != tenant_id:
        raise HTTPException(404, "Not found")
    return m


async def reading_job(import_id: int, tenant_id: int, pages: list[str]) -> None:
    """Runs after the response was sent; the page polls for the result."""
    async def on_page():
        async with SessionLocal() as db:
            await db.execute(update(MenuImport).where(MenuImport.id == import_id)
                             .values(pages_done=MenuImport.pages_done + 1))
            await db.commit()

    values: dict
    try:
        images = await asyncio.to_thread(lambda: [media.load(u) for u in pages])
        draft, warnings, cost = await ai_menu.read_menu(
            images, lambda img: media.save(img, tenant_id, "items", 900), on_page)
        values = {"status": "ready", "draft": draft, "warnings": warnings, "cost_usd": cost}
    except ai_menu.AIError as e:
        values = {"status": "failed", "error": str(e)}
    except Exception:
        log.exception("menu import %s crashed", import_id)
        values = {"status": "failed", "error": "Something went wrong while reading the menu. Try again."}
    async with SessionLocal() as db:
        await db.execute(update(MenuImport).where(MenuImport.id == import_id).values(**values))
        await db.commit()


def start_reading(m: MenuImport) -> None:
    task = asyncio.create_task(reading_job(m.id, m.tenant_id, list(m.pages)))
    _tasks.add(task)  # keep a reference, or the task may be garbage-collected
    task.add_done_callback(_tasks.discard)


async def fail_interrupted(db: AsyncSession) -> None:
    """On startup: readings that were running when the server stopped."""
    await db.execute(update(MenuImport).where(MenuImport.status == "processing")
                     .values(status="failed", error="The server restarted during the reading. Try again."))
    await db.commit()


async def check_can_start(db: AsyncSession, tenant_id: int) -> None:
    if not settings.openrouter_api_key:
        raise HTTPException(503, "AI menu reading is not switched on yet. The platform admin has to add an OpenRouter API key.")
    rows = (await db.execute(
        select(MenuImport.status, func.count()).where(
            MenuImport.tenant_id == tenant_id, MenuImport.created_at > utcnow() - timedelta(days=1))
        .group_by(MenuImport.status))).all()
    counts = dict(rows)
    if counts.get("processing"):
        raise HTTPException(409, "A menu is being read right now. Wait until it finishes.")
    if sum(counts.values()) >= settings.ai_imports_per_day:
        raise HTTPException(429, f"You reached today's limit of {settings.ai_imports_per_day} AI readings. Try again tomorrow.")


@router.get("/menu-imports")
async def list_imports(user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(MenuImport).where(MenuImport.tenant_id == user.tenant_id)
                             .order_by(MenuImport.id.desc()).limit(10))).scalars()
    return {"enabled": bool(settings.openrouter_api_key), "max_pages": settings.ai_max_pages,
            "imports": [ser_import(m, full=False) for m in rows]}


@router.post("/menu-imports", status_code=202)
async def create_import(
    files: list[UploadFile] = File(...),
    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db),
):
    # Lock the tenant row so two quick clicks can't start two paid readings
    await db.execute(select(Tenant.id).where(Tenant.id == user.tenant_id).with_for_update())
    await check_can_start(db, user.tenant_id)
    if len(files) > MAX_FILES:
        raise HTTPException(413, f"Upload up to {MAX_FILES} files at a time.")
    pages, total = [], 0
    for f in files:
        data = await f.read(media.MAX_BYTES * 2 + 1)
        total += len(data)
        is_pdf = data[:1024].lstrip().startswith(b"%PDF")
        if len(data) > media.MAX_BYTES * (2 if is_pdf else 1) or total > MAX_TOTAL:
            raise HTTPException(413, "These files are too large. Use photos up to 12 MB and PDFs up to 24 MB.")
        if is_pdf:
            pages += await asyncio.to_thread(media.pdf_pages, data, settings.ai_max_pages)
        else:
            pages.append(await asyncio.to_thread(media.open_image, data))
        if len(pages) > settings.ai_max_pages:
            raise HTTPException(413, f"This menu has too many pages (the limit is {settings.ai_max_pages}).")
    urls = [await asyncio.to_thread(media.save, p, user.tenant_id, "menus", 7000, 90) for p in pages]
    m = MenuImport(tenant_id=user.tenant_id, user_id=user.id, pages=urls, model=settings.openrouter_model[:120])
    db.add(m)
    await db.commit()
    start_reading(m)
    return ser_import(m)


@router.get("/menu-imports/{import_id}")
async def get_import(import_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    return ser_import(await owned(db, import_id, user.tenant_id))


@router.post("/menu-imports/{import_id}/retry", status_code=202)
async def retry_import(import_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    old = await owned(db, import_id, user.tenant_id)
    if old.status != "failed":
        raise HTTPException(409, "Only a failed reading can be repeated.")
    await check_can_start(db, user.tenant_id)
    m = MenuImport(tenant_id=user.tenant_id, user_id=user.id, pages=old.pages, model=settings.openrouter_model[:120])
    db.add(m)
    await db.commit()
    start_reading(m)
    return ser_import(m)


@router.put("/menu-imports/{import_id}/draft")
async def save_draft(import_id: int, body: ai_menu.Draft,
                     user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    m = await owned(db, import_id, user.tenant_id, lock=True)
    if m.status != "ready":
        raise HTTPException(409, "This menu can't be edited anymore.")
    m.draft = body.model_dump(mode="json")
    await db.commit()
    return ser_import(m)


class PublishIn(BaseModel):
    draft: ai_menu.Draft
    mode: Literal["replace", "append"] = "replace"
    apply_theme: bool = True


def draft_options(item: ai_menu.DraftItem) -> tuple[Decimal, list[dict] | None]:
    """Sizes become a required 'Size' choice whose prices are differences from the cheapest size."""
    groups, price = [], item.price
    if item.sizes:
        price = min(s.price for s in item.sizes)
        groups.append({"name": "Size", "name_ar": SIZE_AR, "required": True, "multi": False,
                       "choices": [{"name": s.name, "name_ar": s.name_ar or None, "price": float(s.price - price)}
                                   for s in item.sizes]})
    for o in item.options:
        name = o.name if o.name.casefold() != "size" or not item.sizes else f"{o.name} +"
        groups.append({"name": name, "name_ar": o.name_ar or None, "required": o.required, "multi": o.multi,
                       "choices": [{"name": c.name, "name_ar": c.name_ar or None, "price": float(c.price)} for c in o.choices]})
    return price, groups or None


@router.post("/menu-imports/{import_id}/publish")
async def publish(import_id: int, body: PublishIn,
                  user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    m = await owned(db, import_id, user.tenant_id, lock=True)
    if m.status != "ready":
        raise HTTPException(409, "This menu was already published." if m.status == "published" else "This menu is not ready.")
    categories = [c for c in body.draft.categories if c.items]
    if not categories:
        raise HTTPException(422, "There are no items to publish.")
    no_price = [i.name for c in categories for i in c.items if i.price is None and not i.sizes]
    if no_price:
        raise HTTPException(422, "Add a price for: " + ", ".join(no_price[:8]) + ("..." if len(no_price) > 8 else ""))

    tenant = await db.get(Tenant, user.tenant_id)
    live = select(Category).where(Category.tenant_id == tenant.id, Category.archived_at.is_(None))
    if body.mode == "replace":
        # Old dishes are archived, not deleted: past bills still point to them
        now = utcnow()
        await db.execute(update(MenuItem).where(MenuItem.tenant_id == tenant.id, MenuItem.archived_at.is_(None))
                         .values(archived_at=now, is_available=False))
        await db.execute(update(Category).where(Category.tenant_id == tenant.id, Category.archived_at.is_(None))
                         .values(archived_at=now, is_active=False))
        existing, position = {}, 0
    else:
        current = (await db.execute(live.order_by(Category.sort_order))).scalars().all()
        existing = {c.name.casefold(): c for c in current}
        position = max((c.sort_order for c in current), default=-1) + 1

    count = 0
    for c in categories:
        cat = existing.get(c.name.casefold())
        if not cat:
            cat = Category(tenant_id=tenant.id, name=c.name, name_ar=c.name_ar or None, note=c.note or None,
                           note_ar=c.note_ar or None, station=c.station, sort_order=position)
            position += 1
            db.add(cat)
            await db.flush()
            existing[c.name.casefold()] = cat
        for item in c.items:
            price, options = draft_options(item)
            db.add(MenuItem(
                tenant_id=tenant.id, category_id=cat.id, name=item.name, name_ar=item.name_ar or None,
                description=item.description or None, description_ar=item.description_ar or None,
                price=price, options=options, image_url=item.image_url or None, sort_order=count,
            ))
            count += 1

    if body.apply_theme and body.draft.theme:
        t = body.draft.theme
        tenant.branding = {**(tenant.branding or {}), **theme.derive(t.bg, t.primary, t.accent),
                           "heading_font": theme.FONTS[t.font]}
    m.draft = body.draft.model_dump(mode="json")
    m.status = "published"
    audit.log(db, tenant.id, user.id, "menu_published", items=count, mode=body.mode)
    await db.commit()
    await hub.broadcast(tenant.id, "menu.updated", {})
    return {"items": count, "categories": len(categories)}
