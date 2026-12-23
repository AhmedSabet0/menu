"""Create (or refresh) a restaurant from a JSON seed file.

Usage (inside the app container):
    python -m app.import_menu app/seeds/lecafecrochet.json
    python -m app.import_menu app/seeds/lecafecrochet.json --replace-menu

- Creates the tenant, staff users, tables and the full menu.
- Staff passwords and table tokens are secrets, so they are not in the seed file.
  They are read from seeds/private/<same file name>, which git ignores:
      {"passwords": {"owner@x.local": "..."}, "table_tokens": {"1": "..."}}
  Anything missing there gets a random value; new passwords are printed once.
- Re-running updates tenant settings/branding and adds missing users/tables.
- --replace-menu hides the current menu and imports a fresh one
  (old items are kept hidden so past bills stay intact).
"""
import argparse
import asyncio
import copy
import json
import secrets
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, update

from .db import Base, SessionLocal, engine
from .migrate import run_migrations
from .models import Category, DiningTable, MenuItem, Tenant, User, utcnow
from .security import hash_password

SANDWICH_BREADS = "bread_note"


def load_seed(path: str | Path) -> dict:
    """Read a seed file and add the secrets from private/<same name>, if that file exists."""
    path = Path(path)
    seed = json.loads(path.read_text(encoding="utf-8"))
    private = path.parent / "private" / path.name
    if private.is_file():
        extra = json.loads(private.read_text(encoding="utf-8"))
        for u in seed.get("users", []):
            u.setdefault("password", extra.get("passwords", {}).get(u["email"]))
        for t in seed.get("tables", []):
            t.setdefault("token", extra.get("table_tokens", {}).get(str(t["number"])))
    return seed


def build_groups(item: dict, seed: dict) -> list[dict]:
    groups = []
    labels = seed.get("size_labels", {})
    if "sizes" in item:
        sizes = list(item["sizes"].items())
        base = sizes[0][1]
        groups.append({
            **seed.get("size_group", {"name": "Size"}), "required": True, "multi": False,
            "choices": [
                {"name": labels.get(k, {}).get("name", k), "name_ar": labels.get(k, {}).get("name_ar"),
                 "price": float(Decimal(str(v)) - Decimal(str(base)))}
                for k, v in sizes
            ],
        })
    if "bread" in item:
        g = copy.deepcopy(seed["option_sets"][SANDWICH_BREADS])
        label = seed.get("croissant_label", {"name": "Croissant"})
        g["choices"].append({**label, "price": float(Decimal(str(item["croissant"])) - Decimal(str(item["bread"])))})
        groups.append(g)
    for set_name in item.get("sets", []):
        groups.append(copy.deepcopy(seed["option_sets"][set_name]))
    for g in item.get("groups", []):
        g = copy.deepcopy(g)
        g.setdefault("multi", False)
        g.setdefault("required", False)
        groups.append(g)
    return groups


def base_price(item: dict) -> Decimal:
    if "sizes" in item:
        return Decimal(str(next(iter(item["sizes"].values()))))
    if "bread" in item:
        return Decimal(str(item["bread"]))
    return Decimal(str(item["price"]))


async def import_seed(path: str, replace_menu: bool) -> None:
    seed = load_seed(path)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await run_migrations(engine)

    async with SessionLocal() as db:
        t_data = seed["tenant"]
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == t_data["slug"]))).scalar_one_or_none()
        created = tenant is None
        if created:
            tenant = Tenant(slug=t_data["slug"], name=t_data["name"])
            db.add(tenant)
        for k in ("name", "currency", "timezone", "vat_rate", "service_rate", "vat_on_service", "prices_include_vat",
                  "address", "phone", "tax_id", "branding"):
            if k in t_data:
                setattr(tenant, k, t_data[k])
        await db.flush()
        print(f"[tenant] {'created' if created else 'updated'}: {tenant.name} (id={tenant.id})")

        for u in seed.get("users", []):
            exists = (await db.execute(select(User).where(User.email == u["email"].lower()))).scalar_one_or_none()
            if exists:
                continue
            password = u.get("password") or secrets.token_urlsafe(9)
            db.add(User(tenant_id=tenant.id, email=u["email"].lower(), full_name=u["full_name"],
                        role=u["role"], password_hash=hash_password(password)))
            print(f"[user] {u['email']} / {password} ({u['role']})")

        for t in seed.get("tables", []):
            exists = (await db.execute(select(DiningTable).where(
                DiningTable.tenant_id == tenant.id, DiningTable.number == t["number"]))).scalar_one_or_none()
            if exists:
                continue
            row = DiningTable(tenant_id=tenant.id, number=t["number"])
            if t.get("token"):
                row.token = t["token"]
            db.add(row)
            print(f"[table] {t['number']}")

        has_menu = (await db.execute(select(Category.id).where(Category.tenant_id == tenant.id, Category.archived_at.is_(None)))).first()
        if has_menu and not replace_menu:
            print("[menu] already exists - skipped (use --replace-menu to re-import)")
        else:
            if has_menu:
                await db.execute(update(Category).where(Category.tenant_id == tenant.id, Category.archived_at.is_(None))
                                 .values(is_active=False, archived_at=utcnow()))
                await db.execute(update(MenuItem).where(MenuItem.tenant_id == tenant.id, MenuItem.archived_at.is_(None))
                                 .values(is_available=False, archived_at=utcnow()))
            n_items = 0
            for ci, c in enumerate(seed["categories"]):
                cat = Category(tenant_id=tenant.id, name=c["name"], name_ar=c.get("name_ar"),
                               note=c.get("note"), note_ar=c.get("note_ar"), image_url=c.get("image_url"), station=c.get("station", "kitchen"), sort_order=ci)
                db.add(cat)
                await db.flush()
                for ii, it in enumerate(c["items"]):
                    groups = build_groups(it, seed)
                    desc, desc_ar = it.get("description"), it.get("description_ar")
                    if it.get("no"):  # menu number (+ original-language name) shown under the item
                        extra = " · " + it["zh"] if it.get("zh") else ""
                        desc = desc or f"{seed.get('number_label', 'No.')} {it['no']}{extra}"
                        desc_ar = desc_ar or f"{seed.get('number_label_ar', 'No.')} {it['no']}{extra}"
                    image = it.get("image_url") or (seed.get("image_base", "") + it["image"] if it.get("image") else None)
                    db.add(MenuItem(
                        tenant_id=tenant.id, category_id=cat.id, name=it["name"], name_ar=it.get("name_ar"),
                        description=desc, description_ar=desc_ar,
                        tags=it.get("tags") or None, price=base_price(it), options=groups or None,
                        image_url=image, sort_order=ii,
                    ))
                    n_items += 1
            print(f"[menu] imported {len(seed['categories'])} categories, {n_items} items")
        await db.commit()
    await engine.dispose()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed")
    ap.add_argument("--replace-menu", action="store_true")
    args = ap.parse_args()
    asyncio.run(import_seed(args.seed, args.replace_menu))


if __name__ == "__main__":
    main()
