"""Ingredients, stock movements, restocking."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Ingredient, StockMovement, User
from ..security import MANAGERS, tenant_staff

router = APIRouter(prefix="/api", tags=["inventory"])


class IngredientIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(default="g", max_length=20)
    low_stock_threshold: Decimal = Field(default=Decimal("0"), ge=0)
    cost_per_unit: Decimal = Field(default=Decimal("0"), ge=0)


class RestockIn(BaseModel):
    qty: Decimal = Field(gt=0)
    unit_cost: Decimal | None = Field(default=None, ge=0)  # price per unit of this purchase
    note: str | None = None


class AdjustIn(BaseModel):
    counted_qty: Decimal = Field(ge=0)  # result of a physical count
    note: str | None = None


def ser_ing(i: Ingredient) -> dict:
    return {
        "id": i.id, "name": i.name, "unit": i.unit, "stock_qty": i.stock_qty,
        "low_stock_threshold": i.low_stock_threshold, "cost_per_unit": i.cost_per_unit,
        "is_low": i.stock_qty <= i.low_stock_threshold,
        "stock_value": (i.stock_qty * i.cost_per_unit).quantize(Decimal("0.01")),
    }


async def owned_ing(db: AsyncSession, ing_id: int, tenant_id: int) -> Ingredient:
    ing = await db.get(Ingredient, ing_id, with_for_update=True)
    if not ing or ing.tenant_id != tenant_id:
        raise HTTPException(404, "Not found")
    return ing


@router.get("/ingredients")
async def list_ingredients(low_only: bool = False, user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db)):
    q = select(Ingredient).where(Ingredient.tenant_id == user.tenant_id).order_by(Ingredient.name)
    if low_only:
        q = q.where(Ingredient.stock_qty <= Ingredient.low_stock_threshold)
    return [ser_ing(i) for i in (await db.execute(q.execution_options(populate_existing=True))).scalars()]


@router.post("/ingredients", status_code=201)
async def create_ingredient(body: IngredientIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    ing = Ingredient(tenant_id=user.tenant_id, **body.model_dump())
    db.add(ing)
    await db.commit()
    return ser_ing(ing)


@router.put("/ingredients/{ing_id}")
async def update_ingredient(ing_id: int, body: IngredientIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    ing = await owned_ing(db, ing_id, user.tenant_id)
    for k, v in body.model_dump().items():
        setattr(ing, k, v)
    await db.commit()
    return ser_ing(ing)


@router.post("/ingredients/{ing_id}/restock")
async def restock(ing_id: int, body: RestockIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    ing = await owned_ing(db, ing_id, user.tenant_id)
    if body.unit_cost is not None:
        # Weighted average cost
        old_qty = max(ing.stock_qty, Decimal("0"))
        total_qty = old_qty + body.qty
        ing.cost_per_unit = ((old_qty * ing.cost_per_unit + body.qty * body.unit_cost) / total_qty).quantize(Decimal("0.0001"))
    ing.stock_qty += body.qty
    db.add(StockMovement(tenant_id=user.tenant_id, ingredient_id=ing.id, change=body.qty,
                         reason="restock", ref=(body.note or "")[:60] or None, user_id=user.id,
                         unit_cost=body.unit_cost if body.unit_cost is not None else ing.cost_per_unit))
    await db.commit()
    return ser_ing(ing)


@router.post("/ingredients/{ing_id}/adjust")
async def adjust(ing_id: int, body: AdjustIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    ing = await owned_ing(db, ing_id, user.tenant_id)
    diff = body.counted_qty - ing.stock_qty
    if diff != 0:
        ing.stock_qty = body.counted_qty
        db.add(StockMovement(tenant_id=user.tenant_id, ingredient_id=ing.id, change=diff,
                             reason="adjust", ref=(body.note or "")[:60] or None, user_id=user.id,
                             unit_cost=ing.cost_per_unit))
    await db.commit()
    return ser_ing(ing)


@router.get("/stock-movements")
async def movements(ingredient_id: int | None = None, limit: int = 200,
                    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    q = (select(StockMovement, Ingredient.name, Ingredient.unit)
         .join(Ingredient, Ingredient.id == StockMovement.ingredient_id)
         .where(StockMovement.tenant_id == user.tenant_id)
         .order_by(StockMovement.id.desc()).limit(min(limit, 1000)))
    if ingredient_id:
        q = q.where(StockMovement.ingredient_id == ingredient_id)
    return [
        {"id": m.id, "ingredient": name, "unit": unit, "change": m.change, "reason": m.reason,
         "ref": m.ref, "created_at": m.created_at}
        for m, name, unit in (await db.execute(q)).all()
    ]
