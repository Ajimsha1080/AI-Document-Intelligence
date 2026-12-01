import uuid
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.security import verify_password, create_access_token, password_fingerprint
from app.core.config import settings
from app.core.rate_limit import login_rate_limiter
from app.models.user import User, ApiKey
from app.models.tenant import Tenant
from app.schemas.auth import LoginRequest, Token
from app.services.audit_service import log_audit_event
from app.api.deps import get_current_actor, AuthenticatedActor, STREAM_SCOPE, STREAM_TOKEN_SECONDS

router = APIRouter(prefix="/auth", tags=["Authentication"])

DUMMY_BCRYPT_HASH = "$2b$12$e80yqVbV5.9yG6m.Ew17u.1oD7XlT7bFq5K6fDq6c8r6w9fG5d5qK"


def demo_enabled() -> bool:
    return settings.DEMO_MODE and settings.ENVIRONMENT.lower() != "production"


def _issue_token(user: User) -> Token:
    token = create_access_token(
        subject=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        extra_claims={"pwd": password_fingerprint(user.hashed_password)},
    )
    return Token(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user_id=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        full_name=user.full_name,
    )


async def _audit_login(db: AsyncSession, request: Request, user: User, action: str, details: dict | None = None) -> None:
    await log_audit_event(
        db=db,
        tenant_id=user.tenant_id,
        actor_id=user.id,
        actor_email=user.email,
        actor_role=user.role,
        action=action,
        entity_type="user",
        entity_id=user.id,
        ip_address=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent", "unknown"),
        details=details,
    )
    await db.commit()


@router.get("/config")
async def get_auth_config():
    """Tells the UI whether the passwordless demo workspace is available."""
    return {"demo_mode": demo_enabled()}


@router.post("/demo-login", response_model=Token)
async def demo_login(request: Request, db: AsyncSession = Depends(get_db)):
    """Opens a session in the demo workspace. Needs no credentials; does not exist in production."""
    if not demo_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demo mode is disabled")

    stmt = select(User).where(
        User.email == settings.DEFAULT_ADMIN_EMAIL.strip().lower(),
        User.tenant_id == settings.DEFAULT_TENANT_ID,
        User.is_active == True,
    )
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        from app.core.seed import seed_defaults
        await seed_defaults(db)
        user = (await db.execute(stmt)).scalar_one_or_none()
    tenant = await db.get(Tenant, settings.DEFAULT_TENANT_ID)
    if not user or not tenant or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Demo workspace is unavailable")

    await _audit_login(db, request, user, "AUTH_DEMO_LOGIN")
    return _issue_token(user)


@router.post("/login", response_model=Token)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    clean_email = payload.email.strip().lower()

    login_rate_limiter.check_lockout(client_ip, clean_email)

    stmt = select(User).where(User.email == clean_email, User.is_active == True)
    user = (await db.execute(stmt)).scalar_one_or_none()

    # Always run bcrypt (off the event loop) so unknown emails take as long as known ones
    matches = await run_in_threadpool(
        verify_password, payload.password, user.hashed_password if user else DUMMY_BCRYPT_HASH
    )

    if not user or not matches:
        newly_locked = login_rate_limiter.record_failure(client_ip, clean_email)
        # Do not pollute another tenant's audit trail if the user is unknown
        if user:
            await _audit_login(
                db, request, user,
                "AUTH_LOGIN_LOCKED_OUT" if newly_locked else "AUTH_LOGIN_FAILED",
                {
                    "reason": "invalid_credentials",
                    "locked_out": newly_locked,
                    "lockout_minutes": settings.LOGIN_LOCKOUT_MINUTES if newly_locked else 0,
                },
            )
        if newly_locked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed login attempts. Try again in {settings.LOGIN_LOCKOUT_MINUTES} minutes.",
                headers={"Retry-After": str(settings.LOGIN_LOCKOUT_MINUTES * 60)}
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    tenant = await db.get(Tenant, user.tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant account is disabled")

    login_rate_limiter.record_success(client_ip, clean_email)
    await _audit_login(db, request, user, "AUTH_LOGIN_SUCCESS")
    return _issue_token(user)


@router.post("/stream-token")
async def get_stream_token(
    actor: AuthenticatedActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
):
    """Issues a 60-second, single-use token for SSE, so session tokens never appear in URLs."""
    claims = {"jti": uuid.uuid4().hex, "kind": "api_key" if actor.is_api_client else "user"}
    if not actor.is_api_client:
        user = await db.get(User, actor.id)
        claims["pwd"] = password_fingerprint(user.hashed_password)
    token = create_access_token(
        subject=actor.id,
        tenant_id=actor.tenant_id,
        role=actor.role,
        expires_delta=timedelta(seconds=STREAM_TOKEN_SECONDS),
        scope=STREAM_SCOPE,
        extra_claims=claims,
    )
    return {"stream_token": token, "expires_in": STREAM_TOKEN_SECONDS}


@router.get("/me")
async def get_me(
    actor: AuthenticatedActor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db)
):
    tenant = await db.get(Tenant, actor.tenant_id)
    user = None
    key = None
    if actor.is_api_client:
        key = await db.get(ApiKey, actor.id)
    else:
        user = await db.get(User, actor.id)
    return {
        "id": actor.id,
        "email": actor.email,
        "role": actor.role,
        "is_api_client": actor.is_api_client,
        "demo_mode": demo_enabled(),
        "tenant_id": actor.tenant_id,
        "tenant": {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "tier": tenant.tier,
            "retention_days": tenant.retention_days,
            "pii_masking_default": tenant.pii_masking_default
        } if tenant else None,
        "full_name": user.full_name if user else (key.name if key else "API Client")
    }
