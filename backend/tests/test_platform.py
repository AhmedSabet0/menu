"""Owner signup, AI menu import, roles, receipts, tax portal, expenses."""
import asyncio
import io
import json
import os
import time
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import text

from app import ai_menu, fiscal, ratelimit, theme
from app.config import settings
from app.db import SessionLocal, engine
from app.main import app

from .fake_openrouter import FakeOpenRouter, category, completion, item, menu


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_limits():
    ratelimit._hits.clear()


@pytest.fixture()
def ai(monkeypatch):
    fake = FakeOpenRouter()
    monkeypatch.setattr(settings, "openrouter_api_key", "test-key")
    monkeypatch.setattr(settings, "openrouter_base_url", fake.url)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(ai_menu.asyncio, "sleep", lambda s: real_sleep(0))
    yield fake
    fake.server.shutdown()


_n = 0


def new_restaurant(client, name="Cafe Test", **extra):
    global _n
    _n += 1
    ratelimit._hits.clear()
    r = client.post("/api/auth/signup", json={
        "restaurant_name": name, "owner_name": "Mona", "email": f"owner{_n}@{os.getpid()}.example.com",
        "password": "a-good-password", "tables": 3, "share_with_tax": True, **extra})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def staff(client, owner, role):
    email = f"{role}{time.time_ns()}@x.example.com"
    r = client.post("/api/users", headers=owner, json={"full_name": role, "email": email, "password": "secret1", "role": role})
    assert r.status_code == 201, r.text
    t = client.post("/api/auth/login", json={"email": email, "password": "secret1"}).json()["access_token"]
    return {"Authorization": f"Bearer {t}"}


def add_item(client, owner, price="100", name="Dish", station="kitchen"):
    c = client.post("/api/categories", headers=owner, json={"name": f"{name}s", "station": station}).json()
    r = client.post("/api/items", headers=owner, json={"category_id": c["id"], "name": name, "price": price})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def sell(client, owner, item_id, qty=1, table=0, headers=None, guests=None, pay="cash", **close):
    token = client.get("/api/tables", headers=owner).json()[table]["token"]
    r = client.post(f"/api/public/t/{token}/orders", headers=headers or {},
                    json={"items": [{"menu_item_id": item_id, "qty": qty}], "guests": guests})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/sessions/{r.json()['order']['session_id']}/close", headers=owner,
                    json={"payment_method": pay, "force": True, **close})
    assert r.status_code == 200, r.text
    return r.json()


def inspector(client):
    root = client.post("/api/auth/login", json={"email": settings.superadmin_email, "password": settings.superadmin_password})
    root = {"Authorization": f"Bearer {root.json()['access_token']}"}
    email = f"tax{time.time_ns()}@gov.example.com"
    r = client.post("/api/platform/inspectors", headers=root,
                    json={"full_name": "Inspector", "email": email, "password": "inspector-pass"})
    assert r.status_code == 201, r.text
    t = client.post("/api/auth/login", json={"email": email, "password": "inspector-pass"}).json()["access_token"]
    return {"Authorization": f"Bearer {t}"}, root


def png(w=800, h=1000, color="white"):
    img = Image.new("RGB", (w, h), color)
    ImageDraw.Draw(img).rectangle((100, 100, 400, 350), fill="red")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def run_import(client, owner, files, wait=20):
    r = client.post("/api/menu-imports", headers=owner, files=[("files", f) for f in files])
    assert r.status_code == 202, r.text
    end = time.time() + wait
    while time.time() < end:
        m = client.get(f"/api/menu-imports/{r.json()['id']}", headers=owner).json()
        if m["status"] != "processing":
            return m
        time.sleep(0.05)
    raise AssertionError("import did not finish")


# ------------------------------------------------------------------- signup
def test_signup_creates_a_ready_restaurant(client):
    owner = new_restaurant(client, "Koshary El Shark", tax_id="123456789")
    assert len(client.get("/api/tables", headers=owner).json()) == 3
    s = client.get("/api/settings", headers=owner).json()
    assert s["slug"].startswith("koshary-el-shark") and s["tax_consent_at"] and s["tax_id"] == "123456789"
    other = client.get("/api/settings", headers=new_restaurant(client, "Koshary El Shark")).json()
    assert other["slug"] != s["slug"] and other["id"] != s["id"]


