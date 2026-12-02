"""Isolates tests from the developer's database, Redis, Ollama and environment."""
import os
import sys
import tempfile

_tmp = tempfile.mkdtemp(prefix="docsmvp-tests-")
os.environ.update({
    "ENVIRONMENT": "development",
    "DEMO_MODE": "true",
    "SECRET_KEY": "t" * 48,
    "DATABASE_URL": "sqlite+aiosqlite:///" + os.path.join(_tmp, "unused.db").replace("\\", "/"),
    "LOCAL_STORAGE_DIR": os.path.join(_tmp, "storage"),
    "REDIS_URL": "redis://127.0.0.1:1/0",
    "OLLAMA_HOST": "http://127.0.0.1:1",
    # backend/.env may enable a hosted model: tests must never send anything to it
    "LLM_PROVIDER": "ollama",
    "LLM_BASE_URL": "",
    "LLM_API_KEY": "",
    "GROQ_API_KEY": "",
    "LLM_ALLOWED_HOSTS": "",
})
os.environ["FASTEMBED_CACHE_DIR"] = ""
for name in ("S3_ENDPOINT_URL", "DEFAULT_ADMIN_PASSWORD"):
    os.environ.pop(name, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.rate_limit import login_rate_limiter
from app.core.seed import seed_defaults
from app.main import app
from app.worker import queue as worker_queue


@pytest_asyncio.fixture
async def test_client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", None)
    monkeypatch.setattr(settings, "PLATFORM_ADMIN_API_KEY", "p" * 24)
    # Tests run the pipeline explicitly
    monkeypatch.setattr(worker_queue, "enqueue_document_job", lambda *a, **k: "test-job")
    login_rate_limiter.reset()

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    Session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with Session() as session:
        await seed_defaults(session)

    async def override_get_db():
        async with Session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, Session
    app.dependency_overrides.clear()
    await engine.dispose()


class Api:
    """Small helper around the test client."""

    def __init__(self, client, session):
        self.client, self.Session = client, session
        self.admin: dict = {}

    async def demo(self) -> dict:
        r = await self.client.post("/api/v1/auth/demo-login")
        assert r.status_code == 200, r.text
        self.admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
        return self.admin

    async def login(self, email: str, password: str) -> dict:
        r = await self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    async def user(self, role: str) -> dict:
        email = f"{role}@example.ae"
        r = await self.client.post(
            "/api/v1/users/", headers=self.admin,
            json={"email": email, "password": "Password123!", "full_name": role.title(), "role": role},
        )
        assert r.status_code == 200, r.text
        return await self.login(email, "Password123!")

    async def tenant(self, slug: str) -> dict:
        r = await self.client.post(
            "/api/v1/tenants/onboard", headers={"X-Platform-Admin-Key": "p" * 24},
            json={"payload": {"name": slug.title(), "slug": slug},
                  "admin_user": {"email": f"a@{slug}.ae", "password": "Password123!", "full_name": "Admin"}},
        )
        assert r.status_code == 200, r.text
        return await self.login(f"a@{slug}.ae", "Password123!")

    async def upload(self, headers, name, content, mime="text/plain", code=None):
        return await self.client.post(
            "/api/v1/documents/upload", headers=headers, files={"file": (name, content, mime)},
            data={"document_type_code": code} if code else {},
        )

    async def process(self, headers, name, content, mime="text/plain", code=None) -> dict:
        from app.worker.tasks import process_document_pipeline
        r = await self.upload(headers, name, content, mime, code)
        assert r.status_code == 201, r.text
        body = r.json()
        async with self.Session() as db:
            await process_document_pipeline(body["id"], body["tenant_id"], db=db)
        return (await self.client.get(f"/api/v1/documents/{body['id']}", headers=headers)).json()


@pytest_asyncio.fixture
async def api(test_client):
    helper = Api(*test_client)
    await helper.demo()
    return helper


@pytest.fixture
def eid_text():
    def build(name="SALEM RASHED", number="784-1988-3138412-2", expiry="01/01/2035"):
        return (
            f"Identity Card\nName: {name}\nالاسم: سالم راشد\nID Number {number}\nNationality: Emirati\n"
            f"Date of Birth: 14/11/1988\nExpiry Date: {expiry}\nSex: M\n"
        ).encode("utf-8")
    return build
