import re
import secrets
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, ratelimit
from ..config import settings
from ..db import get_db
from ..models import DiningTable, Role, Tenant, User, utcnow
from ..security import create_token, current_user, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


def ser_user(u: User, tenant: Tenant | None = None) -> dict:
    return {
        "id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role,
        "tenant_id": u.tenant_id, "is_active": u.is_active,
        "tenant_name": tenant.name if tenant else None,
        "currency": tenant.currency if tenant else None,
    }


@router.post("/login")
async def login(body: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = ratelimit.client_ip(request)
    keys = {f"login:{ip}:{body.email.strip().lower()}": 10, f"login:{ip}": 60}
    for key, limit in keys.items():
        ratelimit.ensure(key, limit, 900)
    user = (
        await db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower()))
    ).scalar_one_or_none()
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        for key in keys:
            ratelimit.hit(key)
        raise HTTPException(401, "Wrong email or password")
    tenant = await db.get(Tenant, user.tenant_id) if user.tenant_id else None
    if tenant and not tenant.is_active:
        raise HTTPException(403, "Restaurant account is suspended")
    return {"access_token": create_token(user), "user": ser_user(user, tenant)}


@router.get("/me")
async def me(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    tenant = await db.get(Tenant, user.tenant_id) if user.tenant_id else None
    return ser_user(user, tenant)


# ----------------------------------------------------------- owner self-signup
class SignupIn(BaseModel):
    restaurant_name: str = Field(min_length=2, max_length=120)
    owner_name: str = Field(min_length=2, max_length=120)
    email: str = Field(max_length=255, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$")
    password: str = Field(min_length=8, max_length=72)
    phone: str | None = Field(default=None, max_length=40)
    tax_id: str | None = Field(default=None, max_length=40)
    tables: int = Field(default=10, ge=1, le=100)
    share_with_tax: bool

    @field_validator("share_with_tax")
    @classmethod
    def must_agree(cls, v):
        if not v:
            raise ValueError("You need to agree to share sales data with the tax portal")
        return v


@router.get("/signup-status")
async def signup_status():
    return {"allowed": settings.allow_signup, "ai_menu": bool(settings.openrouter_api_key)}


async def free_slug(db: AsyncSession, name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:40] or "restaurant"
    slug = base
    while (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).first():
        slug = f"{base}-{secrets.token_hex(2)}"
    return slug


@router.post("/signup", status_code=201)
async def signup(body: SignupIn, request: Request, db: AsyncSession = Depends(get_db)):
    if not settings.allow_signup:
        raise HTTPException(403, "Sign-up is closed. Contact the platform admin.")
    ratelimit.check(f"signup:{ratelimit.client_ip(request)}", 5, 3600)
    email = body.email.strip().lower()
    if (await db.execute(select(User.id).where(func.lower(User.email) == email))).first():
        raise HTTPException(409, "Email already used")
    tenant = Tenant(name=body.restaurant_name.strip(), slug=await free_slug(db, body.restaurant_name),
                    phone=body.phone or None, tax_id=(body.tax_id or "").strip() or None, tax_consent_at=utcnow(),
                    # Until the owner sets them, guests pay exactly the menu prices
                    vat_rate=0, service_rate=0)
    db.add(tenant)
    await db.flush()
    owner = User(tenant_id=tenant.id, email=email, full_name=body.owner_name.strip(),
                 password_hash=hash_password(body.password), role=Role.OWNER)
    db.add(owner)
    db.add_all(DiningTable(tenant_id=tenant.id, number=str(n)) for n in range(1, body.tables + 1))
    await db.flush()
    audit.log(db, tenant.id, owner.id, "tax_sharing_on")
    await db.commit()
    return {"access_token": create_token(owner), "user": ser_user(owner, tenant)}


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=8, max_length=72)


@router.post("/password")
async def change_password(body: PasswordIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ratelimit.check(f"password:{user.id}", 10, 900)
    if not verify_password(body.current, user.password_hash):
        raise HTTPException(403, "The current password is wrong")
    user.password_hash = hash_password(body.new)
    await db.commit()
    return {"ok": True}
