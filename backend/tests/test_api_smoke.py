import os
import io
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import select
from PIL import Image

from app.main import app
from app.core.database import Base, get_db
from app.core.config import settings
from app.core.seed import seed_defaults
from app.models.document import Document, ValidationResult, ExtractedField
from app.models.document_chunk import DocumentChunk
from app.models.audit import AuditLog
from app.services.storage_service import storage_service


@pytest_asyncio.fixture
async def test_client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_docsmvp.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "LOCAL_STORAGE_DIR", str(storage_dir))
    monkeypatch.setattr(settings, "S3_ENDPOINT_URL", None)

    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    TestSessionLocal = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False, autocommit=False, autoflush=False
    )

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with TestSessionLocal() as session:
        await seed_defaults(session)

    async def override_get_db():
        async with TestSessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, TestSessionLocal
    app.dependency_overrides.clear()
    await test_engine.dispose()


@pytest.mark.asyncio
async def test_auth_and_document_lifecycle(test_client):
    client, SessionLocal = test_client

    # 1. Login
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": settings.DEFAULT_ADMIN_EMAIL, "password": settings.DEFAULT_ADMIN_PASSWORD},
    )
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Seed a processing document and verify approval blocked
    buf = io.BytesIO()
    Image.new("RGB", (200, 120), color="white").save(buf, format="PNG")
    img_bytes = buf.getvalue()
    storage_path = storage_service.upload_document_file(
        tenant_id=settings.DEFAULT_TENANT_ID,
        document_id="doc-test-1",
        filename="sample.png",
        content=img_bytes,
        mime_type="image/png",
    )

    async with SessionLocal() as db:
        doc = Document(
            id="doc-test-1",
            tenant_id=settings.DEFAULT_TENANT_ID,
            file_name="sample.png",
            file_size=len(img_bytes),
            mime_type="image/png",
            storage_path=storage_path,
            status="processing",
            confidence_score=0.9,
        )
        db.add(doc)
        await db.flush()
        db.add(
            ValidationResult(
                document_id="doc-test-1",
                tenant_id=settings.DEFAULT_TENANT_ID,
                rule_name="REGEX_ID_NUMBER",
                passed=False,
                severity="error",
                message="Invalid Emirates ID format",
            )
        )
        db.add(
            ExtractedField(
                document_id="doc-test-1",
                tenant_id=settings.DEFAULT_TENANT_ID,
                field_name="id_number",
                value="784-1990-1234567-1",
                raw_value="784-1990-1234567-1",
                confidence=0.95,
                page_number=1,
            )
        )
        db.add(
            DocumentChunk(
                document_id="doc-test-1",
                tenant_id=settings.DEFAULT_TENANT_ID,
                page_number=1,
                chunk_index=0,
                chunk_text="Emirates ID holder name Sara Ahmed 784-1990-1234567-1",
                chunk_text_normalized="emirates id holder name sara ahmed 784-1990-1234567-1",
                embedding=[0.1] * 384,
                token_count=8,
            )
        )
        await db.commit()

    # Approving a processing document fails with 409
    r_proc = await client.post("/api/v1/documents/doc-test-1/approve", headers=headers)
    assert r_proc.status_code == 409

    # Move document to needs_review
    async with SessionLocal() as db:
        d = await db.get(Document, "doc-test-1")
        d.status = "needs_review"
        await db.commit()

    # Standard approve fails due to failed error validation
    r_err = await client.post("/api/v1/documents/doc-test-1/approve", headers=headers)
    assert r_err.status_code == 409

    # Force approve with reason succeeds and records audit log
    r_force = await client.post(
        "/api/v1/documents/doc-test-1/approve?force=true&reason=Verified%20by%20QA",
        headers=headers,
    )
    assert r_force.status_code == 200
    assert r_force.json()["force_override"] is True

    async with SessionLocal() as db:
        audit_row = (
            await db.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == "doc-test-1",
                    AuditLog.action == "DOCUMENT_APPROVE_FORCED",
                )
            )
        ).scalar_one_or_none()
        assert audit_row is not None
        assert audit_row.details.get("reason") == "Verified by QA"

    # Preview endpoint serves PNG
    r_prev = await client.get("/api/v1/documents/doc-test-1/preview", headers=headers)
    assert r_prev.status_code == 200
    assert r_prev.headers["content-type"].startswith("image/png")

    # RAG query returns document_name in citations
    r_rag = await client.post(
        "/api/v1/rag/query",
        json={"query": "What is the ID number?"},
        headers=headers,
    )
    assert r_rag.status_code == 200
    rag_json = r_rag.json()
    assert rag_json["citations"]
    assert rag_json["citations"][0]["document_name"] == "sample.png"
