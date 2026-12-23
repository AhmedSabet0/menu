"""Audit trail helper. The caller commits."""
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog


def log(db: AsyncSession, tenant_id: int | None, user_id: int | None, action: str, **details) -> None:
    clean = {k: (v if isinstance(v, (int, float, bool, list, dict, type(None))) else str(v)) for k, v in details.items()}
    db.add(AuditLog(tenant_id=tenant_id, user_id=user_id, action=action, details=clean or None))
