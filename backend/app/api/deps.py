from typing import Optional
import hashlib
import time
import threading
from datetime import datetime, timezone
from fastapi import Depends, HTTPException, status, Header, Request, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import bind_tenant, get_db
from app.core.security import decode_access_token, password_fingerprint
from app.core.rbac import Permission, has_permission
from app.models.user import User, ApiKey
from app.models.tenant import Tenant

bearer_scheme = HTTPBearer(auto_error=False)

STREAM_SCOPE = "sse_stream"
STREAM_TOKEN_SECONDS = 60


class AuthenticatedActor:
    def __init__(
        self,
        id: str,
        tenant_id: str,
        role: str,
        email: Optional[str] = None,
        is_api_client: bool = False
    ):
        self.id = id
        self.tenant_id = tenant_id
        self.role = role
        self.email = email
        self.is_api_client = is_api_client


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _require_active_tenant(db: AsyncSession, tenant_id: str) -> None:
    tenant = await db.get(Tenant, tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant inactive or suspended")


async def _actor_from_api_key(db: AsyncSession, key: Optional[ApiKey]) -> AuthenticatedActor:
    if not key or not key.is_active:
        raise _unauthorized("Invalid or expired API key")
    if key.expires_at:
        exp = key.expires_at if key.expires_at.tzinfo else key.expires_at.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise _unauthorized("Invalid or expired API key")
    await _require_active_tenant(db, key.tenant_id)
    await bind_tenant(db, key.tenant_id)
    return AuthenticatedActor(
        id=key.id,
        tenant_id=key.tenant_id,
        role=key.role,
        email=f"apikey:{key.prefix}",
        is_api_client=True,
    )


async def _actor_from_user(db: AsyncSession, user_id: str, tenant_id: str, fingerprint: Optional[str]) -> AuthenticatedActor:
    stmt = select(User).where(User.id == user_id, User.tenant_id == tenant_id, User.is_active == True)
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise _unauthorized("User not found or deactivated")
    if fingerprint != password_fingerprint(user.hashed_password):
        raise _unauthorized("Session is no longer valid")
    await _require_active_tenant(db, tenant_id)
    await bind_tenant(db, tenant_id)
    return AuthenticatedActor(id=user.id, tenant_id=user.tenant_id, role=user.role, email=user.email)


def _decode(token: str) -> dict:
    try:
        payload = decode_access_token(token)
    except Exception:
        raise _unauthorized("Could not validate credentials")
    if not payload.get("sub") or not payload.get("tenant_id"):
        raise _unauthorized("Invalid token claims")
    return payload


async def get_current_actor(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    db: AsyncSession = Depends(get_db)
) -> AuthenticatedActor:
    """Authenticates a user (session JWT) or an external client (X-API-Key) and sets the tenant context."""
    if x_api_key:
        key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()
        stmt = select(ApiKey).where(ApiKey.key_hash == key_hash)
        return await _actor_from_api_key(db, (await db.execute(stmt)).scalar_one_or_none())

    if not credentials:
        raise _unauthorized("Missing authentication credentials (Bearer token or X-API-Key required)")

    payload = _decode(credentials.credentials)
    # Scoped tokens (e.g. SSE) travel in URLs and must never work as a session
    if payload.get("scope"):
        raise _unauthorized("This token cannot be used for API access")
    return await _actor_from_user(db, payload["sub"], payload["tenant_id"], payload.get("pwd"))


_used_stream_tokens: dict = {}
_used_lock = threading.Lock()


def _consume_stream_token(jti: str) -> bool:
    """Returns True the first time a token id is seen, False afterwards."""
    try:
        from app.worker.queue import get_redis_client
        client = get_redis_client()
        if client:
            return bool(client.set(f"stream-token:{jti}", "1", nx=True, ex=STREAM_TOKEN_SECONDS * 2))
    except Exception:
        pass
    now = time.time()
    with _used_lock:
        for old in [k for k, exp in _used_stream_tokens.items() if exp < now]:
            del _used_stream_tokens[old]
        if jti in _used_stream_tokens:
            return False
        _used_stream_tokens[jti] = now + STREAM_TOKEN_SECONDS * 2
        return True


async def get_stream_actor(
    token: Optional[str] = Query(None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    # Function scope: the session is returned to the pool before the (long) stream starts
    db: AsyncSession = Depends(get_db, scope="function")
) -> AuthenticatedActor:
    """Accepts a session Bearer header, or a single-use 60-second ?token= from POST /auth/stream-token."""
    if credentials:
        payload = _decode(credentials.credentials)
        if payload.get("scope"):
            raise _unauthorized("Stream tokens must be passed as a query parameter")
        return await _actor_from_user(db, payload["sub"], payload["tenant_id"], payload.get("pwd"))

    if not token:
        raise _unauthorized("Missing stream token or Authorization header")
    payload = _decode(token)
    if payload.get("scope") != STREAM_SCOPE or not payload.get("jti"):
        raise _unauthorized("Query parameter tokens must be issued via /auth/stream-token")
    if not _consume_stream_token(payload["jti"]):
        raise _unauthorized("Stream token already used")

    if payload.get("kind") == "api_key":
        key = await db.get(ApiKey, payload["sub"])
        if key and key.tenant_id != payload["tenant_id"]:
            key = None
        return await _actor_from_api_key(db, key)
    return await _actor_from_user(db, payload["sub"], payload["tenant_id"], payload.get("pwd"))


def _check(actor: AuthenticatedActor, permission: Permission) -> AuthenticatedActor:
    if not has_permission(actor.role, permission):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Role '{actor.role}' lacks permission '{permission.value}'"
        )
    return actor


def require_permission(permission: Permission):
    """Dependency factory checking if the authenticated actor has the required RBAC permission."""
    async def permission_checker(actor: AuthenticatedActor = Depends(get_current_actor)) -> AuthenticatedActor:
        return _check(actor, permission)
    return permission_checker


def require_stream_permission(permission: Permission):
    """Dependency factory checking if the SSE stream actor has the required RBAC permission."""
    async def permission_checker(actor: AuthenticatedActor = Depends(get_stream_actor)) -> AuthenticatedActor:
        return _check(actor, permission)
    return permission_checker
