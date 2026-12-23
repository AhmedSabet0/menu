"""Kitchen/bar display, cashier sessions, invoices."""
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, fiscal
from ..config import settings
from ..db import get_db
from ..figures import period
from ..models import (
    DiningTable, Invoice, ItemStatus, MenuItem, Order, OrderItem, Role, TableSession, Tenant, User, utcnow,
)
from ..realtime import hub
from ..security import tenant_staff
from ..services import (
    compute_totals, restore_stock, ser_order, ser_order_item, ser_session, session_cost, session_subtotal,
)

router = APIRouter(prefix="/api", tags=["orders"])

CASH_ROLES = (Role.OWNER, Role.MANAGER, Role.CASHIER)
FLOOR_ROLES = (*CASH_ROLES, Role.WAITER)

# Allowed forward moves for kitchen staff
FLOW = {
    ItemStatus.PENDING: {ItemStatus.PREPARING, ItemStatus.READY},
    ItemStatus.PREPARING: {ItemStatus.READY, ItemStatus.PENDING},
    ItemStatus.READY: {ItemStatus.SERVED, ItemStatus.PREPARING},
    ItemStatus.SERVED: set(),
    ItemStatus.CANCELLED: set(),
}


class ItemStatusIn(BaseModel):
    status: Literal["pending", "preparing", "ready", "served", "cancelled"]


class CloseIn(BaseModel):
    payment_method: Literal["cash", "card"]
    discount: Decimal = Field(default=Decimal("0"), ge=0)
    guests: int | None = Field(default=None, ge=1, le=200)
    force: bool = False


class GuestsIn(BaseModel):
    guests: int = Field(ge=1, le=200)


async def load_session(db: AsyncSession, session_id: int, tenant_id: int) -> TableSession:
    s = (await db.execute(
        select(TableSession).where(TableSession.id == session_id).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not s or s.tenant_id != tenant_id:
        raise HTTPException(404, "Session not found")
    return s


# ---------------------------------------------------------- kitchen display
@router.get("/kds")
async def kitchen_display(
    station: Literal["kitchen", "bar", "all"] = "kitchen",
    user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db),
):
    q = select(OrderItem.order_id).where(
        OrderItem.tenant_id == user.tenant_id, OrderItem.status.in_(ItemStatus.ACTIVE))
    if station != "all":
        q = q.where(OrderItem.station == station)
    order_ids = set((await db.execute(q)).scalars().all())
    if not order_ids:
        return []
    orders = (await db.execute(
        select(Order).where(Order.id.in_(order_ids)).order_by(Order.created_at)
        .execution_options(populate_existing=True)
    )).scalars().all()
    out = []
    for o in orders:
        data = ser_order(o)
        data["items"] = [
            i for i in data["items"]
            if i["status"] in ItemStatus.ACTIVE and (station == "all" or i["station"] == station)
        ]
        out.append(data)
    return out


@router.patch("/order-items/{item_id}")
async def update_item_status(
    item_id: int, body: ItemStatusIn,
    user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db),
):
    item = await db.get(OrderItem, item_id)
    if not item or item.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    if body.status == item.status:
        return ser_order_item(item)

    if body.status == ItemStatus.CANCELLED:
        if user.role not in CASH_ROLES:
            raise HTTPException(403, "Only cashier/manager can cancel items")
        if item.status == ItemStatus.SERVED:
            raise HTTPException(409, "Item already served")
        order = await db.get(Order, item.order_id)
        session = await db.get(TableSession, order.session_id)
        if session.status != "open":
            raise HTTPException(409, "Bill already closed")
        # Return ingredients only if nothing was cooked yet
        if item.status == ItemStatus.PENDING:
            await restore_stock(db, item, user.id)
        audit.log(db, user.tenant_id, user.id, "item_voided", item=item.name, qty=item.qty,
                  value=item.unit_price * item.qty, order_id=item.order_id, was=item.status)
    elif user.role == Role.WAITER and body.status != ItemStatus.SERVED:
        raise HTTPException(403, "Waiters can only mark ready items as served")
    elif body.status not in FLOW[item.status]:
        raise HTTPException(409, f"Can't move from {item.status} to {body.status}")

    item.status = body.status
    item.updated_at = utcnow()
    await db.commit()
    order = (await db.execute(
        select(Order).where(Order.id == item.order_id).execution_options(populate_existing=True)
    )).scalar_one()
    await hub.broadcast(user.tenant_id, "item.updated", {"item": ser_order_item(item), "table_number": order.table.number})
    return ser_order_item(item)


