# QR Order — multi-restaurant ordering SaaS

The customer scans the QR code on their table, browses the menu, and places an order.
The order appears right away on the kitchen or bar screen, the cashier closes the bill
and prints the receipt, and the owner gets sales, tax, stock and profit reports.

Restaurant owners sign up on their own, upload photos of their paper menu, and an AI model on OpenRouter turns
them into the ordering menu. Tax inspectors get a read-only portal with guests, consumption, VAT and profit per restaurant.

**Stack:** FastAPI · PostgreSQL · SQLAlchemy 2 (async) · WebSockets · vanilla JS (no build step) · Docker Compose

## Quick start

```bash
cp .env.example .env          # edit PUBLIC_BASE_URL, secrets
docker compose up -d --build
```

Open http://localhost:8000/login

| Account | Email | Password | Lands on |
|---|---|---|---|
| Platform superadmin | admin@platform.local | from `.env` | `/admin` (restaurants) |
| Demo owner | owner@demo.local | owner123 | `/admin` |
| Demo cashier | cashier@demo.local | cashier123 | `/cashier` |
| Demo waiter | waiter@demo.local | waiter123 | `/waiter` |
| Demo chef | kitchen@demo.local | kitchen123 | `/kitchen` |
| Demo barista | bar@demo.local | barista123 | `/kitchen` (bar) |

To test on a phone, set `PUBLIC_BASE_URL=http://<your-LAN-IP>:8000` and restart. Then open **Admin → Tables & QR** and scan a code.

## Screens

| URL | Who | What |
|---|---|---|
| `/signup` | New owner | Creates the restaurant, its tables and the owner account |
| `/m/<table-token>` | Customer (no login) | Menu, cart, guest count, place order, live status, call waiter, request bill |
| `/waiter` | Waiter | All tables with their state, take an order for a table, serve, answer calls, guest count |
| `/kitchen` | Chef / barista | Live tickets per station, Start, Ready, Served, mark items out of stock |
| `/cashier` | Cashier | Open bills, cancel items, discount, cash/card, 80 mm receipt, today's receipts |
| `/admin` | Owner / manager | Reports, menu, AI menu reading, menu design, tables and QR cards, staff, stock, expenses, tax, settings |
| `/admin` | Superadmin | Restaurants, tax inspector accounts |
| `/tax` | Tax inspector | Read-only figures per restaurant, receipts, record check, CSV export |
| `/r/<receipt-code>` | Anyone with the printed receipt | Shows what the system recorded for that receipt |

Staff screens are in Arabic and English and can be installed on a phone or tablet ("Add to Home screen").

API docs: http://localhost:8000/docs

## How it works

```
Customer phone ──HTTP──► FastAPI ──► PostgreSQL
                              │
                              └─WebSocket (per-restaurant room)──► Kitchen / Bar / Cashier screens
```

- **Multi-tenant:** a shared database where every row has a `tenant_id`. Every staff query is filtered by the logged-in user's tenant, and suspending a tenant locks out its staff and its QR menus.
- **QR security:** each table has a random token, so customers can't guess other tables' URLs. Use "New QR" to invalidate a code that was photographed.
- **Table session:** the first order opens a session (one bill per visit). Later orders from any phone at that table join the same bill. A partial unique index guarantees there is never more than one open bill per table, even when several phones order at the same moment.
- **Stations:** every category is assigned to `kitchen` or `bar`, and each item in an order is routed to its station.
- **Pricing:** `subtotal − discount → + service % → + VAT %`. If menu prices already include VAT, the VAT part is extracted instead of added. You can choose whether VAT applies on top of the service charge (common in Egypt). Prices and costs are copied into the order lines, so later menu changes don't alter old bills.
- **Inventory:** each menu item has a recipe (ingredients per portion). Placing an order checks stock and deducts it atomically, using row locks. Voiding a *pending* item puts the stock back. Items without stock show as "Sold out" on the menu. Purchases update a weighted-average cost, and physical counts record adjustments.
- **Reports:** net sales, collected total, VAT, service, discounts, ingredient cost, gross profit, average ticket, and breakdowns by payment method, cashier, day and hour, plus top items with margin. Days follow the restaurant's timezone.
- **Net profit:** collected − VAT − ingredients used (from recipes) − recorded expenses. Dishes without a recipe count as zero cost, and the report says what share of sales has one.
- **Roles:** `superadmin` (platform) · `tax_inspector` (portal only) · `owner` · `manager` · `cashier` (bills, voids, discounts up to 20%) · `waiter` · `kitchen` · `bar`.