def test_signup_rules(client, monkeypatch):
    base = {"restaurant_name": "X Cafe", "owner_name": "Ali", "email": "ali@x.example.com", "password": "long-enough",
            "share_with_tax": True}
    assert client.post("/api/auth/signup", json=base | {"share_with_tax": False}).status_code == 422
    assert client.post("/api/auth/signup", json=base | {"password": "short"}).status_code == 422
    assert client.post("/api/auth/signup", json=base | {"email": "not-an-email"}).status_code == 422
    assert client.post("/api/auth/signup", json=base).status_code == 201
    assert client.post("/api/auth/signup", json=base | {"email": " ALI@x.example.com "}).status_code == 409
    monkeypatch.setattr(settings, "allow_signup", False)
    assert client.post("/api/auth/signup", json=base | {"email": "b@x.example.com"}).status_code == 403


def test_login_is_rate_limited(client):
    for _ in range(10):
        assert client.post("/api/auth/login", json={"email": "owner@demo.local", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "owner@demo.local", "password": "owner123"}).status_code == 429


# ----------------------------------------------------------------- AI import
def test_ai_import_review_and_publish(client, ai):
    owner = new_restaurant(client)
    old = add_item(client, owner, name="Old dish")
    ai.answers = [completion(menu([
        category("Pizza", [
            item("Margherita", sizes=[{"name": "M", "name_ar": None, "price": 120}, {"name": "L", "name_ar": None, "price": 165.5}],
                 photo_image=1, photo_box=[100, 125, 350, 500]),
            item("Mystery", needs_review=True, review_note="Price is blurred"),
        ], options=[{"name": "Extras", "name_ar": None, "required": False, "multi": True,
                     "choices": [{"name": "Cheese", "name_ar": None, "extra_price": 25}]}]),
        category("Drinks", [item("Tea", 30)], station="bar"),
    ]))]
    m = run_import(client, owner, [("menu.png", png(), "image/png")])
    assert m["status"] == "ready", m
    sent = ai.requests[0]
    assert sent["path"] == "/api/v1/chat/completions" and sent["auth"] == "Bearer test-key"
    assert sent["body"]["response_format"]["json_schema"]["strict"] is True
    assert sent["body"]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

    draft = m["draft"]
    pizza, mystery = draft["categories"][0]["items"]
    assert pizza["image_url"].startswith("/uploads/") and client.get(pizza["image_url"]).headers["content-type"] == "image/webp"
    assert mystery["needs_review"] and mystery["price"] is None

    url = f"/api/menu-imports/{m['id']}"
    r = client.post(f"{url}/publish", headers=owner, json={"draft": draft})
    assert r.status_code == 422 and "Mystery" in r.json()["detail"]
    mystery["price"] = 99
    assert client.put(f"{url}/draft", headers=owner, json=draft).status_code == 200
    assert client.post(f"{url}/publish", headers=owner, json={"draft": draft}).json() == {"items": 3, "categories": 2}
    assert client.post(f"{url}/publish", headers=owner, json={"draft": draft}).status_code == 409

    token = client.get("/api/tables", headers=owner).json()[0]["token"]
    page = client.get(f"/api/public/t/{token}").json()
    names = [i["name"] for c in page["menu"] for i in c["items"]]
    assert names == ["Margherita", "Mystery", "Tea"]
    marg = page["menu"][0]["items"][0]
    assert D(str(marg["price"])) == 120 and [c["price"] for c in marg["options"][0]["choices"]] == [0, 45.5]
    assert page["restaurant"]["branding"]["theme"] == "dark"
    r = client.post(f"/api/public/t/{token}/orders", json={"items": [
        {"menu_item_id": marg["id"], "qty": 1, "options": {"Size": ["L"], "Extras": ["Cheese"]}}]})
    assert D(str(r.json()["order"]["items"][0]["line_total"])) == D("190.50")
    r = client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": old, "qty": 1}]})
    assert r.status_code == 409  # the replaced menu can't be ordered anymore


def test_ai_import_merges_pages_and_splits_long_ones(client, ai):
    owner = new_restaurant(client)

    def answer(body):
        images = len(body["messages"][1]["content"]) - 1
        if images > 1:  # the tall page: pretend the answer got cut off
            return completion(menu([]), finish="length")
        return completion(menu([category("Grill", [item("Kofta", 150), item(f"Dish {len(ai.requests)}", 80)]),
                                category("", [item("Rice", 20)], continues_previous=True)]))
    ai.answers = [answer]
    m = run_import(client, owner, [("tall.png", png(600, 1900), "image/png"), ("p2.png", png(), "image/png")])
    assert m["status"] == "ready" and m["pages_done"] == 2, m
    cats = m["draft"]["categories"]
    assert [c["name"] for c in cats] == ["Grill"]
    names = [i["name"] for i in cats[0]["items"]]
    assert names.count("Kofta") == 1 and names.count("Rice") == 1 and len(names) > 3


