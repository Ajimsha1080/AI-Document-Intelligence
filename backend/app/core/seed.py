import logging
import secrets
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import LEAKED_ADMIN_PASSWORD, settings
from app.core.database import AsyncSessionLocal
from app.core.security import hash_password, verify_password
from app.models.tenant import Tenant
from app.models.user import User

logger = logging.getLogger("uae_compliance")

async def seed_defaults(db: AsyncSession) -> dict:
    """
    Idempotently seeds default tenant, admin, and the 3 document types.
    Strictly refuses to run in production.
    """
    if settings.ENVIRONMENT.lower() == "production":
        logger.warning("SEED_DEFAULTS skipped: refusing to seed default accounts in production environment.")
        return {"seeded": False, "reason": "production"}

    # 1. Tenant
    tenant_id = settings.DEFAULT_TENANT_ID
    tenant_res = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = tenant_res.scalar_one_or_none()
    if not tenant:
        tenant = Tenant(
            id=tenant_id,
            name=settings.DEFAULT_TENANT_NAME,
            slug="default-tenant",
            tier="enterprise",
            retention_days=365,
            pii_masking_default=True,
            is_active=True
        )
        db.add(tenant)
        await db.flush()
        logger.info(f"Seeded default tenant: {tenant.name} ({tenant.id})")

    # 2. Admin User
    admin_email = settings.DEFAULT_ADMIN_EMAIL.strip().lower()
    user_res = await db.execute(select(User).where(User.email == admin_email))
    admin_user = user_res.scalar_one_or_none()
    if not admin_user:
        admin_user = User(
            tenant_id=tenant.id,
            email=admin_email,
            hashed_password=hash_password(settings.DEFAULT_ADMIN_PASSWORD or secrets.token_urlsafe(32)),
            full_name="Demo Admin",
            role="admin",
            is_active=True
        )
        db.add(admin_user)
        await db.flush()
        logger.info("Seeded default admin user")
    elif verify_password(LEAKED_ADMIN_PASSWORD, admin_user.hashed_password):
        # Earlier revisions shipped this password in the browser bundle; make it useless.
        admin_user.hashed_password = hash_password(settings.DEFAULT_ADMIN_PASSWORD or secrets.token_urlsafe(32))
        logger.warning("Rotated the publicly known default admin password")

    # 3. Standard document types
    from app.services.document_type_service import ensure_default_document_types
    await ensure_default_document_types(db, tenant.id)

    await db.commit()
    return {"seeded": True, "tenant_id": tenant.id, "admin_email": admin_email}


async def run_seed_if_enabled():
    """Seeds on startup when demo mode or SEED_DEFAULTS is on, never in production."""
    if settings.ENVIRONMENT.lower() == "production":
        return
    if settings.SEED_DEFAULTS or settings.DEMO_MODE:
        async with AsyncSessionLocal() as session:
            await seed_defaults(session)
