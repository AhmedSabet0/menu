"""Fiscal receipts: gapless serials, hash chain, ETA e-receipt structure.

Every closed bill becomes a receipt document in the shape of the Egyptian Tax
Authority e-receipt v1.2 (https://sdk.invoicing.eta.gov.eg/documents/receipt-v1-2/).
Its UUID is the SHA-256 of the serialized document, and the document contains
the UUID of the previous receipt, so editing, deleting or inserting a receipt
later breaks the chain and shows up in verify_chain().

This module only PREPARES the documents. Sending them to ETA additionally needs
each restaurant's own ETA registration: POS credentials, registered item codes.
"""
import hashlib
import json
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Invoice, ItemStatus, TableSession, Tenant

Q5 = Decimal("0.00001")
PAYMENT_CODES = {"cash": "C", "card": "V"}  # sdk.invoicing.eta.gov.eg/codes/payment-methods


# ------------------------------------------------------------ JSON + hashing
class Num(str):
    """A JSON number kept as its exact text (0.0 must stay 0.0 when hashed)."""


def num(value) -> Num:
    text = format(Decimal(value).quantize(Q5, rounding=ROUND_HALF_UP), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Num("0" if text in ("", "-0") else text)


def clean(text: str | None, limit: int) -> str:
    """Quotes, backslashes and control characters are serialized ambiguously, so drop them."""
    out = "".join(c if c.isprintable() else " " for c in (text or "")).replace('"', "'").replace("\\", "/")
    return " ".join(out.split())[:limit]


def dumps(node) -> str:
    if isinstance(node, dict):
        return "{" + ",".join(f"{json.dumps(k)}:{dumps(v)}" for k, v in node.items()) + "}"
    if isinstance(node, list):
        return "[" + ",".join(dumps(v) for v in node) + "]"
    if isinstance(node, Num):
        return str(node)
    return json.dumps(node, ensure_ascii=False)


def loads(text: str) -> dict:
    return json.loads(text, parse_float=Num, parse_int=Num, object_pairs_hook=OrderedDict)


def serialize(node) -> str:
    """ETA serialization: uppercase names, every value quoted, array name repeated per element."""
    if not isinstance(node, dict):
        return f'"{node}"'
    out = []
    for key, value in node.items():
        name = f'"{key.upper()}"'
        out.append(name)
        if isinstance(value, list):
            for element in value:
                out.append(name)
                out.append(serialize(element))
        else:
            out.append(serialize(value))
    return "".join(out)


def document_uuid(doc: dict) -> str:
    blank = {**doc, "header": {**doc["header"], "uuid": ""}}
    return hashlib.sha256(serialize(blank).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ building
def invoice_lines(session: TableSession) -> list[dict]:
    """Billable items grouped by dish + options + price."""
    lines: dict[tuple, dict] = {}
    for order in sorted(session.orders, key=lambda o: o.id):
        for i in order.items:
            if i.status == ItemStatus.CANCELLED:
                continue
            opts = tuple(i.options or [])
            row = lines.setdefault((i.menu_item_id, i.name, opts, i.unit_price), {
                "menu_item_id": i.menu_item_id, "name": i.name, "name_ar": i.name_ar,
                "options": list(opts), "options_ar": i.options_ar or list(opts),
                "unit_price": i.unit_price, "qty": 0, "line_total": Decimal("0")})
            row["qty"] += i.qty
            row["line_total"] += i.unit_price * i.qty
    return list(lines.values())


def build_document(tenant: Tenant, inv: Invoice, lines: list[dict], tax_codes: dict[int, str | None],
                   issued_at: datetime, previous_uuid: str) -> dict:
    vat_rate, service_rate = Decimal(tenant.vat_rate), Decimal(tenant.service_rate)
    divisor = 1 + vat_rate / 100 if tenant.prices_include_vat else Decimal(1)
    discount_share = (Decimal(inv.discount) / Decimal(inv.subtotal)) if inv.subtotal else Decimal(0)
    rin = clean(tenant.tax_id, 30)

    items, totals = [], {"sales": Decimal(0), "discount": Decimal(0), "net": Decimal(0), "total": Decimal(0)}
    taxes: dict[str, Decimal] = {}
    for line in lines:
        gross = Decimal(line["line_total"])
        sale = (gross / divisor).quantize(Q5)
        discount = (sale * discount_share).quantize(Q5)
        net = sale - discount
        # Service follows the invoice: it includes VAT only if prices do and service is taxed
        service_divisor = divisor if tenant.vat_on_service else Decimal(1)
        service = (gross * (1 - discount_share) * service_rate / 100 / service_divisor).quantize(Q5)
        vat = ((net + service if tenant.vat_on_service else net) * vat_rate / 100).quantize(Q5)
        total = net + service + vat

        taxable = []
        if service:
            tax, sub = ("T9", "SC01") if tenant.vat_on_service else ("T17", "SC03")
            taxable.append({"taxType": tax, "amount": num(service), "subType": sub, "rate": num(service_rate)})
            taxes[tax] = taxes.get(tax, Decimal(0)) + service
        if vat_rate:
            taxable.append({"taxType": "T1", "amount": num(vat), "subType": "V009", "rate": num(vat_rate)})
            taxes["T1"] = taxes.get("T1", Decimal(0)) + vat

        code = clean(tax_codes.get(line["menu_item_id"]), 100)
        item = {
            "internalCode": str(line["menu_item_id"]),
            "description": clean(" - ".join([line["name"], *line["options"]]), 500),
            "itemType": "GS1" if code and not code.upper().startswith("EG-") else "EGS",
            "itemCode": code or f"EG-{rin or '0'}-{line['menu_item_id']}",
            "unitType": "EA",
            "quantity": num(line["qty"]),
            "unitPrice": num(sale / line["qty"]),
            "netSale": num(net),
            "totalSale": num(sale),
            "total": num(total),
        }
        if discount:
            item["commercialDiscountData"] = [{"amount": num(discount), "description": "Discount"}]
        if taxable:
            item["taxableItems"] = taxable
        items.append(item)
        for key, value in (("sales", sale), ("discount", discount), ("net", net), ("total", total)):
            totals[key] += value

    doc = {
        "header": {
            "dateTimeIssued": issued_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "receiptNumber": str(inv.serial),
            "uuid": "",
            "previousUUID": previous_uuid,
            "currency": tenant.currency,
        },
        "documentType": {"receiptType": "s", "typeVersion": "1.2"},
        "seller": {
            "rin": rin,
            "companyTradeName": clean(tenant.name, 200),
            "branchCode": clean(tenant.branch_code, 50) or "0",
            "branchAddress": {
                "country": "EG",
                "governate": clean(tenant.governorate, 100),
                "regionCity": clean(tenant.city, 100),
                "street": clean(tenant.street, 200),
                "buildingNumber": clean(tenant.building_no, 100),
            },
            "deviceSerialNumber": clean(tenant.pos_serial, 100) or f"QR-{tenant.id}",
            "activityCode": clean(tenant.activity_code, 10),
        },
        "buyer": {"type": "P"},
        "itemData": items,
        "totalSales": num(totals["sales"]),
        "totalCommercialDiscount": num(totals["discount"]),
        "netAmount": num(totals["net"]),
        "totalAmount": num(totals["total"]),
        "taxTotals": [{"taxType": k, "amount": num(v)} for k, v in taxes.items()],
        "paymentMethod": PAYMENT_CODES.get(inv.payment_method, "O"),
    }
    doc["header"]["uuid"] = document_uuid(doc)
    return doc


async def issue(db: AsyncSession, tenant: Tenant, inv: Invoice, lines: list[dict], tax_codes: dict) -> None:
    """Give the invoice its serial and UUID. The caller already holds the tenant row lock."""
    last = (await db.execute(
        select(Invoice.serial, Invoice.uuid)
        .where(Invoice.tenant_id == tenant.id, Invoice.serial.is_not(None))
        .order_by(Invoice.serial.desc()).limit(1)
    )).first()
    issued_at = datetime.now(timezone.utc).replace(microsecond=0)
    inv.serial = (last.serial if last else 0) + 1
    inv.created_at = issued_at
    inv.previous_uuid = last.uuid if last else ""
    doc = build_document(tenant, inv, lines, tax_codes, issued_at, inv.previous_uuid)
    inv.uuid = doc["header"]["uuid"]
    inv.fiscal_payload = dumps(doc)


# -------------------------------------------------------------- verification
def check_invoice(inv: Invoice, previous_uuid: str) -> str | None:
    """Return a problem code, or None when the stored receipt is intact."""
    try:
        doc = loads(inv.fiscal_payload or "")
    except ValueError:
        return "unreadable"
    if document_uuid(doc) != inv.uuid or doc["header"]["uuid"] != inv.uuid:
        return "content_changed"
    if doc["header"]["previousUUID"] != previous_uuid or inv.previous_uuid != previous_uuid:
        return "chain_broken"
    if doc["header"]["receiptNumber"] != str(inv.serial):
        return "content_changed"
    vat = sum((Decimal(t["amount"]) for t in doc["taxTotals"] if t["taxType"] == "T1"), Decimal(0))
    tolerance = Decimal("0.05")
    if abs(Decimal(doc["totalAmount"]) - inv.total) > tolerance or abs(vat - inv.vat) > tolerance:
        return "amount_changed"
    return None


async def verify_chain(db: AsyncSession, tenant_id: int) -> dict:
    rows = (await db.execute(
        select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.serial.is_not(None)).order_by(Invoice.serial)
    )).scalars().all()
    problems, previous, expected = [], "", 1
    for inv in rows:
        if inv.serial != expected:
            problems.append({"serial": expected, "problem": "missing"})
        problem = check_invoice(inv, previous)
        if problem:
            problems.append({"serial": inv.serial, "problem": problem})
        previous, expected = inv.uuid, inv.serial + 1
    # A deleted receipt at the very end leaves no gap, but its closed bill stays behind
    orphans = (await db.execute(
        select(TableSession.id).outerjoin(Invoice, Invoice.session_id == TableSession.id)
        .where(TableSession.tenant_id == tenant_id, TableSession.status == "closed", Invoice.id.is_(None))
    )).scalars().all()
    problems += [{"serial": None, "problem": "bill_without_receipt", "session_id": sid} for sid in orphans]
    return {"receipts": len(rows), "ok": not problems, "problems": problems[:50]}


def eta_missing(tenant: Tenant) -> list[str]:
    """Seller fields that ETA requires and this restaurant has not filled in yet."""
    missing = []
    if not (tenant.tax_id or "").strip().isdigit() or len(tenant.tax_id.strip()) != 9:
        missing.append("tax_id")
    for field in ("activity_code", "governorate", "city", "street", "building_no", "branch_code", "pos_serial"):
        if not (getattr(tenant, field) or "").strip():
            missing.append(field)
    return missing