def test_ai_errors_are_explained(client, ai):
    owner = new_restaurant(client)
    ai.answers = [(402, {"error": {"code": 402, "message": "Insufficient credits"}})]
    m = run_import(client, owner, [("a.png", png(), "image/png")])
    assert m["status"] == "failed" and "credit" in m["error"] and len(ai.requests) == 1

    ai.answers = [(429, {"error": {"code": 429, "message": "slow down"}}), completion(menu([category("A", [item("B", 5)])]))]
    r = client.post(f"/api/menu-imports/{m['id']}/retry", headers=owner)
    assert r.status_code == 202
    for _ in range(200):
        again = client.get(f"/api/menu-imports/{r.json()['id']}", headers=owner).json()
        if again["status"] != "processing":
            break
        time.sleep(0.05)
    assert again["status"] == "ready" and len(ai.requests) == 3  # retried after the 429

    ai.answers = [completion(menu([], is_menu=False))]
    m = run_import(client, owner, [("cat.png", png(), "image/png")])
    assert m["status"] == "failed" and "No menu items" in m["error"]


def test_ai_import_limits(client, ai, monkeypatch):
    owner = new_restaurant(client)
    r = client.post("/api/menu-imports", headers=owner, files=[("files", ("x.png", b"<svg onload=alert(1)>", "image/png"))])
    assert r.status_code == 415
    monkeypatch.setattr(settings, "ai_imports_per_day", 1)
    ai.answers = [completion(menu([category("A", [item("B", 5)])]))]
    first = run_import(client, owner, [("a.png", png(), "image/png")])
    assert client.post("/api/menu-imports", headers=owner, files=[("files", ("a.png", png(), "image/png"))]).status_code == 429
    assert client.get(f"/api/menu-imports/{first['id']}", headers=new_restaurant(client)).status_code == 404
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    assert client.post("/api/menu-imports", headers=owner, files=[("files", ("a.png", png(), "image/png"))]).status_code == 503


def test_pdf_import(client, ai):
    owner = new_restaurant(client)
    buf = io.BytesIO()
    pages = [Image.open(io.BytesIO(png())).convert("RGB") for _ in range(2)]
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:])
    ai.answers = [completion(menu([category("A", [item("B", 5)])]))]
    m = run_import(client, owner, [("menu.pdf", buf.getvalue(), "application/pdf")])
    assert m["status"] == "ready" and len(m["pages"]) == 2 and len(ai.requests) == 2


@pytest.mark.parametrize("colors", [("#ffffff", "#ffff00", "#fefefe"), ("#000000", "#050505", "#101010"),
                                    ("#7a1f1f", "#7a1f1f", "#7a1f1f"), ("#808080", "#808080", "#808080")])
def test_theme_is_always_readable(colors):
    p = theme.derive(*colors)
    for key in ("ink", "muted", "heading_color", "accent"):
        assert min(theme.contrast(p[key], p["bg"]), theme.contrast(p[key], p["card"])) >= 4.4, key
    assert theme.contrast(p["on_primary"], p["primary"]) >= 4.4