# ----------------------------------------------------------------- floor (waiters)
@router.get("/floor")
async def floor(user: User = Depends(tenant_staff(*FLOOR_ROLES)), db: AsyncSession = Depends(get_db)):
    """Every table with its live state, for the waiter screen."""
    tenant = await db.get(Tenant, user.tenant_id)
    tables = (await db.execute(
        select(DiningTable).where(DiningTable.tenant_id == tenant.id, DiningTable.is_active).order_by(DiningTable.id)
        .execution_options(populate_existing=True)
    )).scalars().all()
    sessions = {s.table_id: s for s in (await db.execute(
        select(TableSession).where(TableSession.tenant_id == tenant.id, TableSession.status == "open")
        .execution_options(populate_existing=True)
    )).scalars()}
    return [{
        "id": t.id, "number": t.number, "seats": t.seats, "token": t.token,
        "call_reason": t.call_reason, "call_at": t.call_at,
        "session": ser_session(sessions[t.id], tenant) if t.id in sessions else None,
    } for t in tables]


@router.post("/floor/{table_id}/answer")
async def answer_call(table_id: int, user: User = Depends(tenant_staff(*FLOOR_ROLES)), db: AsyncSession = Depends(get_db)):
    t = await db.get(DiningTable, table_id)
    if not t or t.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    t.call_reason = t.call_at = None
    await db.commit()
    await hub.broadcast(user.tenant_id, "table.answered", {"table_number": t.number})
    return {"ok": True}


@router.patch("/sessions/{session_id}/guests")
async def set_guests(
    session_id: int, body: GuestsIn,
    user: User = Depends(tenant_staff(*FLOOR_ROLES)), db: AsyncSession = Depends(get_db),
):
    s = await load_session(db, session_id, user.tenant_id)
    if s.status != "open":
        raise HTTPException(409, "Bill already closed")
    s.guests = body.guests
    await db.commit()
    return {"id": s.id, "guests": s.guests}


# --------------------------------------------------------------- cashier
@router.get("/sessions")
async def list_sessions(
    status: Literal["open", "closed"] = "open",
    user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db),
):
    tenant = await db.get(Tenant, user.tenant_id)
    rows = (await db.execute(
        select(TableSession)
        .where(TableSession.tenant_id == user.tenant_id, TableSession.status == status)
        .order_by(TableSession.opened_at.desc()).limit(200)
        .execution_options(populate_existing=True)
    )).scalars().all()
    return [ser_session(s, tenant) for s in rows]


@router.get("/sessions/{session_id}")
async def get_session(session_id: int, user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db)):
    tenant = await db.get(Tenant, user.tenant_id)
    return ser_session(await load_session(db, session_id, user.tenant_id), tenant)


