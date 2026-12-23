"""Two cashiers closing different tables at the same moment must get consecutive serials.

Needs real row locks, so it only runs on PostgreSQL.
"""
import asyncio

import httpx
import pytest

from app.config import settings
from app.db import engine
from app.main import app


@pytest.mark.skipif("postgresql" not in settings.database_url, reason="needs PostgreSQL")
def test_parallel_closing_has_no_gaps():
    async def go():
        await engine.dispose(close=False)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                r = await c.post("/api/auth/signup", json={
                    "restaurant_name": "Busy", "owner_name": "Busy", "email": "busy@example.com",
                    "password": "long-enough", "tables": 12, "share_with_tax": True})
                h = {"Authorization": f"Bearer {r.json()['access_token']}"}
                cat = (await c.post("/api/categories", headers=h, json={"name": "A"})).json()["id"]
                item = (await c.post("/api/items", headers=h, json={"category_id": cat, "name": "B", "price": 10})).json()["id"]
                tables = (await c.get("/api/tables", headers=h)).json()
                orders = await asyncio.gather(*(c.post(f"/api/public/t/{t['token']}/orders", json={
                    "items": [{"menu_item_id": item, "qty": 1}]}) for t in tables))
                ids = [o.json()["order"]["session_id"] for o in orders]
                closed = await asyncio.gather(*(c.post(f"/api/sessions/{i}/close", headers=h, json={
                    "payment_method": "cash", "force": True}) for i in ids + ids[:4]))  # 4 double clicks
                assert sorted(r.status_code for r in closed) == [200] * 12 + [409] * 4
                assert sorted(r.json()["serial"] for r in closed if r.status_code == 200) == list(range(1, 13))
                assert (await c.get("/api/my-tax", headers=h)).json()["integrity"]["ok"]
    asyncio.run(go())