## AI menu reading

1. Create a key at https://openrouter.ai/settings/keys, set a credit limit on it, and put it in `.env` as `OPENROUTER_API_KEY`.
2. Restart: `docker compose up -d`.
3. The owner uploads photos or a PDF (up to 20 pages), reviews the result next to the original, and publishes.

Each page is sent as images with a strict JSON schema. Unclear prices are flagged, never guessed silently, and nothing is
published without review. Replacing a menu archives the old dishes, so past receipts keep their data. Change the model with
`OPENROUTER_MODEL`; it must accept images and structured outputs. `AI_IMPORTS_PER_DAY` limits the cost per restaurant.

## Tax module

- Every closed bill gets a gapless serial per restaurant and a document in the structure of the Egyptian Tax Authority (ETA)
  e-receipt v1.2. Its UUID is the SHA-256 of the document, which contains the UUID of the previous receipt. Changing, deleting
  or inserting a receipt directly in the database is detected and shown to the owner and the inspector.
- This is tamper-*evident*, not tamper-proof: someone with full server access could rebuild the whole chain.
- **Receipts are not sent to ETA.** That needs each restaurant's own ETA registration, POS credentials and item codes (GS1/EGS).
  The owner's Tax page lists what is missing and exports receipts as CSV, or as ETA-structured JSON in batches of 500.
- The code on the printed receipt opens `/r/<code>` on this system. It is not an ETA e-receipt, and the receipt says so.
- Inspectors see only restaurants whose owner agreed to share. New owners agree at sign-up; existing owners agree on the Tax page.
  Owners see every visit in their activity record.
- Refunds after a bill is closed are not implemented (ETA has a separate return-receipt document).


## Importing a real restaurant

A restaurant (its menu with sizes, milk choices and extras, its staff, tables and branding) can be described in one JSON file. See `backend/app/seeds/lecafecrochet.json` for an example.

Staff passwords and table tokens are never in that file. To set them yourself, create `backend/app/seeds/private/<same file name>`
(ignored by git). Without it, the import creates random ones and prints the passwords once.

```json
{"passwords": {"owner@example.local": "..."}, "table_tokens": {"1": "..."}}
```

```bash
docker compose -f docker-compose.shared-caddy.yml exec app python -m app.import_menu app/seeds/lecafecrochet.json
# re-import after editing the menu (old items are hidden, past bills keep their data)
docker compose -f docker-compose.shared-caddy.yml exec app python -m app.import_menu app/seeds/lecafecrochet.json --replace-menu
```

Printable branded QR table cards (A4, 4 per page) are in the app under **Admin → Tables & QR**. To build the PDF from a seed file
that has its table tokens in `seeds/private/`, run this on any machine with Chrome:

```bash
pip install "qrcode[pil]"
python tools/make_qr_cards.py backend/app/seeds/lecafecrochet.json --base-url https://your-domain --out qr-cards.pdf
```

## Running behind an existing Caddy

If another Caddy container already owns ports 80/443, use `docker-compose.shared-caddy.yml`. It joins that Caddy's Docker network (`CADDY_NETWORK`) under the alias `qr-app`. Then add a site block to that Caddyfile:

```
qr.example.com {
    reverse_proxy qr-app:8000
}
```

## Development

```bash
cd backend
pip install -r requirements-dev.txt
DATABASE_URL=sqlite+aiosqlite:///./dev.db uvicorn app.main:app --reload
pytest -q          # end-to-end flow tests (SQLite by default, or set DATABASE_URL to Postgres)
```

## Production checklist

- Put it behind HTTPS (Caddy or Nginx + Let's Encrypt). Phones need HTTPS for a good experience, and WebSockets go over `wss://`.
- Set strong `JWT_SECRET`, `DB_PASSWORD` and `SUPERADMIN_PASSWORD`, and set `CREATE_DEMO_TENANT=false`.
- Back up daily with `backup.sh` (database and uploaded pictures).
- Run **one** app worker, because the WebSocket hub is in memory. To scale out, swap `app/realtime.py` for Redis pub/sub.
- New nullable columns are added on startup by `app/migrate.py`. Use Alembic for anything more than that.
- Login, sign-up, ordering and calls are rate limited in memory. Add limits in the reverse proxy for a busy public site.

## Roadmap ideas

Live submission to ETA, refunds, online payment (Paymob / Fawry / InstaPay), kitchen thermal printers, shifts and cash-drawer reconciliation, email verification at sign-up, and a subscription billing page for restaurants.
