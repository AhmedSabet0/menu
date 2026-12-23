"""Business logic: pricing, inventory, serialization."""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    Ingredient, ItemStatus, MenuItem, Order, OrderItem, StockMovement, TableSession, Tenant,
)

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- pricing
def compute_totals(subtotal: Decimal, tenant: Tenant, discount: Decimal = Decimal("0")) -> dict:
    """subtotal -> discount -> service charge -> VAT.

    Two pricing modes:
    - prices exclude VAT: VAT is added on top of the bill.
    - prices include VAT: the total does not grow; the VAT part is extracted
      from it (gross * rate / (100 + rate)).
    vat_on_service decides whether the service charge is subject to VAT.
    net_sales is what the restaurant sold, without VAT and without service.
    """
    subtotal = money(subtotal)
    discount = min(money(discount), subtotal)
    base = subtotal - discount
    vat_rate = Decimal(tenant.vat_rate)
    service = money(base * Decimal(tenant.service_rate) / 100)
    taxed = base + service if tenant.vat_on_service else base
    if tenant.prices_include_vat:
        vat = money(taxed * vat_rate / (100 + vat_rate))
        net_sales = money(base * 100 / (100 + vat_rate))
        total = money(base + service)
    else:
        vat = money(taxed * vat_rate / 100)
        net_sales = base
        total = money(base + service + vat)
    return {
        "subtotal": subtotal,
        "discount": discount,
        "service": service,
        "vat": vat,
        "total": total,
        "net_sales": net_sales,
        "service_rate": Decimal(tenant.service_rate),
        "vat_rate": vat_rate,
        "prices_include_vat": bool(tenant.prices_include_vat),
        "vat_on_service": bool(tenant.vat_on_service),
    }


def billable_items(session: TableSession) -> list[OrderItem]:
    return [i for o in session.orders for i in o.items if i.status != ItemStatus.CANCELLED]


def session_subtotal(session: TableSession) -> Decimal:
    return sum((i.unit_price * i.qty for i in billable_items(session)), Decimal("0"))


def session_cost(session: TableSession) -> Decimal:
    return sum((i.unit_cost * i.qty for i in billable_items(session)), Decimal("0"))


# ---------------------------------------------------------------- options
def resolve_options(item: MenuItem, selected: dict | None) -> tuple[Decimal, list[str]]:
    """Validate the customer's choices against the item's option groups.

    selected = {"Size": ["L"], "Extras": ["Extra Espresso Shot"]}
    Returns (extra price per unit, labels to print for the kitchen).
    """
    groups = item.options or []
    selected = selected or {}
    by_name = {g["name"]: g for g in groups}
    unknown = set(selected) - set(by_name)
    if unknown:
        raise HTTPException(409, f"{item.name}: unknown option {', '.join(sorted(unknown))}")
    extra, labels = Decimal("0"), []
    for g in groups:
        picks = selected.get(g["name"]) or []
        if isinstance(picks, str):
            picks = [picks]
        choices = {c["name"]: c for c in g.get("choices", [])}
        if len(set(picks)) != len(picks) or any(p not in choices for p in picks):
            raise HTTPException(409, f"{item.name}: invalid choice for {g['name']}")
        if not g.get("multi") and len(picks) > 1:
            raise HTTPException(409, f"{item.name}: pick one {g['name']}")
        if g.get("required") and not picks:
            raise HTTPException(409, f"{item.name}: please choose {g['name']}")
        if g.get("min") and len(picks) < int(g["min"]):
            raise HTTPException(409, f"{item.name}: choose {g['min']} for {g['name']}")
        if g.get("max") and len(picks) > int(g["max"]):
            raise HTTPException(409, f"{item.name}: choose at most {g['max']} for {g['name']}")
        for p in picks:
            extra += Decimal(str(choices[p].get("price", 0)))
            labels.append(p)
    return extra, labels


# -------------------------------------------------------------- inventory
def item_unit_cost(item: MenuItem) -> Decimal:
    return money(sum((line.qty * line.ingredient.cost_per_unit for line in item.recipe), Decimal("0")))


def item_in_stock(item: MenuItem) -> bool:
    return all(line.ingredient.stock_qty >= line.qty for line in item.recipe)