@router.post("/sessions/{session_id}/close")
async def close_session(
    session_id: int, body: CloseIn,
    user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db),
):
    # The row lock serializes closings, so receipt serials have no gaps or duplicates
    tenant = (await db.execute(
        select(Tenant).where(Tenant.id == user.tenant_id).with_for_update().execution_options(populate_existing=True)
    )).scalar_one()
    s = await load_session(db, session_id, user.tenant_id)
    if s.status != "open":
        raise HTTPException(409, "Already closed")
    if body.discount > 0 and user.role == Role.CASHIER and body.discount > session_subtotal(s) * Decimal("0.2"):
        raise HTTPException(403, "Discount above 20% needs a manager")

    active = [i for o in s.orders for i in o.items if i.status in ItemStatus.ACTIVE]
    if active and not body.force:
        raise HTTPException(409, f"{len(active)} item(s) still being prepared. Use force to close anyway.")
    for i in active:  # closing the bill means they were delivered
        i.status = ItemStatus.SERVED

    if body.guests:
        s.guests = body.guests
    totals = compute_totals(session_subtotal(s), tenant, body.discount)
    inv = Invoice(
        tenant_id=tenant.id, session_id=s.id, table_number=s.table.number,
        subtotal=totals["subtotal"], discount=totals["discount"], service=totals["service"],
        vat=totals["vat"], total=totals["total"], net_sales=totals["net_sales"], cost=session_cost(s),
        guests=s.guests, payment_method=body.payment_method, cashier_id=user.id,
    )
    lines = fiscal.invoice_lines(s)
    ids = {line["menu_item_id"] for line in lines}
    codes = dict((await db.execute(select(MenuItem.id, MenuItem.tax_code).where(MenuItem.id.in_(ids)))).all()) if ids else {}
    await fiscal.issue(db, tenant, inv, lines, codes)

    s.status = "closed"
    s.closed_at = utcnow()
    s.table.call_reason = s.table.call_at = None
    db.add(inv)
    if inv.discount:
        audit.log(db, tenant.id, user.id, "discount_given", serial=inv.serial, discount=inv.discount, subtotal=inv.subtotal)
    await db.commit()
    await hub.broadcast(tenant.id, "session.closed", {"session_id": s.id, "table_number": s.table.number})
    return await invoice_detail(inv.id, user, db)


@router.post("/sessions/{session_id}/clear-bill-request")
async def clear_bill_request(session_id: int, user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db)):
    s = await load_session(db, session_id, user.tenant_id)
    s.bill_requested = False
    s.table.call_reason = s.table.call_at = None
    await db.commit()
    return {"ok": True}


# --------------------------------------------------------------- invoices
def ser_invoice(inv: Invoice) -> dict:
    return {
        "id": inv.id, "serial": inv.serial, "uuid": inv.uuid, "guests": inv.guests, "net_sales": inv.net_sales,
        "session_id": inv.session_id, "table_number": inv.table_number,
        "subtotal": inv.subtotal, "discount": inv.discount, "service": inv.service, "vat": inv.vat,
        "total": inv.total, "payment_method": inv.payment_method, "cashier_id": inv.cashier_id,
        "created_at": inv.created_at,
    }


@router.get("/invoices")
async def list_invoices(
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db),
):
    tenant = await db.get(Tenant, user.tenant_id)
    _, _, start, end = period(tenant.timezone, date_from, date_to)
    rows = (await db.execute(
        select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.created_at >= start, Invoice.created_at < end)
        .order_by(Invoice.id.desc())
    )).scalars()
    return [ser_invoice(i) for i in rows]


@router.get("/invoices/{invoice_id}")
async def invoice_detail(invoice_id: int, user: User = Depends(tenant_staff(*CASH_ROLES)), db: AsyncSession = Depends(get_db)):
    inv = await db.get(Invoice, invoice_id)
    if not inv or inv.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    tenant = await db.get(Tenant, user.tenant_id)
    s = await load_session(db, inv.session_id, user.tenant_id)
    cashier = await db.get(User, inv.cashier_id) if inv.cashier_id else None
    return {
        **ser_invoice(inv),
        "cashier_name": cashier.full_name if cashier else None,
        "lines": fiscal.invoice_lines(s),
        "verify_url": f"{settings.public_base_url.rstrip('/')}/r/{inv.uuid}" if inv.uuid else None,
        "restaurant": {"name": tenant.name, "address": tenant.address, "phone": tenant.phone,
                       "tax_id": tenant.tax_id, "currency": tenant.currency,
                       "vat_rate": tenant.vat_rate, "service_rate": tenant.service_rate,
                       "prices_include_vat": bool(tenant.prices_include_vat)},
    }
