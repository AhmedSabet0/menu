"""Platform (superadmin) + restaurant settings + staff users."""
import asyncio
import re
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, media, theme
from ..db import get_db
from ..models import Role, Tenant, User
from ..security import MANAGERS, hash_password, require_roles, tenant_staff
from .auth import ser_user

router = APIRouter(prefix="/api", tags=["admin"])


# ------------------------------------------------------------ tenants (platform)
SELLER_FIELDS = ("governorate", "city", "street", "building_no", "branch_code", "activity_code", "pos_serial")


class TenantIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    slug: str = Field(min_length=2, max_length=60)
    owner_name: str
    owner_email: str
    owner_password: str = Field(min_length=6)


class TenantPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    is_active: bool | None = None
    stop_tax_sharing: bool = False


def ser_tenant(t: Tenant) -> dict:
    return {
        "id": t.id, "name": t.name, "slug": t.slug, "currency": t.currency, "timezone": t.timezone,
        "vat_rate": t.vat_rate, "service_rate": t.service_rate, "vat_on_service": t.vat_on_service,
        "address": t.address, "phone": t.phone, "tax_id": t.tax_id, "branding": t.branding or {},
        "prices_include_vat": bool(t.prices_include_vat), "tax_consent_at": t.tax_consent_at,
        **{k: getattr(t, k) for k in SELLER_FIELDS},
        "is_active": t.is_active, "created_at": t.created_at,
    }


async def ensure_email_free(db: AsyncSession, email: str) -> str:
    email = email.strip().lower()
    exists = (await db.execute(select(User.id).where(func.lower(User.email) == email))).first()
    if exists:
        raise HTTPException(409, "Email already used")
    return email


@router.get("/platform/tenants")
async def list_tenants(_=Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Tenant).order_by(Tenant.id))).scalars().all()
    return [ser_tenant(t) for t in rows]


@router.post("/platform/tenants", status_code=201)
async def create_tenant(
    body: TenantIn, _=Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db)
):
    slug = body.slug.strip().lower()
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise HTTPException(422, "Slug: lowercase letters, digits and dashes only")
    if (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).first():
        raise HTTPException(409, "Slug already used")
    email = await ensure_email_free(db, body.owner_email)
    tenant = Tenant(name=body.name, slug=slug)
    db.add(tenant)
    await db.flush()
    db.add(User(tenant_id=tenant.id, email=email, full_name=body.owner_name,
                password_hash=hash_password(body.owner_password), role=Role.OWNER))
    await db.commit()
    return ser_tenant(tenant)


@router.patch("/platform/tenants/{tenant_id}")
async def update_tenant(
    tenant_id: int, body: TenantPatch,
    admin: User = Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db),
):
    tenant = await db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Not found")
    for k, v in body.model_dump(exclude_none=True, exclude={"stop_tax_sharing"}).items():
        setattr(tenant, k, v)
    if body.stop_tax_sharing and tenant.tax_consent_at:
        tenant.tax_consent_at = None
        audit.log(db, tenant.id, admin.id, "tax_sharing_off")
    await db.commit()
    return ser_tenant(tenant)


# ------------------------------------------------------- tax inspectors (platform)
class InspectorIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str
    password: str = Field(min_length=8, max_length=72)


class InspectorPatch(BaseModel):
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=72)


@router.get("/platform/inspectors")
async def list_inspectors(_=Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User).where(User.role == Role.TAX).order_by(User.id))).scalars()
    return [ser_user(u) for u in rows]


@router.post("/platform/inspectors", status_code=201)
async def create_inspector(body: InspectorIn, _=Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db)):
    new = User(email=await ensure_email_free(db, body.email), full_name=body.full_name,
               password_hash=hash_password(body.password), role=Role.TAX)
    db.add(new)
    await db.commit()
    return ser_user(new)


@router.patch("/platform/inspectors/{user_id}")
async def update_inspector(user_id: int, body: InspectorPatch,
                           _=Depends(require_roles(Role.SUPERADMIN)), db: AsyncSession = Depends(get_db)):
    target = await db.get(User, user_id)
    if not target or target.role != Role.TAX:
        raise HTTPException(404, "Not found")
    if body.is_active is not None:
        target.is_active = body.is_active
    if body.password:
        target.password_hash = hash_password(body.password)
    await db.commit()
    return ser_user(target)


# -------------------------------------------------------- restaurant settings
class SettingsPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    currency: str | None = Field(default=None, min_length=3, max_length=8)
    timezone: str | None = None
    prices_include_vat: bool | None = None
    vat_rate: Decimal | None = Field(default=None, ge=0, le=100)
    service_rate: Decimal | None = Field(default=None, ge=0, le=100)
    vat_on_service: bool | None = None
    address: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    tax_id: str | None = Field(default=None, max_length=40)
    governorate: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    street: str | None = Field(default=None, max_length=200)
    building_no: str | None = Field(default=None, max_length=100)
    branch_code: str | None = Field(default=None, max_length=50)
    activity_code: str | None = Field(default=None, max_length=10)
    pos_serial: str | None = Field(default=None, max_length=100)


@router.get("/settings")
async def get_settings(user: User = Depends(tenant_staff()), db: AsyncSession = Depends(get_db)):
    return ser_tenant(await db.get(Tenant, user.tenant_id))