async def consume_stock(
    db: AsyncSession, tenant_id: int, lines: list[tuple[MenuItem, int]], ref: str
) -> None:
    """Check and deduct ingredients for a whole order atomically."""
    needed: dict[int, Decimal] = defaultdict(Decimal)
    for item, qty in lines:
        for r in item.recipe:
            needed[r.ingredient_id] += r.qty * qty
    if not needed:
        return
    rows = (
        await db.execute(
            select(Ingredient)
            .where(Ingredient.id.in_(needed), Ingredient.tenant_id == tenant_id)
            .with_for_update()
        )
    ).scalars().all()
    by_id = {i.id: i for i in rows}
    short = [by_id[i].name for i, q in needed.items() if by_id[i].stock_qty < q]
    if short:
        raise HTTPException(409, f"Sorry, out of stock: {', '.join(short)}")
    for ing_id, q in needed.items():
        by_id[ing_id].stock_qty -= q
        db.add(StockMovement(tenant_id=tenant_id, ingredient_id=ing_id, change=-q, reason="order", ref=ref,
                             unit_cost=by_id[ing_id].cost_per_unit))


async def restore_stock(db: AsyncSession, order_item: OrderItem, user_id: int | None) -> None:
    item = await db.get(MenuItem, order_item.menu_item_id)
    if not item:
        return
    for r in item.recipe:
        ing = await db.get(Ingredient, r.ingredient_id)
        q = r.qty * order_item.qty
        ing.stock_qty += q
        db.add(StockMovement(
            tenant_id=order_item.tenant_id, ingredient_id=ing.id, change=q,
            reason="cancel", ref=f"order-item:{order_item.id}", user_id=user_id, unit_cost=ing.cost_per_unit,
        ))


# ---------------------------------------------------------- serialization
def arabic_labels(item: MenuItem, labels: list[str]) -> list[str] | None:
    """The same choices in Arabic, for staff who read Arabic screens and receipts."""
    names = {c["name"]: c.get("name_ar") or c["name"] for g in item.options or [] for c in g.get("choices", [])}
    return [names.get(x, x) for x in labels] or None


def ser_order_item(i: OrderItem) -> dict:
    return {
        "id": i.id, "order_id": i.order_id, "menu_item_id": i.menu_item_id, "name": i.name,
        "name_ar": i.name_ar, "options": i.options or [], "options_ar": i.options_ar or i.options or [], "unit_price": i.unit_price, "qty": i.qty, "line_total": money(i.unit_price * i.qty),
        "notes": i.notes, "station": i.station, "status": i.status, "updated_at": i.updated_at,
    }


def ser_order(o: Order) -> dict:
    return {
        "id": o.id, "session_id": o.session_id, "table_id": o.table_id,
        "table_number": o.table.number if o.table else None,
        "notes": o.notes, "created_at": o.created_at, "placed_by": o.placed_by,
        "items": [ser_order_item(i) for i in o.items],
    }


def ser_session(s: TableSession, tenant: Tenant) -> dict:
    return {
        "id": s.id, "table_id": s.table_id, "table_number": s.table.number,
        "status": s.status, "bill_requested": s.bill_requested, "guests": s.guests,
        "opened_at": s.opened_at, "closed_at": s.closed_at,
        "orders": [ser_order(o) for o in sorted(s.orders, key=lambda o: o.id)],
        "totals": compute_totals(session_subtotal(s), tenant),
    }


def ser_menu_item(m: MenuItem, with_recipe: bool = False) -> dict:
    data = {
        "id": m.id, "category_id": m.category_id, "name": m.name, "name_ar": m.name_ar,
        "description": m.description, "description_ar": m.description_ar, "tags": m.tags or [],
        "price": m.price, "options": m.options or [], "image_url": m.image_url, "is_available": m.is_available,
        "in_stock": item_in_stock(m), "sort_order": m.sort_order, "tax_code": m.tax_code,
    }
    if with_recipe:
        data["unit_cost"] = item_unit_cost(m)
        data["recipe"] = [
            {"ingredient_id": r.ingredient_id, "ingredient": r.ingredient.name,
             "unit": r.ingredient.unit, "qty": r.qty}
            for r in m.recipe
        ]
    return data
