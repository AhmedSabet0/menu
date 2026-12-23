"""Tax authority portal (read-only) and the owner's own tax page.

Inspectors only see restaurants whose owner agreed to share sales data, and
every restaurant an inspector opens is written to a log the owner can read.
"""
import csv
import io
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, fiscal
from ..db import get_db
from ..figures import add_up, breakdowns, dec, period, tenant_figures
from ..models import AuditLog, Category, Expense, Invoice, MenuItem, Role, TableSession, Tenant, User, utcnow
from ..security import MANAGERS, require_roles, tenant_staff

router = APIRouter(prefix="/api", tags=["tax"])
inspector = require_roles(Role.TAX)
FROM, TO = Query(default=None, alias="from"), Query(default=None, alias="to")
PAGE = 100


# ----------------------------------------------------------------- helpers
def csv_cell(value):
    """Neutralize text that a spreadsheet would run as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return "" if value is None else value


def csv_response(name: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows([[csv_cell(v) for v in row] for row in rows])
    # BOM so Excel opens Arabic names correctly
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


def ser_seller(t: Tenant) -> dict:
    return {"id": t.id, "name": t.name, "tax_id": t.tax_id, "currency": t.currency, "is_active": t.is_active,
            "activity_code": t.activity_code, "governorate": t.governorate, "city": t.city,
            "address": " ".join(x for x in (t.building_no, t.street) if x) or t.address, "phone": t.phone,
            "vat_rate": t.vat_rate, "service_rate": t.service_rate, "prices_include_vat": bool(t.prices_include_vat),
            "since": t.created_at, "logo_url": (t.branding or {}).get("logo_url")}


def ser_receipt(i: Invoice) -> dict:
    return {"id": i.id, "serial": i.serial, "uuid": i.uuid, "created_at": i.created_at, "table_number": i.table_number,
            "guests": i.guests, "subtotal": i.subtotal, "discount": i.discount, "service": i.service, "vat": i.vat,
            "net_sales": i.net_sales if i.net_sales is not None else i.subtotal - i.discount,
            "total": i.total, "payment_method": i.payment_method,
            "prices_include_vat": i.net_sales is not None and i.net_sales != i.subtotal - i.discount}


async def shared_tenant(db: AsyncSession, tenant_id: int) -> Tenant:
    t = await db.get(Tenant, tenant_id)
    if not t or not t.tax_consent_at:
        raise HTTPException(404, "Not found")
    return t


async def log_visit(db: AsyncSession, tenant: Tenant, user: User) -> None:
    recent = (await db.execute(select(AuditLog.id).where(
        AuditLog.tenant_id == tenant.id, AuditLog.user_id == user.id, AuditLog.action == "inspector_viewed",
        AuditLog.created_at > utcnow() - timedelta(hours=1)).limit(1))).first()
    if not recent:
        audit.log(db, tenant.id, user.id, "inspector_viewed")
        await db.commit()


async def all_figures(db: AsyncSession, date_from: date | None, date_to: date | None) -> tuple[date, date, list[tuple[Tenant, dict]]]:
    tenants = (await db.execute(select(Tenant).where(Tenant.tax_consent_at.is_not(None)).order_by(Tenant.name))).scalars().all()
    first, last, _, _ = period("Africa/Cairo", date_from, date_to)
    by_zone = defaultdict(list)
    for t in tenants:
        by_zone[t.timezone].append(t.id)
    figures: dict[int, dict] = {}
    for zone, ids in by_zone.items():
        _, _, start, end = period(zone, first, last)
        figures |= await tenant_figures(db, ids, first, last, start, end)
    return first, last, [(t, figures[t.id]) for t in tenants]


def flags(t: Tenant, f: dict) -> list[str]:
    """Plain signals worth a second look. They are hints, not accusations."""
    out = []
    if not (t.tax_id or "").strip():
        out.append("no_tax_id")
    if f["invoices"] and not Decimal(t.vat_rate):
        out.append("zero_vat")
    if f["voided_value"] > f["net_sales"] * Decimal("0.1") and f["voided_items"] > 2:
        out.append("many_voids")
    if f["discount"] > f["subtotal"] * Decimal("0.15") and f["discount"]:
        out.append("high_discounts")
    if f["invoices"] and f["cost_coverage"] is not None and f["cost_coverage"] < 50:
        out.append("cost_incomplete")
    if f["visits_without_guest_count"] * 2 > f["invoices"]:
        out.append("guests_incomplete")
    return out


# --------------------------------------------------------- inspector portal
@router.get("/tax/overview")
async def overview(date_from: date | None = FROM, date_to: date | None = TO,
                   _: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    first, last, rows = await all_figures(db, date_from, date_to)
    by_currency = defaultdict(list)
    for t, f in rows:
        by_currency[t.currency].append(f)
    return {
        "from": first.isoformat(), "to": last.isoformat(),
        "restaurants": [{**ser_seller(t), "figures": f, "flags": flags(t, f)} for t, f in rows],
        "totals": [{"currency": c, "restaurants": len(fs), **add_up(fs)} for c, fs in by_currency.items()],
    }


@router.get("/tax/overview.csv")
async def overview_csv(date_from: date | None = FROM, date_to: date | None = TO,
                       _: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    first, last, rows = await all_figures(db, date_from, date_to)
    keys = ["invoices", "guests", "total", "vat", "net_sales", "net_service", "discount", "cost", "consumption",
            "purchases", "expenses", "net_profit", "voided_items", "voided_value"]
    return csv_response(f"restaurants-{first}-{last}.csv", ["name", "tax_id", "governorate", "currency", *keys],
                        [[t.name, t.tax_id, t.governorate, t.currency, *(f[k] for k in keys)] for t, f in rows])


@router.get("/tax/integrity")
async def integrity(_: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    ids = (await db.execute(select(Tenant.id).where(Tenant.tax_consent_at.is_not(None)))).scalars().all()
    return {tid: await fiscal.verify_chain(db, tid) for tid in ids}


@router.get("/tax/restaurants/{tenant_id}")
async def restaurant(tenant_id: int, date_from: date | None = FROM, date_to: date | None = TO,
                     user: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    t = await shared_tenant(db, tenant_id)
    first, last, start, end = period(t.timezone, date_from, date_to)
    f = (await tenant_figures(db, [t.id], first, last, start, end))[t.id]
    details = await breakdowns(db, t.id, t.timezone, start, end)
    details.pop("by_cashier_id")  # staff names are not the inspector's business
    spent = await db.execute(select(Expense.category, func.sum(Expense.amount)).where(
        Expense.tenant_id == t.id, Expense.spent_on >= first, Expense.spent_on <= last).group_by(Expense.category))
    changes = (await db.execute(select(AuditLog).where(
        AuditLog.tenant_id == t.id, AuditLog.action == "tax_settings_changed",
        AuditLog.created_at >= start, AuditLog.created_at < end).order_by(AuditLog.id.desc()).limit(20))).scalars()
    result = {
        "from": first.isoformat(), "to": last.isoformat(), "restaurant": ser_seller(t), "figures": f,
        "flags": flags(t, f), **details, "expenses_by_category": {c: dec(v) for c, v in spent},
        "setting_changes": [{"at": a.created_at, "details": a.details} for a in changes],
        "integrity": await fiscal.verify_chain(db, t.id), "eta_missing": fiscal.eta_missing(t),
    }
    await log_visit(db, t, user)
    return result


async def receipts_between(db: AsyncSession, t: Tenant, date_from, date_to):
    first, last, start, end = period(t.timezone, date_from, date_to)
    return first, last, (Invoice.tenant_id == t.id, Invoice.created_at >= start, Invoice.created_at < end)


async def receipts_page(db: AsyncSession, t: Tenant, date_from, date_to, page: int) -> dict:
    _, _, where = await receipts_between(db, t, date_from, date_to)
    total = (await db.execute(select(func.count()).select_from(Invoice).where(*where))).scalar_one()
    rows = (await db.execute(select(Invoice).where(*where).order_by(Invoice.created_at.desc(), Invoice.id.desc())
                             .limit(PAGE).offset((page - 1) * PAGE))).scalars()
    return {"total": total, "page": page, "pages": max(1, -(-total // PAGE)), "receipts": [ser_receipt(i) for i in rows]}


async def receipts_csv(db: AsyncSession, t: Tenant, date_from, date_to) -> Response:
    first, last, where = await receipts_between(db, t, date_from, date_to)
    rows = (await db.execute(select(Invoice).where(*where).order_by(Invoice.created_at, Invoice.id))).scalars()
    keys = ["serial", "created_at", "table_number", "guests", "subtotal", "discount", "net_sales", "service", "vat",
            "total", "payment_method", "uuid"]
    return csv_response(f"receipts-{t.slug}-{first}-{last}.csv", keys,
                        [[r[k].isoformat() if k == "created_at" else r[k] for k in keys] for r in map(ser_receipt, rows)])


async def receipt_detail(db: AsyncSession, tenant_id: int, invoice_id: int) -> dict:
    inv = await db.get(Invoice, invoice_id)
    if not inv or inv.tenant_id != tenant_id:
        raise HTTPException(404, "Not found")
    session = await db.get(TableSession, inv.session_id)
    doc = fiscal.loads(inv.fiscal_payload) if inv.fiscal_payload else None
    return {**ser_receipt(inv), "previous_uuid": inv.previous_uuid, "lines": fiscal.invoice_lines(session),
            "problem": fiscal.check_invoice(inv, inv.previous_uuid) if doc else None, "document": doc}


@router.get("/tax/restaurants/{tenant_id}/receipts")
async def restaurant_receipts(tenant_id: int, date_from: date | None = FROM, date_to: date | None = TO,
                              page: int = Query(default=1, ge=1),
                              _: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    return await receipts_page(db, await shared_tenant(db, tenant_id), date_from, date_to, page)


@router.get("/tax/restaurants/{tenant_id}/receipts.csv")
async def restaurant_receipts_csv(tenant_id: int, date_from: date | None = FROM, date_to: date | None = TO,
                                  user: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    t = await shared_tenant(db, tenant_id)
    await log_visit(db, t, user)
    return await receipts_csv(db, t, date_from, date_to)


@router.get("/tax/restaurants/{tenant_id}/receipts/{invoice_id}")
async def restaurant_receipt(tenant_id: int, invoice_id: int,
                             _: User = Depends(inspector), db: AsyncSession = Depends(get_db)):
    t = await shared_tenant(db, tenant_id)
    return await receipt_detail(db, t.id, invoice_id)


# -------------------------------------------------------- owner's tax page
@router.get("/my-tax")
async def my_tax(date_from: date | None = FROM, date_to: date | None = TO,
                 user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    t = await db.get(Tenant, user.tenant_id)
    first, last, start, end = period(t.timezone, date_from, date_to)
    f = (await tenant_figures(db, [t.id], first, last, start, end))[t.id]
    live = (MenuItem.tenant_id == t.id, MenuItem.archived_at.is_(None))
    items = (await db.execute(select(func.count()).select_from(MenuItem).where(*live))).scalar_one()
    coded = (await db.execute(select(func.count()).select_from(MenuItem)
                              .where(*live, func.coalesce(MenuItem.tax_code, "") != ""))).scalar_one()
    names = {u.id: u.full_name for u in (await db.execute(
        select(User).where((User.tenant_id == t.id) | (User.role == Role.TAX)))).scalars()}
    logs = (await db.execute(select(AuditLog).where(AuditLog.tenant_id == t.id)
                             .order_by(AuditLog.id.desc()).limit(60))).scalars()
    return {
        "from": first.isoformat(), "to": last.isoformat(), "seller": {**ser_seller(t), **{
            k: getattr(t, k) for k in ("street", "building_no", "branch_code", "pos_serial")}},
        "shared_since": t.tax_consent_at, "eta_missing": fiscal.eta_missing(t),
        "items": items, "items_with_code": coded, "figures": f, "integrity": await fiscal.verify_chain(db, t.id),
        "log": [{"at": a.created_at, "action": a.action, "who": names.get(a.user_id, "-"), "details": a.details} for a in logs],
    }


@router.post("/my-tax/share")
async def share(user: User = Depends(tenant_staff(Role.OWNER)), db: AsyncSession = Depends(get_db)):
    """The owner agrees to show sales data to tax inspectors."""
    t = await db.get(Tenant, user.tenant_id)
    if not t.tax_consent_at:
        t.tax_consent_at = utcnow()
        audit.log(db, t.id, user.id, "tax_sharing_on")
        await db.commit()
    return {"shared_since": t.tax_consent_at}


@router.get("/my-tax/receipts.csv")
async def my_receipts_csv(date_from: date | None = FROM, date_to: date | None = TO,
                          user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    return await receipts_csv(db, await db.get(Tenant, user.tenant_id), date_from, date_to)


@router.get("/my-tax/eta-receipts.json")
async def eta_export(date_from: date | None = FROM, date_to: date | None = TO, page: int = Query(default=1, ge=1),
                     user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    """Receipts in the ETA v1.2 structure, in batches of 500 (ETA's own batch limit)."""
    t = await db.get(Tenant, user.tenant_id)
    first, last, where = await receipts_between(db, t, date_from, date_to)
    rows = (await db.execute(select(Invoice.fiscal_payload).where(*where, Invoice.fiscal_payload.is_not(None))
                             .order_by(Invoice.serial).limit(500).offset((page - 1) * 500))).scalars().all()
    return Response('{"receipts":[' + ",".join(rows) + "]}", media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="eta-receipts-{t.slug}-{first}-{last}-{page}.json"'})


class TaxCodeIn(BaseModel):
    item_id: int
    tax_code: str = ""


@router.get("/my-tax/item-codes")
async def item_codes(user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(
        select(MenuItem.id, MenuItem.name, MenuItem.name_ar, MenuItem.tax_code, Category.name)
        .join(Category, Category.id == MenuItem.category_id)
        .where(MenuItem.tenant_id == user.tenant_id, MenuItem.archived_at.is_(None))
        .order_by(Category.sort_order, Category.id, MenuItem.sort_order, MenuItem.id))
    return [{"id": i, "name": n, "name_ar": ar, "tax_code": code or "", "category": c} for i, n, ar, code, c in rows]


@router.put("/my-tax/item-codes")
async def save_item_codes(body: list[TaxCodeIn], user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    codes = {c.item_id: "".join(c.tax_code.split())[:100] or None for c in body}
    items = (await db.execute(select(MenuItem).where(MenuItem.id.in_(codes), MenuItem.tenant_id == user.tenant_id))).scalars()
    saved = 0
    for item in items:
        item.tax_code = codes[item.id]
        saved += 1
    await db.commit()
    return {"saved": saved}