# ------------------------------------------------------------ roles & guests
def test_waiter_flow_and_guests(client):
    owner = new_restaurant(client)
    waiter, chef, bar = (staff(client, owner, r) for r in ("waiter", "kitchen", "bar"))
    dish = add_item(client, owner)
    token = client.get("/api/tables", headers=waiter).json()[0]["token"]

    client.post(f"/api/public/t/{token}/call", json={"reason": "waiter"})
    table = client.get("/api/floor", headers=waiter).json()[0]
    assert table["call_reason"] == "waiter" and table["session"] is None
    assert client.post(f"/api/floor/{table['id']}/answer", headers=waiter).status_code == 200
    assert client.get("/api/floor", headers=waiter).json()[0]["call_reason"] is None

    r = client.post(f"/api/public/t/{token}/orders", headers=waiter, json={"items": [{"menu_item_id": dish, "qty": 1}], "guests": 4})
    order = r.json()["order"]
    assert order["placed_by"]
    assert client.get(f"/api/public/t/{token}").json()["table"]["guests"] == 4
    line = order["items"][0]["id"]
    step = lambda who, s: client.patch(f"/api/order-items/{line}", headers=who, json={"status": s}).status_code  # noqa: E731
    assert step(waiter, "preparing") == 403 and step(waiter, "cancelled") == 403
    assert step(chef, "ready") == 200 and step(waiter, "served") == 200
    sid = order["session_id"]
    assert client.patch(f"/api/sessions/{sid}/guests", headers=waiter, json={"guests": 5}).status_code == 200
    assert client.post(f"/api/sessions/{sid}/close", headers=waiter, json={"payment_method": "cash"}).status_code == 403
    inv = client.post(f"/api/sessions/{sid}/close", headers=owner, json={"payment_method": "card"}).json()
    assert inv["guests"] == 5 and inv["serial"] == 1

    for who in (waiter, chef, bar):
        for path in ("/api/reports/summary", "/api/my-tax", "/api/users", "/api/expenses", "/api/menu-imports", "/api/tax/overview"):
            assert client.get(path, headers=who).status_code == 403, path
    # staff of another restaurant are just customers here
    r = client.post(f"/api/public/t/{token}/orders", headers=new_restaurant(client), json={"items": [{"menu_item_id": dish, "qty": 1}]})
    assert r.status_code == 201 and r.json()["order"]["placed_by"] is None


# --------------------------------------------------------- money & receipts
def test_prices_including_vat(client):
    owner = new_restaurant(client)
    client.patch("/api/settings", headers=owner, json={"vat_rate": 14, "service_rate": 0, "prices_include_vat": True})
    inv = sell(client, owner, add_item(client, owner, "114"), qty=2)
    assert D(str(inv["total"])) == 228 and D(str(inv["vat"])) == 28 and D(str(inv["net_sales"])) == 200
    # with 12% service, taxed: 228 + 27.36 = 255.36 of which VAT is 31.36
    client.patch("/api/settings", headers=owner, json={"service_rate": 12, "vat_on_service": True})
    inv = sell(client, owner, client.get("/api/items", headers=owner).json()[0]["id"], qty=2)
    assert D(str(inv["total"])) == D("255.36") and D(str(inv["vat"])) == D("31.36")


@pytest.mark.parametrize("vat,service,on_service,included,discount", [
    (14, 12, True, False, 0), (14, 12, False, False, 33.33), (14, 12, True, True, 7), (14, 12, False, True, 0), (0, 0, True, False, 5)])
def test_receipt_document_matches_invoice(client, vat, service, on_service, included, discount):
    owner = new_restaurant(client)
    client.patch("/api/settings", headers=owner, json={"vat_rate": vat, "service_rate": service, "vat_on_service": on_service,
                                                       "prices_include_vat": included, "tax_id": "123456789"})
    inv = sell(client, owner, add_item(client, owner, "99.95", 'Fish "N\' Chips\\'), qty=3, discount=discount)
    doc = json.loads(client.get("/api/my-tax/eta-receipts.json", headers=owner).text)["receipts"][0]
    assert abs(D(str(doc["totalAmount"])) - D(str(inv["total"]))) <= D("0.02")
    t1 = sum(D(str(t["amount"])) for t in doc["taxTotals"] if t["taxType"] == "T1")
    assert abs(t1 - D(str(inv["vat"]))) <= D("0.02")
    line = doc["itemData"][0]
    assert abs(sum(D(str(t["amount"])) for t in line.get("taxableItems", [])) + D(str(line["netSale"])) - D(str(line["total"]))) < D("0.0001")
    assert len(doc["header"]["uuid"]) == 64 and doc["header"]["previousUUID"] == "" and doc["seller"]["rin"] == "123456789"
    assert client.get("/api/my-tax", headers=owner).json()["integrity"] == {"receipts": 1, "ok": True, "problems": []}


def test_eta_serialization():
    doc = {"a": fiscal.Num("1.50"), "items": [{"n": "x"}, {"n": "y"}], "sub": {"b": "text"}}
    assert fiscal.serialize(doc) == '"A""1.50""ITEMS""ITEMS""N""x""ITEMS""N""y""SUB""B""text"'
    assert fiscal.loads(fiscal.dumps(doc)) == doc


