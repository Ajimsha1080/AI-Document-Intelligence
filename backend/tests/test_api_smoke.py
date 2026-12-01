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


@pytest.mark.asyncio
async def test_multipage_pdf_and_schema_crud(test_client):
    client, SessionLocal = test_client

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": settings.DEFAULT_ADMIN_EMAIL, "password": settings.DEFAULT_ADMIN_PASSWORD},
    )
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Create a 5-page PDF in memory via PIL
    page_images = [Image.new("RGB", (300, 400), color="white") for _ in range(5)]
    pdf_buf = io.BytesIO()
    page_images[0].save(pdf_buf, format="PDF", save_all=True, append_images=page_images[1:])
    pdf_bytes = pdf_buf.getvalue()

    pdf_path = storage_service.upload_document_file(
        tenant_id=settings.DEFAULT_TENANT_ID,
        document_id="doc-pdf-5",
        filename="multipage_manual.pdf",
        content=pdf_bytes,
        mime_type="application/pdf",
    )

    async with SessionLocal() as db:
        db.add(
            Document(
                id="doc-pdf-5",
                tenant_id=settings.DEFAULT_TENANT_ID,
                file_name="multipage_manual.pdf",
                file_size=len(pdf_bytes),
                mime_type="application/pdf",
                storage_path=pdf_path,
                status="queued",
            )
        )
        await db.commit()

    # Run pipeline on unknown/multi-page PDF
    from app.worker.tasks import process_document_pipeline
    async with SessionLocal() as db:
        processed = await process_document_pipeline("doc-pdf-5", settings.DEFAULT_TENANT_ID, db=db)
        assert processed.status == "needs_review"

    # Both list and detail endpoints report page_count == 5
    r_list = await client.get("/api/v1/documents/", headers=headers)
    assert r_list.status_code == 200
    pdf_item = next(d for d in r_list.json()["documents"] if d["id"] == "doc-pdf-5")
    assert pdf_item["page_count"] == 5

    r_detail = await client.get("/api/v1/documents/doc-pdf-5", headers=headers)
    assert r_detail.status_code == 200
    detail_json = r_detail.json()
    assert detail_json["page_count"] == 5
    assert len(detail_json["pages"]) == 5

    # Preview renders page 1 and page 5 cleanly as PNG
    for pg in (1, 5):
        r_prev = await client.get(f"/api/v1/documents/doc-pdf-5/preview?page={pg}", headers=headers)
        assert r_prev.status_code == 200
        assert r_prev.headers["content-type"].startswith("image/png")

    # Reject flow sets status to 'rejected'
    r_rej = await client.post(
        "/api/v1/documents/doc-pdf-5/reject",
        json={"rejection_reason": "Test reject"},
        headers=headers,
    )
    assert r_rej.status_code == 200
    assert r_rej.json()["status"] == "rejected"

    # 2. Custom Document Type Schema CRUD (create -> update -> delete)
    r_create = await client.post(
        "/api/v1/document-types/",
        json={
            "code": "sop_manual",
            "name_en": "Company SOP Manual",
            "name_ar": "دليل العمليات",
            "description": "Custom SOP schema",
            "schema_definition": {
                "version": "1.0",
                "fields": [
                    {
                        "key": "sop_id",
                        "name_en": "SOP ID",
                        "name_ar": "رقم الإجراء",
                        "data_type": "string",
                        "required": True,
                        "confidence_threshold": 0.85,
                    }
                ],
                "rules": [],
            },
        },
        headers=headers,
    )
    assert r_create.status_code == 200
    schema_id = r_create.json()["id"]

    r_update = await client.put(
        f"/api/v1/document-types/{schema_id}",
        json={
            "name_en": "Updated SOP Manual",
            "schema_definition": {
                "version": "1.0",
                "fields": [
                    {
                        "key": "sop_id",
                        "name_en": "SOP ID",
                        "name_ar": "رقم الإجراء",
                        "data_type": "string",
                        "required": True,
                        "confidence_threshold": 0.9,
                    }
                ],
                "rules": [],
            },
        },
        headers=headers,
    )
    assert r_update.status_code == 200
    assert r_update.json()["name_en"] == "Updated SOP Manual"

    r_del = await client.delete(f"/api/v1/document-types/{schema_id}", headers=headers)
    assert r_del.status_code == 200


