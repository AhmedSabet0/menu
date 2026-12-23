"""Customer-facing endpoints (no login). Access is by the table's QR token."""
import io
from typing import Literal

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import fiscal, ratelimit
from ..config import settings
from ..db import get_db
from ..models import Category, DiningTable, Invoice, MenuItem, Order, OrderItem, TableSession, Tenant, User, utcnow
from ..realtime import hub
from ..security import optional_user
from ..services import (
    arabic_labels, compute_totals, consume_stock, item_unit_cost, resolve_options, ser_menu_item, ser_order, ser_session,
)

router = APIRouter(prefix="/api/public", tags=["public"])


class OrderLineIn(BaseModel):
    menu_item_id: int
    qty: int = Field(ge=1, le=50)
    notes: str | None = Field(default=None, max_length=255)
    options: dict[str, list[str]] | None = None


class OrderIn(BaseModel):
    items: list[OrderLineIn] = Field(min_length=1, max_length=50)
    notes: str | None = Field(default=None, max_length=500)
    guests: int | None = Field(default=None, ge=1, le=60)


class CallIn(BaseModel):
    reason: Literal["waiter", "bill"] = "waiter"


async def resolve_table(db: AsyncSession, token: str) -> tuple[DiningTable, Tenant]:
    table = (
        await db.execute(select(DiningTable).where(DiningTable.token == token, DiningTable.is_active))
    ).scalar_one_or_none()
    tenant = await db.get(Tenant, table.tenant_id) if table else None
    if not table or not tenant or not tenant.is_active:
        raise HTTPException(404, "Table not found")
    return table, tenant