def tamper(sql):
    async def go():
        await engine.dispose(close=False)
        async with SessionLocal() as db:
            await db.execute(text(sql))
            await db.commit()
        await engine.dispose()
    asyncio.run(go())


def test_receipt_chain_detects_tampering(client):
    owner = new_restaurant(client)
    dish = add_item(client, owner)
    invoices = [sell(client, owner, dish, qty=n) for n in (1, 2, 3)]
    assert [i["serial"] for i in invoices] == [1, 2, 3]
    check = lambda: client.get("/api/my-tax", headers=owner).json()["integrity"]  # noqa: E731
    assert check()["ok"]
    tamper(f"UPDATE invoices SET total = 1 WHERE id = {invoices[1]['id']}")
    assert check()["problems"] == [{"serial": 2, "problem": "amount_changed"}]
    r = client.get(f"/api/public/receipts/{invoices[1]['uuid']}").json()
    assert r["intact"] is False
    assert client.get(f"/api/public/receipts/{invoices[0]['uuid']}").json()["intact"] is True
    tamper(f"DELETE FROM invoices WHERE id = {invoices[1]['id']}")
    problems = {p["problem"] for p in check()["problems"]}
    assert problems == {"missing", "chain_broken", "bill_without_receipt"}
    tamper(f"DELETE FROM invoices WHERE id = {invoices[2]['id']}")  # the last one leaves no gap
    assert "bill_without_receipt" in {p["problem"] for p in check()["problems"]}


# -------------------------------------------------- profit, expenses, portal
def test_profit_expenses_and_tax_portal(client):
    tax, root = inspector(client)
    owner = new_restaurant(client, "=SUM(A1) Cafe")
    client.patch("/api/settings", headers=owner, json={"vat_rate": 14, "service_rate": 10, "vat_on_service": True})
    dish = add_item(client, owner, "100")
    ing = client.post("/api/ingredients", headers=owner, json={"name": "Rice", "unit": "g", "cost_per_unit": "0.05"}).json()
    client.post(f"/api/ingredients/{ing['id']}/restock", headers=owner, json={"qty": 1000, "unit_cost": "0.10"})
    client.put(f"/api/items/{dish}/recipe", headers=owner, json=[{"ingredient_id": ing["id"], "qty": 200}])
    sell(client, owner, dish, qty=2, guests=3)     # 200 + 20 service + 30.80 VAT = 250.80, ingredients 40
    client.post(f"/api/ingredients/{ing['id']}/restock", headers=owner, json={"qty": 600, "unit_cost": "9"})
    today = client.get("/api/reports/summary", headers=owner).json()["to"]
    assert client.post("/api/expenses", headers=owner, json={"spent_on": today, "category": "rent", "amount": 50}).status_code == 201
    assert client.post("/api/expenses", headers=owner, json={"spent_on": today, "category": "bribes", "amount": 50}).status_code == 422

    rep = client.get("/api/reports/summary", headers=owner).json()
    want = {"total": "250.80", "vat": "30.80", "net_sales": "200", "revenue": "220", "cost": "40", "consumption": "40",
            "purchases": "5500", "expenses": "50", "net_profit": "130", "avg_per_guest": "83.60"}
    assert {k: D(str(rep[k])) for k in want} == {k: D(v) for k, v in want.items()}
    assert rep["guests"] == 3 and rep["cost_coverage"] == 100

    view = client.get("/api/tax/overview", headers=tax).json()
    me = client.get("/api/settings", headers=owner).json()
    row = next(r for r in view["restaurants"] if r["id"] == me["id"])
    assert row["figures"]["net_profit"] == rep["net_profit"] and "no_tax_id" in row["flags"]
    detail = client.get(f"/api/tax/restaurants/{me['id']}", headers=tax).json()
    assert detail["consumed"][0]["name"] == "Rice" and D(str(detail["consumed"][0]["qty"])) == 400
    assert detail["integrity"]["ok"] and D(str(detail["expenses_by_category"]["rent"])) == 50
    receipts = client.get(f"/api/tax/restaurants/{me['id']}/receipts", headers=tax).json()
    assert receipts["total"] == 1
    one = client.get(f"/api/tax/restaurants/{me['id']}/receipts/{receipts['receipts'][0]['id']}", headers=tax).json()
    assert one["problem"] is None and one["document"]["header"]["receiptNumber"] == "1"
    csv = client.get("/api/tax/overview.csv", headers=tax).text
    assert "'=SUM(A1) Cafe" in csv
    assert "250.80" in client.get(f"/api/tax/restaurants/{me['id']}/receipts.csv", headers=tax).text

    # the owner sees who looked
    log = client.get("/api/my-tax", headers=owner).json()["log"]
    assert [e["action"] for e in log].count("inspector_viewed") == 1

    # inspectors read tax data only; owners can't open the portal
    for method, path in (("get", "/api/settings"), ("get", "/api/items"), ("get", "/api/platform/tenants"), ("get", "/api/my-tax")):
        assert getattr(client, method)(path, headers=tax).status_code == 403, path
    assert client.get("/api/tax/overview", headers=owner).status_code == 403
    assert client.get("/api/tax/overview", headers=root).status_code == 403

    # without the owner's agreement the restaurant is invisible
    client.patch(f"/api/platform/tenants/{me['id']}", headers=root, json={"stop_tax_sharing": True})
    assert me["id"] not in [r["id"] for r in client.get("/api/tax/overview", headers=tax).json()["restaurants"]]
    for path in ("", "/receipts", "/receipts.csv", f"/receipts/{receipts['receipts'][0]['id']}"):
        assert client.get(f"/api/tax/restaurants/{me['id']}{path}", headers=tax).status_code == 404
    client.post("/api/my-tax/share", headers=owner)
    assert client.get(f"/api/tax/restaurants/{me['id']}", headers=tax).status_code == 200


