"""Menu (categories, items, recipes) and dining tables."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..config import settings
from ..db import get_db
from ..models import (
    Category, DiningTable, Ingredient, MenuItem, RecipeLine, Station, TableSession, User, new_token, utcnow,
)
from ..realtime import hub
from ..security import MANAGERS, tenant_staff
from ..services import ser_menu_item

router = APIRouter(prefix="/api", tags=["menu"])


async def get_owned(db: AsyncSession, model, obj_id: int, tenant_id: int):
    obj = await db.get(model, obj_id)
    if not obj or obj.tenant_id != tenant_id:
        raise HTTPException(404, "Not found")
    return obj


# ----------------------------------------------------------------- categories
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    name_ar: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=255)
    note_ar: str | None = Field(default=None, max_length=255)
    image_url: str | None = Field(default=None, max_length=500)
    station: str = Station.KITCHEN
    sort_order: int = 0
    is_active: bool = True


def ser_category(c: Category) -> dict:
    return {"id": c.id, "name": c.name, "name_ar": c.name_ar, "note": c.note, "note_ar": c.note_ar, "image_url": c.image_url, "station": c.station,
            "sort_order": c.sort_order, "is_active": c.is_active}


def check_station(station: str) -> None:
    if station not in Station.ALL:
        raise HTTPException(422, f"Station must be one of {Station.ALL}")


@router.get("/categories")
async def list_categories(user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(Category).where(Category.tenant_id == user.tenant_id, Category.archived_at.is_(None))
        .order_by(Category.sort_order, Category.id)
    )).scalars()
    return [ser_category(c) for c in rows]


@router.post("/categories", status_code=201)
async def create_category(body: CategoryIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    check_station(body.station)
    c = Category(tenant_id=user.tenant_id, **body.model_dump())
    db.add(c)
    await db.commit()
    return ser_category(c)


@router.put("/categories/{cat_id}")
async def update_category(cat_id: int, body: CategoryIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    check_station(body.station)
    c = await get_owned(db, Category, cat_id, user.tenant_id)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    await db.commit()
    return ser_category(c)


@router.delete("/categories/{cat_id}", status_code=204)
async def delete_category(cat_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    """Removes the category and its dishes from the menu; past bills keep them."""
    c = await get_owned(db, Category, cat_id, user.tenant_id)
    c.archived_at, c.is_active = utcnow(), False
    await db.execute(update(MenuItem).where(MenuItem.category_id == c.id, MenuItem.archived_at.is_(None))
                     .values(archived_at=utcnow(), is_available=False))
    await db.commit()


class OrderIn(BaseModel):
    ids: list[int] = Field(max_length=500)


@router.put("/categories-order")
async def order_categories(body: OrderIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Category).where(Category.id.in_(body.ids), Category.tenant_id == user.tenant_id))).scalars()
    for c in rows:
        c.sort_order = body.ids.index(c.id)
    await db.commit()
    return {"ok": True}


# ----------------------------------------------------------------- menu items
class ChoiceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    name_ar: str | None = Field(default=None, max_length=60)
    price: Decimal = Decimal("0")  # added to the base price (can be negative)


class OptionGroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    name_ar: str | None = Field(default=None, max_length=40)
    required: bool = False
    multi: bool = False
    min: int | None = Field(default=None, ge=0, le=30)
    max: int | None = Field(default=None, ge=1, le=30)
    choices: list[ChoiceIn] = Field(min_length=1, max_length=30)


def item_fields(body: "ItemIn") -> dict:
    data = body.model_dump(exclude={"options"})
    data["options"] = [g.model_dump(mode="json", exclude_none=True) for g in body.options] if body.options else None
    if data["options"]:
        for g in data["options"]:
            for c in g["choices"]:
                c["price"] = float(c["price"])
    return data


class ItemIn(BaseModel):
    category_id: int
    name: str = Field(min_length=1, max_length=120)
    name_ar: str | None = Field(default=None, max_length=120)
    description: str | None = None
    description_ar: str | None = None
    price: Decimal = Field(ge=0)
    options: list[OptionGroupIn] | None = None
    image_url: str | None = None
    is_available: bool = True
    sort_order: int = 0
    tax_code: str | None = Field(default=None, max_length=100)


class RecipeLineIn(BaseModel):
    ingredient_id: int
    qty: Decimal = Field(gt=0)


class AvailabilityIn(BaseModel):
    is_available: bool


async def load_item(db: AsyncSession, item_id: int, tenant_id: int) -> MenuItem:
    item = (await db.execute(
        select(MenuItem).where(MenuItem.id == item_id).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if not item or item.tenant_id != tenant_id or item.archived_at:
        raise HTTPException(404, "Not found")
    return item


@router.get("/items")
async def list_items(user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(MenuItem).where(MenuItem.tenant_id == user.tenant_id, MenuItem.archived_at.is_(None))
        .order_by(MenuItem.sort_order, MenuItem.id)
    )).scalars()
    return [ser_menu_item(m, with_recipe=True) for m in rows]


@router.post("/items", status_code=201)
async def create_item(body: ItemIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    await get_owned(db, Category, body.category_id, user.tenant_id)
    item = MenuItem(tenant_id=user.tenant_id, **item_fields(body))
    db.add(item)
    await db.commit()
    return ser_menu_item(await load_item(db, item.id, user.tenant_id), with_recipe=True)


@router.put("/items/{item_id}")
async def update_item(item_id: int, body: ItemIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    item = await load_item(db, item_id, user.tenant_id)
    await get_owned(db, Category, body.category_id, user.tenant_id)
    if item.price != body.price:
        audit.log(db, user.tenant_id, user.id, "price_changed", item=item.name, old=item.price, new=body.price)
    for k, v in item_fields(body).items():
        setattr(item, k, v)
    await db.commit()
    return ser_menu_item(await load_item(db, item_id, user.tenant_id), with_recipe=True)


@router.delete("/items/{item_id}", status_code=204)
async def delete_item(item_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    item = await load_item(db, item_id, user.tenant_id)
    item.archived_at, item.is_available = utcnow(), False
    await db.commit()


@router.patch("/items/{item_id}/availability")
async def set_availability(
    item_id: int, body: AvailabilityIn,
    user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db),
):
    """Kitchen/bar can mark an item sold out quickly."""
    item = await load_item(db, item_id, user.tenant_id)
    item.is_available = body.is_available
    await db.commit()
    await hub.broadcast(user.tenant_id, "menu.updated", {"item_id": item.id, "is_available": item.is_available})
    return {"id": item.id, "is_available": item.is_available}


@router.put("/items/{item_id}/recipe")
async def set_recipe(
    item_id: int, lines: list[RecipeLineIn],
    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db),
):
    item = await load_item(db, item_id, user.tenant_id)
    ing_ids = {line.ingredient_id for line in lines}
    if len(ing_ids) != len(lines):
        raise HTTPException(422, "Duplicate ingredient in recipe")
    if ing_ids:
        owned = (await db.execute(
            select(Ingredient.id).where(Ingredient.id.in_(ing_ids), Ingredient.tenant_id == user.tenant_id)
        )).scalars().all()
        if set(owned) != ing_ids:
            raise HTTPException(404, "Ingredient not found")
    item.recipe.clear()
    await db.flush()
    for line in lines:
        item.recipe.append(RecipeLine(ingredient_id=line.ingredient_id, qty=line.qty))
    await db.commit()
    return ser_menu_item(await load_item(db, item_id, user.tenant_id), with_recipe=True)


# --------------------------------------------------------------------- tables
class TableIn(BaseModel):
    number: str = Field(min_length=1, max_length=20)
    seats: int = Field(default=4, ge=1, le=50)
    is_active: bool = True


def ser_table(t: DiningTable) -> dict:
    base = settings.public_base_url.rstrip("/")
    return {
        "id": t.id, "number": t.number, "seats": t.seats, "is_active": t.is_active,
        "token": t.token, "menu_url": f"{base}/m/{t.token}", "qr_url": f"/api/public/qr/{t.token}.png",
    }


@router.get("/tables")
async def list_tables(user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(DiningTable).where(DiningTable.tenant_id == user.tenant_id).order_by(DiningTable.id)
    )).scalars()
    return [ser_table(t) for t in rows]


@router.post("/tables", status_code=201)
async def create_table(body: TableIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    exists = (await db.execute(select(DiningTable.id).where(
        DiningTable.tenant_id == user.tenant_id, DiningTable.number == body.number))).first()
    if exists:
        raise HTTPException(409, "Table number already exists")
    t = DiningTable(tenant_id=user.tenant_id, **body.model_dump())
    db.add(t)
    await db.commit()
    return ser_table(t)


class TablesIn(BaseModel):
    count: int = Field(ge=1, le=100)


@router.post("/tables/bulk", status_code=201)
async def create_tables(body: TablesIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    """Add several tables at once, continuing the numbering."""
    numbers = set((await db.execute(select(DiningTable.number).where(DiningTable.tenant_id == user.tenant_id))).scalars())
    n, added = max((int(x) for x in numbers if x.isdigit()), default=0), []
    for _ in range(body.count):
        n += 1
        t = DiningTable(tenant_id=user.tenant_id, number=str(n))
        db.add(t)
        added.append(t)
    await db.commit()
    return [ser_table(t) for t in added]


@router.put("/tables/{table_id}")
async def update_table(table_id: int, body: TableIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    t = await get_owned(db, DiningTable, table_id, user.tenant_id)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    await db.commit()
    return ser_table(t)


@router.post("/tables/{table_id}/rotate-token")
async def rotate_token(table_id: int, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    """Invalidate the old QR (e.g. someone photographed it and orders from home)."""
    t = await get_owned(db, DiningTable, table_id, user.tenant_id)
    open_s = (await db.execute(select(TableSession.id).where(
        TableSession.table_id == t.id, TableSession.status == "open"))).first()
    if open_s:
        raise HTTPException(409, "Close the open bill on this table first")
    t.token = new_token()
    await db.commit()
    return ser_table(t)
