"""One place that computes a restaurant's numbers.

The owner's reports and the tax portal both read from here, so they can never
show different figures for the same period.
"""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Expense, Ingredient, Invoice, ItemStatus, Order, OrderItem, StockMovement

ZERO = Decimal("0")
CENT = Decimal("0.01")


def dec(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


def period(tz_name: str | None, date_from: date | None, date_to: date | None) -> tuple[date, date, datetime, datetime]:
    """Local calendar days -> (first day, last day, UTC start, UTC end exclusive)."""
    tz = ZoneInfo(tz_name or "UTC")
    first = date_from or datetime.now(tz).date()
    last = max(date_to or first, first)
    start = datetime.combine(first, time.min, tz).astimezone(timezone.utc)
    end = datetime.combine(last + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    return first, last, start, end


def net_sales_expr():
    # Receipts issued before the tax module have no net_sales
    return func.coalesce(Invoice.net_sales, Invoice.subtotal - Invoice.discount)


async def tenant_figures(
    db: AsyncSession, tenant_ids: list[int], first: date, last: date, start: datetime, end: datetime,
) -> dict[int, dict]:
    if not tenant_ids:
        return {}
    in_period = (Invoice.tenant_id.in_(tenant_ids), Invoice.created_at >= start, Invoice.created_at < end)

    out = {tid: {k: ZERO for k in (
        "subtotal", "discount", "service", "vat", "total", "net_sales", "cost", "consumption", "purchases",
        "expenses", "voided_value", "costed_sales", "item_sales")} | {
        k: 0 for k in ("invoices", "guests", "visits_without_guest_count", "voided_items")} | {"last_receipt_at": None}
        for tid in tenant_ids}

    rows = await db.execute(
        select(
            Invoice.tenant_id, func.count(), func.sum(Invoice.subtotal), func.sum(Invoice.discount),
            func.sum(Invoice.service), func.sum(Invoice.vat), func.sum(Invoice.total), func.sum(net_sales_expr()),
            func.sum(Invoice.cost), func.sum(func.coalesce(Invoice.guests, 0)),
            func.sum(case((Invoice.guests.is_(None), 1), else_=0)), func.max(Invoice.created_at),
        ).where(*in_period).group_by(Invoice.tenant_id))
    for tid, n, sub, disc, serv, vat, total, net, cost, guests, uncounted, last_at in rows:
        out[tid] |= {"invoices": n, "subtotal": dec(sub), "discount": dec(disc), "service": dec(serv),
                     "vat": dec(vat), "total": dec(total), "net_sales": dec(net), "cost": dec(cost),
                     "guests": int(guests or 0), "visits_without_guest_count": int(uncounted or 0),
                     "last_receipt_at": last_at}

    # How much of the sales has a known ingredient cost (dishes without a recipe cost 0)
    value = OrderItem.unit_price * OrderItem.qty
    rows = await db.execute(
        select(OrderItem.tenant_id, func.sum(value), func.sum(case((OrderItem.unit_cost > 0, value), else_=0)))
        .join(Order, Order.id == OrderItem.order_id).join(Invoice, Invoice.session_id == Order.session_id)
        .where(*in_period, OrderItem.status != ItemStatus.CANCELLED).group_by(OrderItem.tenant_id))
    for tid, all_sales, costed in rows:
        out[tid] |= {"item_sales": dec(all_sales), "costed_sales": dec(costed)}

    rows = await db.execute(
        select(OrderItem.tenant_id, func.count(), func.sum(value))
        .where(OrderItem.tenant_id.in_(tenant_ids), OrderItem.status == ItemStatus.CANCELLED,
               OrderItem.updated_at >= start, OrderItem.updated_at < end).group_by(OrderItem.tenant_id))
    for tid, n, voided in rows:
        out[tid] |= {"voided_items": n, "voided_value": dec(voided)}

    moved = StockMovement.change * func.coalesce(StockMovement.unit_cost, Ingredient.cost_per_unit)
    rows = await db.execute(
        select(StockMovement.tenant_id,
               func.sum(case((StockMovement.reason.in_(("order", "cancel")), -moved), else_=0)),
               func.sum(case((StockMovement.reason == "restock", moved), else_=0)))
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
        .where(StockMovement.tenant_id.in_(tenant_ids), StockMovement.created_at >= start, StockMovement.created_at < end)
        .group_by(StockMovement.tenant_id))
    for tid, consumed, bought in rows:
        out[tid] |= {"consumption": dec(consumed), "purchases": dec(bought)}

    rows = await db.execute(
        select(Expense.tenant_id, func.sum(Expense.amount))
        .where(Expense.tenant_id.in_(tenant_ids), Expense.spent_on >= first, Expense.spent_on <= last)
        .group_by(Expense.tenant_id))
    for tid, spent in rows:
        out[tid]["expenses"] = dec(spent)

    for f in out.values():
        # Revenue = everything collected except VAT, which belongs to the state
        f["revenue"] = f["total"] - f["vat"]
        f["net_service"] = f["revenue"] - f["net_sales"]
        f["gross_profit"] = f["net_sales"] - f["cost"]
        f["net_profit"] = f["revenue"] - f["cost"] - f["expenses"]
        f["avg_ticket"] = (f["total"] / f["invoices"]).quantize(CENT) if f["invoices"] else ZERO
        counted = f["invoices"] - f["visits_without_guest_count"]
        f["avg_per_guest"] = (f["total"] / f["guests"]).quantize(CENT) if f["guests"] and counted == f["invoices"] else None
        # 100 = every sold dish has a recipe with costs, so profit is reliable
        f["cost_coverage"] = round(float(f["costed_sales"] / f["item_sales"] * 100)) if f["item_sales"] else None
    return out


def add_up(figures: list[dict]) -> dict:
    keys = ("invoices", "guests", "total", "net_sales", "net_service", "service", "vat", "discount", "revenue", "cost",
            "consumption", "purchases", "expenses", "gross_profit", "net_profit", "voided_items", "voided_value",
            "visits_without_guest_count")
    return {k: sum((f[k] for f in figures), 0 if k in ("invoices", "guests", "voided_items", "visits_without_guest_count") else ZERO)
            for k in keys}


async def breakdowns(db: AsyncSession, tenant_id: int, tz_name: str | None, start: datetime, end: datetime) -> dict:
    """Series and tables for one restaurant."""
    tz = ZoneInfo(tz_name or "UTC")
    invoices = (await db.execute(
        select(Invoice.created_at, Invoice.total, Invoice.vat, Invoice.guests, Invoice.payment_method, Invoice.cashier_id)
        .where(Invoice.tenant_id == tenant_id, Invoice.created_at >= start, Invoice.created_at < end)
    )).all()

    def bucket():
        return {"count": 0, "total": ZERO, "vat": ZERO, "guests": 0}

    by_payment, by_day, by_cashier, by_hour = {}, {}, {}, {}
    for inv in invoices:
        local = inv.created_at.replace(tzinfo=inv.created_at.tzinfo or timezone.utc).astimezone(tz)
        for target, key in ((by_payment, inv.payment_method), (by_day, local.date().isoformat()),
                            (by_cashier, inv.cashier_id), (by_hour, local.hour)):
            b = target.setdefault(key, bucket())
            b["count"] += 1
            b["total"] += inv.total
            b["vat"] += inv.vat
            b["guests"] += inv.guests or 0

    value = OrderItem.qty * OrderItem.unit_price
    rows = await db.execute(
        select(OrderItem.name, func.sum(OrderItem.qty), func.sum(value), func.sum(OrderItem.qty * OrderItem.unit_cost))
        .join(Order, Order.id == OrderItem.order_id).join(Invoice, Invoice.session_id == Order.session_id)
        .where(Invoice.tenant_id == tenant_id, Invoice.created_at >= start, Invoice.created_at < end,
               OrderItem.status != ItemStatus.CANCELLED)
        .group_by(OrderItem.name).order_by(func.sum(value).desc()).limit(20))
    top_items = [{"name": n, "qty": int(q), "revenue": dec(r), "cost": dec(c)} for n, q, r, c in rows]

    used = -StockMovement.change
    cost = func.coalesce(StockMovement.unit_cost, Ingredient.cost_per_unit)
    rows = await db.execute(
        select(Ingredient.name, Ingredient.unit, func.sum(used), func.sum(used * cost))
        .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
        .where(StockMovement.tenant_id == tenant_id, StockMovement.reason.in_(("order", "cancel")),
               StockMovement.created_at >= start, StockMovement.created_at < end)
        .group_by(Ingredient.name, Ingredient.unit).order_by(func.sum(used * cost).desc()).limit(30))
    consumed = [{"name": n, "unit": u, "qty": Decimal(str(q or 0)).quantize(Decimal("0.001")), "value": dec(v)}
                for n, u, q, v in rows]
    return {
        "by_payment": by_payment, "by_day": dict(sorted(by_day.items())),
        "by_hour": dict(sorted(by_hour.items())), "by_cashier_id": by_cashier,
        "top_items": top_items, "consumed": consumed,
    }