@pytest.mark.asyncio
async def test_all_document_formats_and_security(test_client):
    import json
    import zipfile

    client, SessionLocal = test_client

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": settings.DEFAULT_ADMIN_EMAIL, "password": settings.DEFAULT_ADMIN_PASSWORD},
    )
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Helper to create an in-memory .docx archive
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"></Types>',
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>BrightForge Standard Policy 2026</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    docx_bytes = docx_buf.getvalue()

    # Helper to create WEBP and 2-page TIFF
    webp_buf = io.BytesIO()
    Image.new("RGB", (120, 80), color="white").save(webp_buf, format="WEBP")
    webp_bytes = webp_buf.getvalue()

    tiff_buf = io.BytesIO()
    t1 = Image.new("RGB", (120, 80), color="white")
    t2 = Image.new("RGB", (120, 80), color="lightgray")
    t1.save(tiff_buf, format="TIFF", save_all=True, append_images=[t2])
    tiff_bytes = tiff_buf.getvalue()

    bmp_buf = io.BytesIO()
    Image.new("RGB", (100, 60), color="white").save(bmp_buf, format="BMP")
    bmp_bytes = bmp_buf.getvalue()

    valid_samples = [
        ("notes.txt", b"Quarterly compliance memo\nOwner: Operations", "text/plain"),
        ("ledger.csv", b"item,qty,amount\nWidget,5,250.00", "text/csv"),
        ("readme.md", b"# Policy Guide\nAll records must be archived.", "text/markdown"),
        ("payload.json", json.dumps({"contract": "BF-2026", "status": "active"}).encode("utf-8"), "application/json"),
        ("scan.webp", webp_bytes, "image/webp"),
        ("scan.bmp", bmp_bytes, "image/bmp"),
        ("multiscan.tiff", tiff_bytes, "image/tiff"),
        ("policy.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ]

    from app.worker.tasks import process_document_pipeline

    uploaded_ids = {}
    for fname, content, expected_mime in valid_samples:
        r_up = await client.post(
            "/api/v1/documents/upload",
            files={"file": (fname, content, expected_mime)},
            data={"document_type_code": "auto"},
            headers=headers,
        )
        assert r_up.status_code == 201, f"{fname} failed upload: {r_up.text}"
        up_json = r_up.json()
        assert up_json["mime_type"] == expected_mime
        uploaded_ids[fname] = up_json["id"]

        # Verify /preview serves PNG
        r_prev = await client.get(f"/api/v1/documents/{up_json['id']}/preview?page=1", headers=headers)
        assert r_prev.status_code == 200
        assert r_prev.headers["content-type"].startswith("image/png")
        assert r_prev.content.startswith(b"\x89PNG")

    # Verify multi-page TIFF reports 2 pages via pipeline & preview page=2
    async with SessionLocal() as db:
        tiff_doc = await process_document_pipeline(uploaded_ids["multiscan.tiff"], settings.DEFAULT_TENANT_ID, db=db)
        assert tiff_doc.status == "needs_review"
        docx_doc = await process_document_pipeline(uploaded_ids["policy.docx"], settings.DEFAULT_TENANT_ID, db=db)
        assert docx_doc.status == "needs_review"

    r_tiff_detail = await client.get(f"/api/v1/documents/{uploaded_ids['multiscan.tiff']}", headers=headers)
    assert r_tiff_detail.status_code == 200
    assert r_tiff_detail.json()["page_count"] == 2

    # RAG query finds extracted text from DOCX without Tesseract
    r_rag = await client.post(
        "/api/v1/rag/query",
        json={"query": "BrightForge Standard Policy 2026"},
        headers=headers,
    )
    assert r_rag.status_code == 200
    assert any(c["document_name"] == "policy.docx" for c in r_rag.json()["citations"])

    # Security checks: block SVG XSS, executable MZ header, generic non-OOXML ZIP spoofed as .docx, malformed JSON
    bad_zip_buf = io.BytesIO()
    with zipfile.ZipFile(bad_zip_buf, "w") as zf:
        zf.writestr("random.txt", "not an office file")

    blocked_samples = [
        ("xss.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/svg+xml"),
        ("malware.txt", b"MZ\x90\x00\x03\x00\x00\x00binary", "text/plain"),
        ("fake.docx", bad_zip_buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("broken.json", b"{not valid json", "application/json"),
    ]
    for fname, content, mime in blocked_samples:
        r_bad = await client.post(
            "/api/v1/documents/upload",
            files={"file": (fname, content, mime)},
            headers=headers,
        )
        assert r_bad.status_code == 400, f"{fname} should have been rejected: {r_bad.status_code}"