async def open_session_for(db: AsyncSession, table: DiningTable) -> TableSession | None:
    return (
        await db.execute(
            select(TableSession)
            .where(TableSession.table_id == table.id, TableSession.status == "open")
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


@router.get("/t/{token}")
async def get_menu(token: str, db: AsyncSession = Depends(get_db)):
    table, tenant = await resolve_table(db, token)
    session = await open_session_for(db, table)
    cats = (
        await db.execute(
            select(Category)
            .where(Category.tenant_id == tenant.id, Category.is_active)
            .order_by(Category.sort_order, Category.id)
        )
    ).scalars().all()
    items = (
        await db.execute(
            select(MenuItem)
            .where(MenuItem.tenant_id == tenant.id, MenuItem.archived_at.is_(None))
            .order_by(MenuItem.sort_order, MenuItem.id)
        )
    ).scalars().all()
    menu = []
    for c in cats:
        c_items = [ser_menu_item(i) for i in items if i.category_id == c.id]
        for i in c_items:
            i["available"] = i["is_available"] and i["in_stock"]
        if c_items:
            menu.append({"id": c.id, "name": c.name, "name_ar": c.name_ar, "note": c.note, "note_ar": c.note_ar,
                         "image_url": c.image_url, "items": c_items})
    return {
        "restaurant": {"name": tenant.name, "currency": tenant.currency, "branding": tenant.branding or {},
                       "address": tenant.address, "phone": tenant.phone,
                       "vat_rate": tenant.vat_rate, "service_rate": tenant.service_rate,
                       "vat_on_service": tenant.vat_on_service,
                       "prices_include_vat": bool(tenant.prices_include_vat)},
        "table": {"number": table.number, "guests": session.guests if session else None},
        "menu": menu,
    }


@router.post("/t/{token}/orders", status_code=201)
async def place_order(
    token: str, body: OrderIn, request: Request,
    user: User | None = Depends(optional_user), db: AsyncSession = Depends(get_db),
):
    table, tenant = await resolve_table(db, token)
    staff = user if user and user.tenant_id == tenant.id else None  # a waiter ordering for the table
    if not staff:
        ratelimit.check(f"order:{table.id}", 30, 600)

    ids = {line.menu_item_id for line in body.items}
    found = (
        await db.execute(select(MenuItem).where(MenuItem.id.in_(ids), MenuItem.tenant_id == tenant.id))
    ).scalars().all()
    by_id = {m.id: m for m in found}
    lines = []
    for line in body.items:
        item = by_id.get(line.menu_item_id)
        if not item or item.archived_at or not item.is_available or not item.category.is_active:
            raise HTTPException(409, f"Item {line.menu_item_id} is not available")
        extra, labels = resolve_options(item, line.options)
        lines.append((item, line, extra, labels))

    session = await open_session_for(db, table)
    if not session:
        try:
            async with db.begin_nested():  # savepoint: two phones may open the table at once
                session = TableSession(tenant_id=tenant.id, table_id=table.id)
                db.add(session)
                await db.flush()
        except IntegrityError:
            session = await open_session_for(db, table)

    if body.guests and not session.guests:
        session.guests = body.guests

    order = Order(tenant_id=tenant.id, session_id=session.id, table_id=table.id, notes=body.notes,
                  placed_by=staff.id if staff else None)
    db.add(order)
    await db.flush()

    await consume_stock(db, tenant.id, [(item, line.qty) for item, line, _, _ in lines], ref=f"order:{order.id}")

    for item, line, extra, labels in lines:
        db.add(OrderItem(
            tenant_id=tenant.id, order_id=order.id, menu_item_id=item.id, name=item.name,
            name_ar=item.name_ar, options_ar=arabic_labels(item, labels), unit_price=item.price + extra, unit_cost=item_unit_cost(item), qty=line.qty, options=labels or None,
            notes=line.notes, station=item.category.station,
        ))
    await db.commit()

    order = (
        await db.execute(select(Order).where(Order.id == order.id).execution_options(populate_existing=True))
    ).scalar_one()
    payload = ser_order(order)
    await hub.broadcast(tenant.id, "order.new", payload)
    order_subtotal = sum(i["line_total"] for i in payload["items"])
    return {"order": payload, "order_totals": compute_totals(order_subtotal, tenant)}


@router.get("/t/{token}/bill")
async def current_bill(token: str, db: AsyncSession = Depends(get_db)):
    table, tenant = await resolve_table(db, token)
    session = await open_session_for(db, table)
    return {"currency": tenant.currency, "session": ser_session(session, tenant) if session else None}


@router.post("/t/{token}/call")
async def call_staff(token: str, body: CallIn, db: AsyncSession = Depends(get_db)):
    table, tenant = await resolve_table(db, token)
    ratelimit.check(f"call:{table.id}", 12, 300)
    if body.reason == "bill":
        session = await open_session_for(db, table)
        if not session:
            raise HTTPException(409, "No open bill for this table")
        session.bill_requested = True
    table.call_reason, table.call_at = body.reason, utcnow()
    await db.commit()
    await hub.broadcast(tenant.id, "table.call", {"table_number": table.number, "reason": body.reason})
    return {"ok": True}


@router.get("/qr/{token}.png")
async def table_qr(token: str, db: AsyncSession = Depends(get_db)):
    await resolve_table(db, token)
    img = qrcode.make(f"{settings.public_base_url.rstrip('/')}/m/{token}", box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/receipts/{uuid}")
async def check_receipt(uuid: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Opened from the code printed on a receipt: shows what the system recorded."""
    ratelimit.check(f"receipt:{ratelimit.client_ip(request)}", 60, 600)
    inv = (await db.execute(select(Invoice).where(Invoice.uuid == uuid.lower()))).scalar_one_or_none()
    if not inv:
        raise HTTPException(404, "Receipt not found")
    tenant = await db.get(Tenant, inv.tenant_id)
    session = await db.get(TableSession, inv.session_id)
    return {
        "restaurant": {"name": tenant.name, "tax_id": tenant.tax_id, "currency": tenant.currency,
                       "logo_url": (tenant.branding or {}).get("logo_url")},
        "serial": inv.serial, "uuid": inv.uuid, "created_at": inv.created_at, "table_number": inv.table_number,
        "subtotal": inv.subtotal, "discount": inv.discount, "service": inv.service, "vat": inv.vat, "total": inv.total,
        "prices_include_vat": inv.net_sales is not None and inv.subtotal - inv.discount != inv.net_sales,
        "lines": [{k: line[k] for k in ("name", "name_ar", "options", "options_ar", "qty", "line_total")} for line in fiscal.invoice_lines(session)],
        "intact": fiscal.check_invoice(inv, inv.previous_uuid) is None,
    }


@router.get("/receipts/{uuid}/qr.png")
async def receipt_qr(uuid: str):
    if len(uuid) != 64 or not uuid.isalnum():
        raise HTTPException(404, "Not found")
    img = qrcode.make(f"{settings.public_base_url.rstrip('/')}/r/{uuid}", box_size=6, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