@router.patch("/settings")
async def update_settings(
    body: SettingsPatch, user: User = Depends(tenant_staff(Role.OWNER)), db: AsyncSession = Depends(get_db)
):
    tenant = await db.get(Tenant, user.tenant_id)
    data = body.model_dump(exclude_none=True)
    if "timezone" in data:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(data["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "Unknown timezone")
    watched = ("name", "tax_id", "vat_rate", "service_rate", "vat_on_service", "prices_include_vat", "currency")
    changes = {k: [str(getattr(tenant, k)), str(data[k])] for k in watched
               if k in data and (getattr(tenant, k) or 0) != (data[k] or 0)}
    if changes:
        audit.log(db, tenant.id, user.id, "tax_settings_changed", changes=changes)
    for k, v in data.items():
        setattr(tenant, k, v)
    await db.commit()
    return ser_tenant(tenant)


# ---------------------------------------------------------------- menu design
class ColorsIn(BaseModel):
    bg: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    primary: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    accent: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class DesignIn(BaseModel):
    colors: ColorsIn | None = None
    font: Literal["modern", "elegant", "script"] | None = None
    tagline: str | None = Field(default=None, max_length=80)
    price_note: str | None = Field(default=None, max_length=160)
    price_note_ar: str | None = Field(default=None, max_length=160)
    instagram: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9._]*$")
    hide_name: bool | None = None
    remove_logo: bool = False
    remove_cover: bool = False


@router.post("/design/preview")
async def preview_design(body: ColorsIn, _: User = Depends(tenant_staff(*MANAGERS))):
    return theme.derive(body.bg, body.primary, body.accent)


@router.patch("/design")
async def save_design(body: DesignIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    tenant = await db.get(Tenant, user.tenant_id)
    b = dict(tenant.branding or {})
    if body.colors:
        b |= theme.derive(body.colors.bg, body.colors.primary, body.colors.accent)
    if body.font:
        b["heading_font"] = theme.FONTS[body.font]
    for k in ("tagline", "price_note", "price_note_ar", "instagram", "hide_name"):
        if getattr(body, k) is not None:
            b[k] = getattr(body, k)
    if body.remove_logo:
        for k in ("logo_url", "logo_wide_url", "logo_height"):
            b.pop(k, None)
        b["hide_name"] = False
    if body.remove_cover:
        b.pop("background_url", None)
        b.pop("hero_overlay", None)
    tenant.branding = b
    await db.commit()
    return ser_tenant(tenant)


@router.post("/uploads", status_code=201)
async def upload_picture(kind: Literal["logo", "cover", "item"], file: UploadFile = File(...),
                         user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    """Logo and cover are applied to the menu right away; an item photo returns its URL."""
    data = await file.read(media.MAX_BYTES + 1)
    if len(data) > media.MAX_BYTES:
        raise HTTPException(413, "The picture is too large (12 MB at most).")
    img = await asyncio.to_thread(media.open_image, data)
    side = {"logo": 700, "cover": 1600, "item": 900}[kind]
    url = await asyncio.to_thread(media.save, img, user.tenant_id, kind, side)
    if kind != "item":
        tenant = await db.get(Tenant, user.tenant_id)
        b = dict(tenant.branding or {})
        if kind == "logo":
            b.pop("logo_wide_url", None)
            wide = img.width > img.height * 1.8
            b |= {"logo_url": url, "logo_height": "56px" if wide else "96px"}
        else:
            b |= {"background_url": url, "hero_overlay": True}
        tenant.branding = b
        await db.commit()
    return {"url": url}


# ----------------------------------------------------------------- staff users
STAFF_ROLES = Role.STAFF


class UserIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(max_length=255, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")
    password: str = Field(min_length=6, max_length=72)
    role: str


class UserPatch(BaseModel):
    full_name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=6)


def check_role_assignable(actor: User, role: str) -> None:
    if role not in STAFF_ROLES:
        raise HTTPException(422, f"Role must be one of {STAFF_ROLES}")
    if role == Role.OWNER and actor.role != Role.OWNER:
        raise HTTPException(403, "Only the owner can create owners")


@router.get("/users")
async def list_users(user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User).where(User.tenant_id == user.tenant_id).order_by(User.id))).scalars()
    return [ser_user(u) for u in rows]


@router.post("/users", status_code=201)
async def create_user(body: UserIn, user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db)):
    check_role_assignable(user, body.role)
    email = await ensure_email_free(db, body.email)
    new = User(tenant_id=user.tenant_id, email=email, full_name=body.full_name,
               password_hash=hash_password(body.password), role=body.role)
    db.add(new)
    await db.commit()
    return ser_user(new)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: int, body: UserPatch,
    user: User = Depends(tenant_staff(*MANAGERS)), db: AsyncSession = Depends(get_db),
):
    target = await db.get(User, user_id)
    if not target or target.tenant_id != user.tenant_id:
        raise HTTPException(404, "Not found")
    if target.role == Role.OWNER and user.role != Role.OWNER:
        raise HTTPException(403, "Only the owner can edit owners")
    if body.role:
        check_role_assignable(user, body.role)
    if target.id == user.id and (body.is_active is False or (body.role and body.role != user.role)):
        raise HTTPException(409, "You can't disable or demote yourself")
    data = body.model_dump(exclude_none=True)
    if "password" in data:
        target.password_hash = hash_password(data.pop("password"))
    for k, v in data.items():
        setattr(target, k, v)
    await db.commit()
    return ser_user(target)
