"""End-to-end flow: QR menu -> order -> kitchen -> cashier -> reports -> inventory.

Run:  pytest -q
"""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def login(client, email, pw):
    r = client.post("/api/auth/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_full_flow(client):
    owner = login(client, "owner@demo.local", "owner123")
    cashier = login(client, "cashier@demo.local", "cashier123")
    kitchen = login(client, "kitchen@demo.local", "kitchen123")

    tables = client.get("/api/tables", headers=owner).json()
    token = tables[4]["token"]  # table 5
    assert tables[4]["number"] == "5"
    assert client.get(f"/api/public/qr/{token}.png").headers["content-type"] == "image/png"

    menu = client.get(f"/api/public/t/{token}").json()
    assert menu["table"]["number"] == "5"
    items = {i["name"]: i for c in menu["menu"] for i in c["items"]}

    beans_before = next(i for i in client.get("/api/ingredients", headers=owner).json() if i["name"] == "Coffee beans")

    r = client.post(f"/api/public/t/{token}/orders", json={"items": [
        {"menu_item_id": items["Cappuccino"]["id"], "qty": 2, "notes": "no sugar"},
        {"menu_item_id": items["Classic Burger"]["id"], "qty": 1},
    ]})
    assert r.status_code == 201, r.text
    order = r.json()["order"]
    assert order["table_number"] == "5"

    # stock deducted: 2 cappuccino x 18g
    beans_after = next(i for i in client.get("/api/ingredients", headers=owner).json() if i["name"] == "Coffee beans")
    assert Decimal(str(beans_before["stock_qty"])) - Decimal(str(beans_after["stock_qty"])) == 36

    # kitchen sees burger only, bar sees cappuccino only
    kds_k = client.get("/api/kds?station=kitchen", headers=kitchen).json()
    kds_b = client.get("/api/kds?station=bar", headers=kitchen).json()
    assert [i["name"] for i in kds_k[0]["items"]] == ["Classic Burger"]
    assert [i["name"] for i in kds_b[0]["items"]] == ["Cappuccino"]

    burger_id = kds_k[0]["items"][0]["id"]
    assert client.patch(f"/api/order-items/{burger_id}", json={"status": "preparing"}, headers=kitchen).status_code == 200
    assert client.patch(f"/api/order-items/{burger_id}", json={"status": "ready"}, headers=kitchen).status_code == 200
    # kitchen can't cancel
    capp_id = kds_b[0]["items"][0]["id"]
    assert client.patch(f"/api/order-items/{capp_id}", json={"status": "cancelled"}, headers=kitchen).status_code == 403

    # second order on same table joins the same session
    r2 = client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": items["Tea"]["id"], "qty": 1}]})
    assert r2.json()["order"]["session_id"] == order["session_id"]
    tea_id = r2.json()["order"]["items"][0]["id"]
    assert client.patch(f"/api/order-items/{tea_id}", json={"status": "cancelled"}, headers=cashier).status_code == 200

    bill = client.get(f"/api/public/t/{token}/bill").json()["session"]
    # 2*70 + 180 = 320 ; service 12% = 38.40 ; vat 14% of 358.40 = 50.18 ; total 408.58
    assert Decimal(str(bill["totals"]["subtotal"])) == Decimal("320.00")
    assert Decimal(str(bill["totals"]["total"])) == Decimal("408.58")

    assert client.post(f"/api/public/t/{token}/call", json={"reason": "bill"}).status_code == 200

    sessions = client.get("/api/sessions", headers=cashier).json()
    s = next(x for x in sessions if x["table_number"] == "5")
    assert s["bill_requested"] is True

    # can't close while items are still active
    r = client.post(f"/api/sessions/{s['id']}/close", json={"payment_method": "cash"}, headers=cashier)
    assert r.status_code == 409
    r = client.post(f"/api/sessions/{s['id']}/close", json={"payment_method": "cash", "force": True}, headers=cashier)
    assert r.status_code == 200, r.text
    inv = r.json()
    assert Decimal(str(inv["total"])) == Decimal("408.58")
    assert {l["name"] for l in inv["lines"]} == {"Cappuccino", "Classic Burger"}

    # new order after close opens a new session
    r3 = client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": items["Espresso"]["id"], "qty": 1}]})
    assert r3.json()["order"]["session_id"] != order["session_id"]

    rep = client.get("/api/reports/summary", headers=owner).json()
    assert rep["invoices"] == 1
    assert Decimal(str(rep["total"])) == Decimal("408.58")
    assert Decimal(str(rep["vat"])) == Decimal("50.18")
    assert rep["top_items"][0]["name"] == "Cappuccino" or rep["top_items"][0]["name"] == "Classic Burger"
    assert Decimal(str(rep["gross_profit"])) > 0
    assert client.get("/api/reports/summary", headers=cashier).status_code == 403


def test_tenant_isolation(client):
    admin = login(client, "admin@platform.local", "admin123")
    r = client.post("/api/platform/tenants", json={
        "name": "Other Resto", "slug": "other", "owner_name": "O", "owner_email": "o@other.local",
        "owner_password": "secret1"}, headers=admin)
    assert r.status_code == 201, r.text
    other = login(client, "o@other.local", "secret1")
    assert client.get("/api/tables", headers=other).json() == []
    demo_owner = login(client, "owner@demo.local", "owner123")
    demo_table = client.get("/api/tables", headers=demo_owner).json()[0]
    assert client.put(f"/api/tables/{demo_table['id']}", json={"number": "X"}, headers=other).status_code == 404
    # suspend tenant -> its staff are locked out
    tid = next(t["id"] for t in client.get("/api/platform/tenants", headers=admin).json() if t["slug"] == "other")
    client.patch(f"/api/platform/tenants/{tid}", json={"is_active": False}, headers=admin)
    assert client.get("/api/tables", headers=other).status_code == 403


def test_out_of_stock(client):
    owner = login(client, "owner@demo.local", "owner123")
    cake = next(i for i in client.get("/api/items", headers=owner).json() if i["name"] == "Chocolate Cake")
    ing_id = cake["recipe"][0]["ingredient_id"]
    client.post(f"/api/ingredients/{ing_id}/adjust", json={"counted_qty": 1}, headers=owner)
    token = client.get("/api/tables", headers=owner).json()[0]["token"]
    r = client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": cake["id"], "qty": 2}]})
    assert r.status_code == 409
    client.post(f"/api/ingredients/{ing_id}/adjust", json={"counted_qty": 0}, headers=owner)
    menu = client.get(f"/api/public/t/{token}").json()
    cake_pub = next(i for c in menu["menu"] for i in c["items"] if i["name"] == "Chocolate Cake")
    assert cake_pub["available"] is False


def test_websocket_receives_new_order(client):
    owner = login(client, "owner@demo.local", "owner123")
    tok = owner["Authorization"].split()[1]
    tables = client.get("/api/tables", headers=owner).json()
    menu = client.get(f"/api/public/t/{tables[2]['token']}").json()
    espresso = next(i for c in menu["menu"] for i in c["items"] if i["name"] == "Espresso")
    with client.websocket_connect(f"/ws?token={tok}") as ws:
        client.post(f"/api/public/t/{tables[2]['token']}/orders",
                    json={"items": [{"menu_item_id": espresso["id"], "qty": 1}]})
        msg = ws.receive_json()
        assert msg["event"] == "order.new"
        assert msg["data"]["table_number"] == "3"


def test_concurrent_first_orders_share_one_session():
    """Two phones on the same empty table order at the same moment."""
    import asyncio
    import httpx
    from app.main import app as asgi_app

    from app.db import engine

    async def run():
        await engine.dispose(close=False)  # pooled connections belong to the TestClient loop
        transport = httpx.ASGITransport(app=asgi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            tok = (await c.post("/api/auth/login", json={"email": "owner@demo.local", "password": "owner123"})).json()["access_token"]
            h = {"Authorization": f"Bearer {tok}"}
            table = (await c.get("/api/tables", headers=h)).json()[8]
            menu = (await c.get(f"/api/public/t/{table['token']}")).json()
            tea = next(i for cat in menu["menu"] for i in cat["items"] if i["name"] == "Tea")
            body = {"items": [{"menu_item_id": tea["id"], "qty": 1}]}
            rs = await asyncio.gather(*[c.post(f"/api/public/t/{table['token']}/orders", json=body) for _ in range(5)])
            assert all(r.status_code == 201 for r in rs), [r.text for r in rs]
            assert len({r.json()["order"]["session_id"] for r in rs}) == 1
        await engine.dispose()  # don't leak connections bound to this loop into later tests

    asyncio.run(run())


def test_item_options_pricing(client):
    owner = login(client, "owner@demo.local", "owner123")
    cat = client.get("/api/categories", headers=owner).json()[0]
    r = client.post("/api/items", headers=owner, json={
        "category_id": cat["id"], "name": "Flat White X", "price": 90,
        "options": [
            {"name": "Size", "required": True, "choices": [{"name": "Medium", "price": 0}, {"name": "Large", "price": 25}]},
            {"name": "Extras", "multi": True, "choices": [{"name": "Shot", "price": 25}, {"name": "Nutella", "price": 30}]},
        ]})
    assert r.status_code == 201, r.text
    item_id = r.json()["id"]
    token = client.get("/api/tables", headers=owner).json()[6]["token"]
    url = f"/api/public/t/{token}/orders"

    # required group missing
    assert client.post(url, json={"items": [{"menu_item_id": item_id, "qty": 1}]}).status_code == 409
    # unknown choice
    assert client.post(url, json={"items": [{"menu_item_id": item_id, "qty": 1, "options": {"Size": ["XL"]}}]}).status_code == 409
    # two choices in single group
    bad = {"Size": ["Medium", "Large"]}
    assert client.post(url, json={"items": [{"menu_item_id": item_id, "qty": 1, "options": bad}]}).status_code == 409

    ok = client.post(url, json={"items": [{"menu_item_id": item_id, "qty": 2,
                                           "options": {"Size": ["Large"], "Extras": ["Shot", "Nutella"]}}]})
    assert ok.status_code == 201, ok.text
    line = ok.json()["order"]["items"][0]
    assert Decimal(str(line["unit_price"])) == Decimal("170.00")  # 90 + 25 + 25 + 30
    assert Decimal(str(line["line_total"])) == Decimal("340.00")
    assert line["options"] == ["Large", "Shot", "Nutella"]


def test_option_min_max(client):
    owner = login(client, "owner@demo.local", "owner123")
    cat = client.get("/api/categories", headers=owner).json()[0]
    sides = {"name": "Sides", "required": True, "multi": True, "min": 2, "max": 2,
             "choices": [{"name": "Rice"}, {"name": "Fries"}, {"name": "Salad"}]}
    item_id = client.post("/api/items", headers=owner, json={
        "category_id": cat["id"], "name": "Steak X", "price": 300, "options": [sides]}).json()["id"]
    token = client.get("/api/tables", headers=owner).json()[7]["token"]
    url = f"/api/public/t/{token}/orders"
    one = {"items": [{"menu_item_id": item_id, "qty": 1, "options": {"Sides": ["Rice"]}}]}
    three = {"items": [{"menu_item_id": item_id, "qty": 1, "options": {"Sides": ["Rice", "Fries", "Salad"]}}]}
    two = {"items": [{"menu_item_id": item_id, "qty": 1, "options": {"Sides": ["Rice", "Fries"]}}]}
    assert client.post(url, json=one).status_code == 409
    assert client.post(url, json=three).status_code == 409
    assert client.post(url, json=two).status_code == 201
