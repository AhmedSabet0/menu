"""Database models.

Multi-tenancy strategy: shared database, every business row carries tenant_id.
All staff queries are filtered by the tenant of the logged-in user.
"""
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_token() -> str:
    return secrets.token_urlsafe(12)


MONEY = Numeric(12, 2)
QTY = Numeric(14, 3)


class Role:
    SUPERADMIN = "superadmin"   # platform owner (you)
    OWNER = "owner"             # restaurant owner
    MANAGER = "manager"
    CASHIER = "cashier"
    WAITER = "waiter"
    KITCHEN = "kitchen"         # chef / kitchen staff
    BAR = "bar"                 # barista
    TAX = "tax_inspector"       # read-only tax portal, belongs to no restaurant
    ALL = [SUPERADMIN, OWNER, MANAGER, CASHIER, WAITER, KITCHEN, BAR, TAX]
    STAFF = [OWNER, MANAGER, CASHIER, WAITER, KITCHEN, BAR]


class Station:
    KITCHEN = "kitchen"
    BAR = "bar"
    ALL = [KITCHEN, BAR]


class ItemStatus:
    PENDING = "pending"
    PREPARING = "preparing"
    READY = "ready"
    SERVED = "served"
    CANCELLED = "cancelled"
    ACTIVE = [PENDING, PREPARING, READY]
    ALL = [PENDING, PREPARING, READY, SERVED, CANCELLED]


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    currency: Mapped[str] = mapped_column(String(8), default="EGP")
    timezone: Mapped[str] = mapped_column(String(40), default="Africa/Cairo")
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("14"))
    service_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("12"))
    vat_on_service: Mapped[bool] = mapped_column(Boolean, default=True)
    address: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(40))
    tax_id: Mapped[str | None] = mapped_column(String(40))
    # {"primary": "#0f3b2a", "accent": "#c9a46a", "bg": "#f6f1e7", "logo_url": ..., "background_url": ...,
    #  "tagline": ..., "instagram": ..., "notes": [...]}
    branding: Mapped[dict | None] = mapped_column(JSON)
    # True: menu prices already contain VAT, so VAT is extracted instead of added on top
    prices_include_vat: Mapped[bool | None] = mapped_column(Boolean, default=False)
    # Registered branch details, required by the ETA e-receipt structure
    governorate: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    street: Mapped[str | None] = mapped_column(String(200))
    building_no: Mapped[str | None] = mapped_column(String(100))
    branch_code: Mapped[str | None] = mapped_column(String(50))
    activity_code: Mapped[str | None] = mapped_column(String(10))
    pos_serial: Mapped[str | None] = mapped_column(String(100))
    # When the owner agreed to show sales data in the tax portal (NULL = not shared)
    tax_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DiningTable(Base):
    __tablename__ = "dining_tables"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    number: Mapped[str] = mapped_column(String(20))
    seats: Mapped[int] = mapped_column(Integer, default=4)
    # Random token in the QR -> customers can't guess other tables' URLs
    token: Mapped[str] = mapped_column(String(40), unique=True, index=True, default=new_token)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Last unanswered call from the customer ("waiter" | "bill")
    call_reason: Mapped[str | None] = mapped_column(String(10))
    call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    name_ar: Mapped[str | None] = mapped_column(String(80))
    note: Mapped[str | None] = mapped_column(String(255))
    note_ar: Mapped[str | None] = mapped_column(String(255))
    image_url: Mapped[str | None] = mapped_column(String(500))
    station: Mapped[str] = mapped_column(String(20), default=Station.KITCHEN)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Deleted from the menu but kept because old bills refer to it
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MenuItem(Base):
    __tablename__ = "menu_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    name_ar: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    description_ar: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list | None] = mapped_column(JSON)  # e.g. ["new", "best", "spicy", "chef", "try"]
    price: Mapped[Decimal] = mapped_column(MONEY)
    # Option groups, e.g.
    # [{"name": "Size", "name_ar": "...", "required": true, "multi": false,
    #   "choices": [{"name": "M", "price": 0}, {"name": "L", "price": 20}]}]
    # choice "price" is added to the base price; optional "min"/"max" limit multi-select counts.
    options: Mapped[list | None] = mapped_column(JSON)
    image_url: Mapped[str | None] = mapped_column(String(500))
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    tax_code: Mapped[str | None] = mapped_column(String(100))  # GS1 / EGS code registered with ETA
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    category: Mapped[Category] = relationship(lazy="joined")
    recipe: Mapped[list["RecipeLine"]] = relationship(
        back_populates="menu_item", cascade="all, delete-orphan", lazy="selectin"
    )


