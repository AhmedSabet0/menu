"""Create the platform superadmin and (optionally) a demo restaurant."""
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .models import Category, DiningTable, Ingredient, MenuItem, RecipeLine, Role, Station, Tenant, User, utcnow
from .security import hash_password


async def seed(db: AsyncSession) -> None:
    if not (await db.execute(select(User.id).where(User.role == Role.SUPERADMIN))).first():
        db.add(User(email=settings.superadmin_email.lower(), full_name="Platform Admin",
                    password_hash=hash_password(settings.superadmin_password), role=Role.SUPERADMIN))
        await db.commit()

    if not settings.create_demo_tenant or (await db.execute(select(Tenant.id).where(Tenant.slug == "demo"))).first():
        return

    t = Tenant(name="Demo Cafe", slug="demo", address="Cairo, Egypt", phone="0100000000", tax_consent_at=utcnow())
    db.add(t)
    await db.flush()
    for email, name, role, pw in [
        ("owner@demo.local", "Demo Owner", Role.OWNER, "owner123"),
        ("cashier@demo.local", "Demo Cashier", Role.CASHIER, "cashier123"),
        ("waiter@demo.local", "Demo Waiter", Role.WAITER, "waiter123"),
        ("kitchen@demo.local", "Demo Chef", Role.KITCHEN, "kitchen123"),
        ("bar@demo.local", "Demo Barista", Role.BAR, "barista123"),
    ]:
        db.add(User(tenant_id=t.id, email=email, full_name=name, role=role, password_hash=hash_password(pw)))

    for n in range(1, 11):
        db.add(DiningTable(tenant_id=t.id, number=str(n)))

    ing = {}
    for name, unit, stock, low, cost in [
        ("Coffee beans", "g", 3000, 500, "0.80"),
        ("Milk", "ml", 10000, 2000, "0.04"),
        ("Sugar", "g", 5000, 500, "0.03"),
        ("Tea bags", "pcs", 300, 50, "1.50"),
        ("Burger bun", "pcs", 60, 10, "5"),
        ("Beef patty", "pcs", 60, 10, "45"),
        ("Cheese slice", "pcs", 100, 20, "6"),
        ("Chocolate cake slice", "pcs", 20, 4, "35"),
    ]:
        ing[name] = Ingredient(tenant_id=t.id, name=name, unit=unit, stock_qty=D(stock),
                               low_stock_threshold=D(low), cost_per_unit=D(cost))
        db.add(ing[name])

    cats = {}
    for i, (name, station) in enumerate([
        ("Hot Drinks", Station.BAR), ("Cold Drinks", Station.BAR),
        ("Food", Station.KITCHEN), ("Desserts", Station.KITCHEN),
    ]):
        cats[name] = Category(tenant_id=t.id, name=name, station=station, sort_order=i)
        db.add(cats[name])
    await db.flush()

    menu = [
        ("Hot Drinks", "Espresso", "Double shot", "45", [("Coffee beans", 18)]),
        ("Hot Drinks", "Cappuccino", "Espresso with steamed milk foam", "70", [("Coffee beans", 18), ("Milk", 150)]),
        ("Hot Drinks", "Latte", "Espresso with lots of milk", "75", [("Coffee beans", 18), ("Milk", 220)]),
        ("Hot Drinks", "Tea", "Black tea", "30", [("Tea bags", 1), ("Sugar", 10)]),
        ("Cold Drinks", "Iced Latte", "Over ice", "85", [("Coffee beans", 18), ("Milk", 200)]),
        ("Cold Drinks", "Lemon Mint", "Fresh lemon with mint", "60", []),
        ("Food", "Classic Burger", "Beef patty, cheese, house sauce", "180",
         [("Burger bun", 1), ("Beef patty", 1), ("Cheese slice", 1)]),
        ("Food", "Double Burger", "Two patties, double cheese", "260",
         [("Burger bun", 1), ("Beef patty", 2), ("Cheese slice", 2)]),
        ("Desserts", "Chocolate Cake", "Rich chocolate slice", "95", [("Chocolate cake slice", 1)]),
    ]
    for i, (cat, name, desc, price, recipe) in enumerate(menu):
        item = MenuItem(tenant_id=t.id, category_id=cats[cat].id, name=name, description=desc,
                        price=D(price), sort_order=i)
        item.recipe = [RecipeLine(ingredient_id=ing[n].id, qty=D(q)) for n, q in recipe]
        db.add(item)
    await db.commit()