def test_arabic_names_are_kept_on_the_order(client):
    owner = new_restaurant(client)
    cat = client.post("/api/categories", headers=owner, json={"name": "Drinks", "station": "bar"}).json()["id"]
    item_id = client.post("/api/items", headers=owner, json={
        "category_id": cat, "name": "Tea", "name_ar": "TEA-AR", "price": 20,
        "options": [{"name": "Size", "required": True, "choices": [{"name": "L", "name_ar": "L-AR", "price": 5}]}]}).json()["id"]
    token = client.get("/api/tables", headers=owner).json()[0]["token"]
    r = client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": item_id, "qty": 1, "options": {"Size": ["L"]}}]})
    line = r.json()["order"]["items"][0]
    assert (line["name"], line["name_ar"], line["options"], line["options_ar"]) == ("Tea", "TEA-AR", ["L"], ["L-AR"])


def test_new_restaurants_charge_only_menu_prices(client):
    owner = new_restaurant(client)
    assert D(str(sell(client, owner, add_item(client, owner, "80"))["total"])) == 80


def test_menu_editing_and_design(client):
    owner = new_restaurant(client)
    a, b = add_item(client, owner, name="A"), add_item(client, owner, name="B")
    assert client.delete(f"/api/items/{a}", headers=owner).status_code == 204
    assert [i["name"] for i in client.get("/api/items", headers=owner).json()] == ["B"]
    cat = client.get("/api/items", headers=owner).json()[0]["category_id"]
    assert client.delete(f"/api/categories/{cat}", headers=owner).status_code == 204
    assert client.get("/api/items", headers=owner).json() == []
    token = client.get("/api/tables", headers=owner).json()[0]["token"]
    assert client.post(f"/api/public/t/{token}/orders", json={"items": [{"menu_item_id": b, "qty": 1}]}).status_code == 409
    assert [t["number"] for t in client.post("/api/tables/bulk", headers=owner, json={"count": 2}).json()] == ["4", "5"]

    r = client.post("/api/uploads?kind=logo", headers=owner, files={"file": ("l.png", png(300, 100), "image/png")})
    assert r.status_code == 201
    r = client.patch("/api/design", headers=owner, json={"colors": {"bg": "#ffffff", "primary": "#0b6e4f", "accent": "#e07a1f"}, "font": "elegant"})
    assert r.json()["branding"]["logo_url"] and r.json()["branding"]["primary"] == "#0b6e4f"
    assert client.patch("/api/design", headers=owner, json={"colors": {"bg": "red;}", "primary": "#0b6e4f", "accent": "#e07a1f"}}).status_code == 422
    assert client.get("/uploads/../app/config.py").status_code == 404


def test_password_change(client):
    owner = new_restaurant(client)
    assert client.post("/api/auth/password", headers=owner, json={"current": "wrong", "new": "another-password"}).status_code == 403
    assert client.post("/api/auth/password", headers=owner, json={"current": "a-good-password", "new": "another-password"}).status_code == 200