class Ingredient(Base):
    __tablename__ = "ingredients"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20), default="g")
    stock_qty: Mapped[Decimal] = mapped_column(QTY, default=Decimal("0"))
    low_stock_threshold: Mapped[Decimal] = mapped_column(QTY, default=Decimal("0"))
    cost_per_unit: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"))


class RecipeLine(Base):
    """How much of each ingredient one unit of a menu item consumes."""
    __tablename__ = "recipe_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id", ondelete="CASCADE"), index=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredients.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(QTY)

    menu_item: Mapped[MenuItem] = relationship(back_populates="recipe")
    ingredient: Mapped[Ingredient] = relationship(lazy="joined")


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredients.id"), index=True)
    change: Mapped[Decimal] = mapped_column(QTY)
    reason: Mapped[str] = mapped_column(String(20))  # order | cancel | restock | adjust
    ref: Mapped[str | None] = mapped_column(String(60))
    unit_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))  # cost at that moment
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class TableSession(Base):
    """One visit at a table: opened on first order, closed when the cashier settles the bill."""
    __tablename__ = "table_sessions"
    # At most one open session per table, enforced by the database
    __table_args__ = (
        Index(
            "uq_one_open_session_per_table", "table_id", unique=True,
            postgresql_where=text("status = 'open'"), sqlite_where=text("status = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("dining_tables.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    bill_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    guests: Mapped[int | None] = mapped_column(Integer)  # people at the table
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    table: Mapped[DiningTable] = relationship(lazy="joined")
    orders: Mapped[list["Order"]] = relationship(back_populates="session", lazy="selectin")


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("table_sessions.id"), index=True)
    table_id: Mapped[int] = mapped_column(ForeignKey("dining_tables.id"))
    placed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # waiter; NULL = the customer
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    session: Mapped[TableSession] = relationship(back_populates="orders")
    table: Mapped[DiningTable] = relationship(lazy="joined")
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin"
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    menu_item_id: Mapped[int] = mapped_column(ForeignKey("menu_items.id"))
    # Snapshots: changing the menu later must not change old bills
    name: Mapped[str] = mapped_column(String(120))
    unit_price: Mapped[Decimal] = mapped_column(MONEY)  # base + selected options
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    options: Mapped[list | None] = mapped_column(JSON)  # ["L", "Coconut Milk", "Extra Shot"]
    name_ar: Mapped[str | None] = mapped_column(String(120))
    options_ar: Mapped[list | None] = mapped_column(JSON)
    qty: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(String(255))
    station: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12), default=ItemStatus.PENDING, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    order: Mapped[Order] = relationship(back_populates="items")


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (Index("uq_invoice_serial", "tenant_id", "serial", unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("table_sessions.id"), unique=True)
    table_number: Mapped[str] = mapped_column(String(20))
    subtotal: Mapped[Decimal] = mapped_column(MONEY)
    discount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    service: Mapped[Decimal] = mapped_column(MONEY)
    vat: Mapped[Decimal] = mapped_column(MONEY)
    total: Mapped[Decimal] = mapped_column(MONEY)
    cost: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    net_sales: Mapped[Decimal | None] = mapped_column(MONEY)  # after discount, without VAT and service
    guests: Mapped[int | None] = mapped_column(Integer)
    # Fiscal chain: gapless per-restaurant serial, each receipt hashes the previous one.
    # NULL on receipts issued before this module existed.
    serial: Mapped[int | None] = mapped_column(Integer)
    uuid: Mapped[str | None] = mapped_column(String(64), index=True)
    previous_uuid: Mapped[str | None] = mapped_column(String(64))
    fiscal_payload: Mapped[str | None] = mapped_column(Text)
    payment_method: Mapped[str] = mapped_column(String(10))  # cash | card
    cashier_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    session: Mapped[TableSession] = relationship(lazy="joined")


class Expense(Base):
    """Running costs that are not ingredients: rent, salaries, utilities..."""
    __tablename__ = "expenses"
    CATEGORIES = ["rent", "salaries", "utilities", "supplies", "marketing", "maintenance", "taxes", "other"]
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    spent_on: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(String(255))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MenuImport(Base):
    """One AI reading of an uploaded menu. The draft is reviewed before publishing."""
    __tablename__ = "menu_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(12), default="processing")  # processing|ready|failed|published
    pages: Mapped[list | None] = mapped_column(JSON)       # URLs of the page images
    pages_done: Mapped[int] = mapped_column(Integer, default=0)
    draft: Mapped[dict | None] = mapped_column(JSON)
    warnings: Mapped[list | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    """Append-only trail of actions that change what a restaurant reports."""
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(40), index=True)
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
