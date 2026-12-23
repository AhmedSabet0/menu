"""Owner reports and running expenses."""
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..figures import breakdowns, dec, period, tenant_figures
from ..models import Expense, Tenant, User
from ..security import MANAGERS, tenant_staff

router = APIRouter(prefix="/api", tags=["reports"])


@router.get("/reports/summary")
async def summary(
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db),
):
    tenant = await db.get(Tenant, user.tenant_id)
    first, last, start, end = period(tenant.timezone, date_from, date_to)
    figures = (await tenant_figures(db, [tenant.id], first, last, start, end))[tenant.id]
    details = await breakdowns(db, tenant.id, tenant.timezone, start, end)

    by_cashier = details.pop("by_cashier_id")
    ids = [i for i in by_cashier if i]
    names = dict((await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()) if ids else {}
    return {
        "from": first.isoformat(), "to": last.isoformat(), "currency": tenant.currency,
        **figures, **details,
        "by_cashier": [{"cashier": names.get(k, "-"), **v} for k, v in by_cashier.items()],
    }


# ------------------------------------------------------------------ expenses
class ExpenseIn(BaseModel):
    spent_on: date
    category: str
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    note: str | None = Field(default=None, max_length=255)


def ser_expense(e: Expense) -> dict:
    return {"id": e.id, "spent_on": e.spent_on, "category": e.category, "amount": e.amount, "note": e.note}


@router.get("/expenses")
async def list_expenses(
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db),
):
    tenant = await db.get(Tenant, user.tenant_id)
    first, last, _, _ = period(tenant.timezone, date_from, date_to)
    where = (Expense.tenant_id == tenant.id, Expense.spent_on >= first, Expense.spent_on <= last)
    rows = (await db.execute(select(Expense).where(*where).order_by(Expense.spent_on.desc(), Expense.id.desc()))).scalars()
    totals = await db.execute(select(Expense.category, func.sum(Expense.amount)).where(*where).group_by(Expense.category))
    by_category = {c: dec(v) for c, v in totals}
    return {"items": [ser_expense(e) for e in rows], "by_category": by_category,
            "total": sum(by_category.values(), Decimal("0")), "categories": Expense.CATEGORIES}


@router.post("/expenses", status_code=201)
async def add_expense(body: ExpenseIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    if body.category not in Expense.CATEGORIES:
        raise HTTPException(422, "Unknown expense category")
    e = Expense(tenant_id=user.tenant_id, user_id=user.id, **body.model_dump())
    db.add(e)
    await db.commit()
    return ser_expense(e)


@router.delete("/expenses/{expense_id}", status_code=204)
async def delete_expense(expense_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    e = await db.get(Expense, expense_id)
    if not e or e.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    await db.delete(e)
    await db.commit()
