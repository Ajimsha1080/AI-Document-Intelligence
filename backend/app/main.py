from contextlib import asynccontextmanager
import asyncio
import json
import uuid
from fastapi import Depends, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.api.deps import AuthenticatedActor, require_permission
from app.api.v1.router import api_router
from app.core.rbac import Permission
from app.core.config import settings
from app.services.model_engine.factory import get_model_provider
import logging
import re
import sys

# Configure Sovereign Audit & Compliance Logger
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] [UAE-REGION:%(region)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)

logger = logging.getLogger("uae_compliance")

class RegionLogFilter(logging.Filter):
    def filter(self, record):
        record.region = settings.CURRENT_REGION
        return True

for handler in logging.root.handlers:
    handler.addFilter(RegionLogFilter())


class TokenRedactFilter(logging.Filter):
    """Keeps credentials passed in a URL (the live-updates stream token) out of the access log."""
    PATTERN = re.compile(r"((?:token|api_key|access_token)=)[^&\s]+", re.IGNORECASE)

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(self.PATTERN.sub(r"\1[redacted]", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(TokenRedactFilter())

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Enforce strict startup checks
    logger.info("Initializing UAE Document Intelligence Sovereign Gateway...")
    logger.info(f"Compliance Region: {settings.CURRENT_REGION}")
    logger.info(f"Strict Local Only Boundary: {settings.STRICT_LOCAL_ONLY}")
    logger.info(f"CORS Allowed Origins: {settings.ALLOWED_ORIGINS}")
    
    # Audit local OCR readiness
    from app.services.model_engine.local_ocr_adapter import LocalOCRAdapter
    ocr_info = LocalOCRAdapter.get_ocr_info()
    loaded_langs = ocr_info.get("ocr_languages", [])
    logger.info(f"Local OCR Engine: {ocr_info.get('ocr_engine')} | Loaded Languages: {loaded_langs}")
    
    if "ara" not in loaded_langs:
        logger.warning(
            "HONESTY COMPLIANCE WARNING: Arabic OCR language pack ('ara') is missing from the host! "
            "Arabic document extraction will fail or report null fields until tesseract-ocr-ara is installed."
        )

    if settings.ENVIRONMENT.lower() == "production" and not {"ara", "eng"} <= set(loaded_langs):
        raise RuntimeError("Refusing to start in production: Tesseract with 'ara' and 'eng' is required.")

    if settings.DEMO_MODE and settings.ENVIRONMENT.lower() != "production":
        logger.warning("DEMO_MODE is on: anyone who can reach this server gets admin access to the demo workspace.")

    # Local SQLite convenience: production databases are managed by Alembic only
    if settings.DATABASE_URL.startswith("sqlite") and settings.ENVIRONMENT.lower() != "production":
        import app.models  # noqa: F401
        from app.core.database import Base, engine
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    # Run idempotent seed if enabled (never in production)
    from app.core.seed import run_seed_if_enabled
    try:
        await run_seed_if_enabled()
    except Exception as e:
        logger.error(f"Startup seeding error: {e}")

    # Load the language model in the background so the first question is not slow
    from app.services.rag.rag_service import rag_service
    warm_up_task = asyncio.create_task(rag_service.generator.warm_up()) if hasattr(rag_service.generator, "warm_up") else None

    # Start redis.asyncio subscriber on "tenant:*:events" feeding event_bus SSE queues
    redis_listener_task = None
    try:
        import redis.asyncio as aioredis
        from app.services.event_bus import event_bus

        async def listen_redis_events():
            r = None
            try:
                r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
                pubsub = r.pubsub()
                await pubsub.psubscribe("tenant:*:events")
                logger.info("Connected redis.asyncio subscriber to 'tenant:*:events'")
                async for message in pubsub.listen():
                    if message and message.get("type") in ("pmessage", "message"):
                        raw_data = message.get("data")
                        if isinstance(raw_data, str):
                            try:
                                event_payload = json.loads(raw_data)
                                await event_bus.feed_external_event(event_payload)
                            except Exception as pe:
                                logger.debug(f"Failed to parse redis event json: {pe}")
            except asyncio.CancelledError:
                pass
            except Exception as re:
                logger.warning(f"Redis event subscriber encountered error: {re}")
            finally:
                if r:
                    try:
                        await r.aclose()
                    except Exception:
                        pass

        redis_listener_task = asyncio.create_task(listen_redis_events())
    except Exception as exc:
        logger.warning(f"Could not initialize Redis event subscriber: {exc}")

    yield

    if warm_up_task:
        warm_up_task.cancel()

    if redis_listener_task and not redis_listener_task.done():
        redis_listener_task.cancel()
        try:
            await redis_listener_task
        except (asyncio.CancelledError, Exception):
            pass

    logger.info("Shutting down UAE Sovereign Gateway safely.")

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Multi-Tenant Document Intelligence SaaS compliant with UAE PDPL Federal Decree-Law No. 45/2021",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.ENVIRONMENT.lower() == "production" else "/docs",
    redoc_url=None if settings.ENVIRONMENT.lower() == "production" else "/redoc",
    openapi_url=None if settings.ENVIRONMENT.lower() == "production" else "/openapi.json",
)

# CORS Middleware with strict origin validation
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

_cached_backend_name = None

def get_cached_backend_name() -> str:
    global _cached_backend_name
    if _cached_backend_name is None:
        try:
            provider = get_model_provider()
            _cached_backend_name = getattr(provider, "backend_name", settings.MODEL_PROVIDER_BACKEND)
        except Exception:
            _cached_backend_name = "unavailable"
    return _cached_backend_name

@app.middleware("http")
async def uae_compliance_headers_middleware(request: Request, call_next):
    """Enforces sovereign data processing headers on all requests and responses."""
    actual_backend = get_cached_backend_name()
    response = await call_next(request)
    response.headers["X-Data-Sovereignty-Region"] = settings.CURRENT_REGION
    response.headers["X-Compliance-PDPL"] = "UAE-Federal-Law-45-2021"
    response.headers["X-Model-Provider-Mode"] = actual_backend
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """
    Catches all unhandled exceptions and guarantees CORS headers are preserved.
    Prevents browser CORS errors from masking underlying backend exceptions.
    """
    # Details stay in the server log: exception text can contain SQL parameters and paths
    error_id = uuid.uuid4().hex[:12]
    logger.error(f"Unhandled exception {error_id} during {request.method} {request.url.path}", exc_info=exc)
    origin = request.headers.get("origin")
    response = JSONResponse(
        status_code=500,
        content={"detail": f"Internal server error (reference {error_id})"}
    )
    if origin and origin in settings.ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "*"
    return response

app.include_router(api_router, prefix=settings.API_V1_STR)

async def _service_status() -> dict:
    from sqlalchemy import text
    from app.core.database import AsyncSessionLocal
    from app.worker.queue import get_redis_client
    from app.services.storage_service import storage_service

    async def database() -> str:
        try:
            async with AsyncSessionLocal() as session:
                await session.execute(text("SELECT 1"))
            return "healthy"
        except Exception as e:
            logger.error(f"Health check DB failed: {type(e).__name__}")
            return "unhealthy"

    def redis_state() -> str:
        try:
            client = get_redis_client()
            if client is None:
                return "unavailable"
            client.ping()
            return "healthy"
        except Exception as e:
            logger.error(f"Health check Redis failed: {type(e).__name__}")
            return "unhealthy"

    def storage_state() -> str:
        try:
            storage_service.check()
            return "healthy"
        except Exception as e:
            logger.error(f"Health check storage failed: {type(e).__name__}")
            return "unhealthy"

    states = {
        "database": await database(),
        "redis": await run_in_threadpool(redis_state),
        "storage": await run_in_threadpool(storage_state),
    }
    # Without Redis, development runs jobs in a local thread; production cannot process at all
    redis_ok = states["redis"] == "healthy" or (
        states["redis"] == "unavailable" and settings.ENVIRONMENT.lower() != "production"
    )
    healthy = states["database"] == "healthy" and states["storage"] == "healthy" and redis_ok
    return {"status": "healthy" if healthy else "degraded", **states}


@app.get("/health", tags=["Health & Compliance"])
async def health_check(response: Response):
    """Public liveness check. Configuration details are at /api/v1/system/status (admins)."""
    result = await _service_status()
    if result["database"] != "healthy":
        response.status_code = 503
    return result


@app.get(f"{settings.API_V1_STR}/system/status", tags=["Health & Compliance"])
async def system_status(actor: AuthenticatedActor = Depends(require_permission(Permission.TENANT_MANAGE))):
    """What is actually running: OCR engine and languages, embedding model, language model."""
    from app.services.model_engine.local_ocr_adapter import LocalOCRAdapter
    from app.services.rag.providers import get_default_embedding_provider, get_loaded_models
    from app.services.rag.rag_service import rag_service

    ocr = await run_in_threadpool(LocalOCRAdapter.get_ocr_info)
    embedder = get_default_embedding_provider()
    loaded = get_loaded_models()
    llm = await rag_service.generator.resolve_model()
    return {
        **await _service_status(),
        "environment": settings.ENVIRONMENT,
        "demo_mode": settings.DEMO_MODE,
        "region": settings.CURRENT_REGION,
        "strict_local_only": settings.STRICT_LOCAL_ONLY,
        "model_backend": get_cached_backend_name(),
        "ocr_engine": ocr.get("ocr_engine", "none"),
        "ocr_languages": ocr.get("ocr_languages", []),
        "rag_embedding_engine": loaded[0] if loaded else f"keyword hashing/{embedder.dim}dim",
        "rag_generator": f"{getattr(rag_service.generator, 'kind', 'local_ollama')}/{llm}" if llm else "offline (extractive)",
        "llm_host_blocked": rag_service.generator.blocked,
    }
