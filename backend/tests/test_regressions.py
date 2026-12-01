"""One test per bug that was reproduced in review. Each failed before its fix."""
import io
import os
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import LEAKED_ADMIN_PASSWORD, Settings, settings
from app.core.security import hash_password, mask_pii_text, mask_pii_value
from app.models.audit import AuditLog
from app.models.document import Document, DocumentPage, ExtractedField
from app.models.document_chunk import DocumentChunk
from app.models.document_type import DocumentType
from app.models.user import User
from app.pipeline.validator import run_validation_rules
from app.schemas.document_type import DEFAULT_TRADE_LICENSE_SCHEMA
from app.services.model_engine.base import ExtractedFieldData
from app.services.model_engine.field_extraction import extract_by_labels
from app.services.model_engine.local_ocr_adapter import LocalOCRAdapter

pytestmark = pytest.mark.asyncio
V1 = "/api/v1"
DOCS = V1 + "/documents"


# ------------------------------------------------------------------ access

async def test_demo_login_needs_no_credentials_and_is_off_in_production(api, monkeypatch):
    me = (await api.client.get(V1 + "/auth/me", headers=api.admin)).json()
    assert me["role"] == "admin" and me["demo_mode"] is True
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert (await api.client.post(V1 + "/auth/demo-login")).status_code == 404
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "DEMO_MODE", False)
    assert (await api.client.post(V1 + "/auth/demo-login")).status_code == 404


async def test_leaked_password_is_rotated(api):
    from app.core.seed import seed_defaults
    async with api.Session() as db:
        user = (await db.execute(select(User).where(User.email == settings.DEFAULT_ADMIN_EMAIL))).scalar_one()
        user.hashed_password = hash_password(LEAKED_ADMIN_PASSWORD)
        await db.commit()
        await seed_defaults(db)
    r = await api.client.post(V1 + "/auth/login", json={"email": settings.DEFAULT_ADMIN_EMAIL, "password": LEAKED_ADMIN_PASSWORD})
    assert r.status_code == 401


async def test_stream_token_is_not_a_session_and_is_single_use(api):
    token = (await api.client.post(V1 + "/auth/stream-token", headers=api.admin)).json()["stream_token"]
    bearer = {"Authorization": f"Bearer {token}"}
    assert (await api.client.get(V1 + "/users/", headers=bearer)).status_code == 401
    assert (await api.client.post(V1 + "/auth/stream-token", headers=bearer)).status_code == 401
    url = f"{DOCS}/missing/events?token={token}"
    assert (await api.client.get(url)).status_code == 404  # accepted once
    assert (await api.client.get(url)).status_code == 401  # never again


async def test_api_key_is_shown_once_and_can_stream(api):
    key = (await api.client.post(V1 + "/users/api-keys", headers=api.admin, json={"name": "core"})).json()["raw_key"]
    headers = {"X-API-Key": key}
    token = (await api.client.post(V1 + "/auth/stream-token", headers=headers)).json()["stream_token"]
    assert (await api.client.get(f"{DOCS}/missing/events?token={token}")).status_code == 404


async def test_password_change_ends_sessions(api):
    viewer = await api.user("viewer")
    users = (await api.client.get(V1 + "/users/", headers=api.admin)).json()
    uid = next(u["id"] for u in users if u["role"] == "viewer")
    await api.client.patch(f"{V1}/users/{uid}", headers=api.admin, json={"password": "Different456!"})
    assert (await api.client.get(DOCS + "/", headers=viewer)).status_code == 401


async def test_long_password_is_a_validation_error(api):
    r = await api.client.post(V1 + "/users/", headers=api.admin, json={"email": "l@x.ae", "password": "x" * 80, "full_name": "Long"})
    assert r.status_code == 422


async def test_spraying_many_accounts_locks_the_ip(api, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_MAX_FAILED_PER_IP", 4)
    codes = [
        (await api.client.post(V1 + "/auth/login", json={"email": f"u{i}@x.ae", "password": "nope"})).status_code
        for i in range(5)
    ]
    assert 429 in codes


async def test_reinvite_deactivated_user(api):
    await api.user("viewer")
    users = (await api.client.get(V1 + "/users/", headers=api.admin)).json()
    uid = next(u["id"] for u in users if u["role"] == "viewer")
    await api.client.delete(f"{V1}/users/{uid}", headers=api.admin)
    await api.user("viewer")


async def test_tenant_admin_cannot_change_tier_or_use_plain_http_webhook(api):
    assert (await api.client.patch(V1 + "/tenants/me", headers=api.admin, json={"tier": "platinum"})).status_code == 422
    assert (await api.client.patch(V1 + "/tenants/me", headers=api.admin, json={"webhook_url": "http://169.254.169.254/"})).status_code == 422
    assert (await api.client.patch(V1 + "/tenants/me", headers=api.admin, json={"webhook_url": "https://hooks.bank.ae/x"})).status_code == 200


# ------------------------------------------------------------------ configuration

async def test_configuration(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.ae, https://b.ae")
    assert Settings().ALLOWED_ORIGINS == ["https://a.ae", "https://b.ae"]
    monkeypatch.setenv("SECRET_KEY", "")
    assert len(Settings().SECRET_KEY) >= 32

    good = dict(
        ENVIRONMENT="production", DEMO_MODE=False, SECRET_KEY="z" * 40, PLATFORM_ADMIN_API_KEY="k" * 24,
        S3_ACCESS_KEY="a", S3_SECRET_KEY="b", DATABASE_URL="postgresql+asyncpg://u:p@h/d",
    )
    Settings(**good)
    for bad in ({"DEMO_MODE": True}, {"PLATFORM_ADMIN_API_KEY": "your_platform_admin_api_key_here"},
                {"DEFAULT_ADMIN_PASSWORD": LEAKED_ADMIN_PASSWORD}, {"SECRET_KEY": ""}):
        with pytest.raises(RuntimeError):
            Settings(**{**good, **bad})
    with pytest.raises(ValueError):
        Settings(IN_REGION_API_ENDPOINT="https://foreign.example.com")


async def test_server_errors_do_not_leak_details(api, monkeypatch):
    from app.api.v1 import documents
    async def boom(*a, **k):
        raise RuntimeError("secret 784-1988-3138412-2")
    monkeypatch.setattr(documents, "_get_document", boom)
    r = await api.client.get(DOCS + "/x", headers=api.admin)
    assert r.status_code == 500 and "784" not in r.text


# ------------------------------------------------------------------ document types

async def test_new_tenant_has_types_and_typed_upload_works(api, eid_text):
    headers = await api.tenant("newco")
    types = (await api.client.get(V1 + "/document-types/", headers=headers)).json()
    assert {t["code"] for t in types} == {"emirates_id", "uae_trade_license", "commercial_invoice"}
    assert (await api.upload(headers, "e.txt", eid_text(), code="emirates_id")).status_code == 201
    assert (await api.client.get(V1 + "/document-types/", headers=headers)).status_code == 200


async def test_types_broken_by_old_versions_are_repaired(api):
    async with api.Session() as db:
        row = (await db.execute(select(DocumentType).where(DocumentType.code == "emirates_id"))).scalar_one()
        row.schema_definition = {}
        await db.commit()
    r = await api.client.get(V1 + "/document-types/", headers=api.admin)
    assert r.status_code == 200
    assert next(t for t in r.json() if t["code"] == "emirates_id")["schema_definition"]["fields"]


async def test_rules_saved_by_the_ui_still_run(api):
    types = (await api.client.get(V1 + "/document-types/", headers=api.admin)).json()
    licence = next(t for t in types if t["code"] == "uae_trade_license")
    sd = licence["schema_definition"]
    sd["rules"] = [{"rule_type": "not_expired", "target_field": "expiry_date", "enabled": True}]
    r = await api.client.put(f"{V1}/document-types/{licence['id']}", headers=api.admin, json={"schema_definition": sd})
    assert r.status_code == 200
    assert r.json()["schema_definition"]["rules"][0]["rule"] == "not_expired"


async def test_baseline_rules_cannot_be_lost():
    schema = DEFAULT_TRADE_LICENSE_SCHEMA.model_dump()
    schema["rules"] = [{"rule_type": "format_match", "target_field": "", "enabled": True}]
    fields = [
        ExtractedFieldData(field_name=f["key"], value="2020-01-01" if f["data_type"] == "date" else "x", confidence=0.99)
        for f in schema["fields"]
    ]
    failed = [o["rule_name"] for o in run_validation_rules("uae_trade_license", fields, schema) if not o["passed"]]
    assert "NOT_EXPIRED_EXPIRY_DATE" in failed


async def test_type_needs_fields_and_valid_regex(api):
    def body(fields):
        return {"code": "t_x", "name_en": "Type", "name_ar": "نوع", "schema_definition": {"fields": fields, "rules": []}}
    field = {"key": "a", "name_en": "A", "name_ar": "ا"}
    assert (await api.client.post(V1 + "/document-types/", headers=api.admin, json=body([]))).status_code == 422
    bad = body([{**field, "validation_regex": "("}])
    assert (await api.client.post(V1 + "/document-types/", headers=api.admin, json=bad)).status_code == 422


async def test_deactivated_type_rejects_uploads_and_can_return(api):
    body = {"code": "memo", "name_en": "Memo", "name_ar": "مذكرة",
            "schema_definition": {"fields": [{"key": "ref", "name_en": "Reference", "name_ar": "مرجع"}]}}
    tid = (await api.client.post(V1 + "/document-types/", headers=api.admin, json=body)).json()["id"]
    await api.client.delete(f"{V1}/document-types/{tid}", headers=api.admin)
    assert (await api.upload(api.admin, "m.txt", b"memo text", code="memo")).status_code == 400
    assert (await api.client.post(V1 + "/document-types/", headers=api.admin, json=body)).status_code == 200
    assert (await api.upload(api.admin, "m.txt", b"memo text", code="memo")).status_code == 201


async def test_standard_types_cannot_be_deleted(api):
    types = (await api.client.get(V1 + "/document-types/", headers=api.admin)).json()
    assert (await api.client.delete(f"{V1}/document-types/{types[0]['id']}", headers=api.admin)).status_code == 400


# ------------------------------------------------------------------ extraction

INVOICE = (b"TAX INVOICE\nInvoice Number: INV-1001\nTRN: 100345678900003\nInvoice Date: 05/06/2026\n"
           b"Supplier Name: BARAKAH LLC\nTotal Amount: AED 14,500.00\nVAT Amount: 725.00\n")


async def test_neighbouring_lines_do_not_merge():
    result = await LocalOCRAdapter().extract_fields(INVOICE, "commercial_invoice", {})
    assert {f.field_name: f.value for f in result.fields} == {
        "invoice_number": "INV-1001", "trn": "100345678900003", "invoice_date": "2026-06-05",
        "supplier_name": "BARAKAH LLC", "total_amount": "14500.00", "vat_amount": "725.00",
    }


async def test_bilingual_trade_license():
    text = ("License Number / رقم الرخصة: CN-123\nCompany Name / اسم الشركة: ACME LLC\n"
            "Trade Name / الاسم التجاري: أكمي للتجارة\nIssuing Authority / سلطة الترخيص: DET Dubai\nExpiry Date: 01/01/2030")
    result = await LocalOCRAdapter().extract_fields(text.encode(), "uae_trade_license", {})
    values = {f.field_name: f.value for f in result.fields}
    assert values == {"license_number": "CN-123", "company_name_en": "ACME LLC", "company_name_ar": "أكمي للتجارة",
                      "issuing_authority": "DET Dubai", "expiry_date": "2030-01-01"}


async def test_expiry_is_not_taken_from_birth_date(eid_text):
    result = await LocalOCRAdapter().extract_fields(eid_text(), "emirates_id", {})
    values = {f.field_name: f.value for f in result.fields}
    assert values["date_of_birth"] == "1988-11-14" and values["expiry_date"] == "2035-01-01"
    assert values["full_name_en"] == "SALEM RASHED" and values["full_name_ar"] == "سالم راشد"


async def test_pages_do_not_mix():
    adapter = LocalOCRAdapter()
    tokens = adapter._build_tokens_from_plain_text("\n\nInvoice Number: A1", 1)
    tokens += adapter._build_tokens_from_plain_text("\n\nfoo bar PAGE2", 2)
    field = extract_by_labels([{"key": "invoice_number"}], tokens)[0]
    assert field.value == "A1" and field.page_number == 1


async def test_digital_pdf_boxes_are_real():
    """Text drawn in the lower right of a PDF must be located there."""
    stream = b"BT /F1 14 Tf 350 100 Td (Invoice Number: INV-77) Tj ET"
    objs = [
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n" % len(stream) + stream + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    pdf, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj" % i + o + b"endobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    pdf += b"trailer<</Size 6/Root 1 0 R>>startxref\n%d\n%%%%EOF" % xref
    result = await LocalOCRAdapter().extract_fields(pdf, "commercial_invoice", {})
    field = next(f for f in result.fields if f.field_name == "invoice_number")
    assert field.value == "INV-77"
    assert field.bounding_box.x > 0.7 and 0.8 < field.bounding_box.y < 0.95


async def test_multipage_tiff_keeps_every_page(api):
    from PIL import Image
    buf = io.BytesIO()
    frames = [Image.new("RGB", (120, 80), "white") for _ in range(3)]
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:])
    doc = await api.process(api.admin, "scan.tiff", buf.getvalue(), "image/tiff")
    async with api.Session() as db:
        rows = (await db.execute(select(DocumentPage).where(DocumentPage.document_id == doc["id"]))).scalars().all()
    assert [p.page_number for p in rows] == [1, 2, 3]
    assert doc["page_count"] == 3


async def test_reading_a_document_never_writes_pages(api):
    r = await api.upload(api.admin, "n.txt", b"hello world")
    for _ in range(3):
        await api.client.get(f"{DOCS}/{r.json()['id']}", headers=api.admin)
    async with api.Session() as db:
        assert not (await db.execute(select(DocumentPage))).scalars().all()


@pytest.mark.skipif(not LocalOCRAdapter.is_available(), reason="Tesseract is not installed")
async def test_skewed_scan_is_straightened_and_boxes_map_back():
    from PIL import Image, ImageDraw
    from app.pipeline.preprocessor import ImagePreprocessor, map_box_to_original
    from app.services.document_text_extractor import _load_preview_font
    img = Image.new("RGB", (1000, 600), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(["Invoice Number: INV-2026-55", "Supplier Name: BARAKAH LLC", "Total Amount: 900.00", "Invoice Date: 05/06/2026"]):
        draw.text((80, 120 + i * 90), line, fill="black", font=_load_preview_font(34))
    buf = io.BytesIO()
    img.rotate(6, expand=True, fillcolor="white").save(buf, "PNG")
    processed, meta = ImagePreprocessor.preprocess_image(buf.getvalue())
    assert abs(meta["deskew_angle"] + 6) < 1
    result = await LocalOCRAdapter().extract_fields(processed, "commercial_invoice", {})
    field = next(f for f in result.fields if f.field_name == "invoice_number")
    assert field.value == "INV-2026-55"
    b = field.bounding_box
    x, y, w, h = map_box_to_original(b.x, b.y, b.width, b.height, meta["transforms"])
    with Image.open(io.BytesIO(buf.getvalue())) as original:
        crop = original.convert("L").crop((int(x * original.width), int(y * original.height), int((x + w) * original.width), int((y + h) * original.height)))
    assert crop.getextrema()[0] < 100  # the mapped box really contains ink


# ------------------------------------------------------------------ review workflow

async def test_correction_cannot_erase_failures(api, eid_text):
    headers = await api.tenant("corrco")
    doc = await api.process(headers, "e.txt", eid_text(expiry="01/01/2020"))
    assert doc["status"] == "needs_review" and doc["document_type_code"] == "emirates_id"
    assert (await api.client.patch(f"{DOCS}/{doc['id']}/fields/sex", headers=headers, json={"corrected_value": "M"})).status_code == 200
    r = await api.client.post(f"{DOCS}/{doc['id']}/approve", headers=headers)
    assert r.status_code == 409


async def test_force_approval_needs_a_reason(api, eid_text):
    doc = await api.process(api.admin, "e.txt", eid_text(expiry="01/01/2020"))
    assert (await api.client.post(f"{DOCS}/{doc['id']}/approve?force=true", headers=api.admin)).status_code == 422
    assert (await api.client.post(f"{DOCS}/{doc['id']}/approve?force=true&reason=Checked", headers=api.admin)).status_code == 200


async def test_clean_document_is_auto_approved_and_empty_one_is_not(api, eid_text):
    assert (await api.process(api.admin, "e.txt", eid_text()))["status"] == "approved"
    blank = await api.process(api.admin, "z.txt", b"nothing useful here at all", code="commercial_invoice")
    assert blank["status"] == "needs_review"
    stats = (await api.client.get(DOCS + "/stats", headers=api.admin)).json()
    assert stats["auto_approved"] == 1 and stats["straight_through_rate"] == 0.5 and stats["p95_processing_ms"] > 0


async def test_wrong_type_is_flagged(api):
    doc = await api.process(api.admin, "i.txt", INVOICE, code="uae_trade_license")
    assert any(v["rule_name"] == "DOCUMENT_TYPE_MISMATCH" for v in doc["validation_results"])
    assert doc["status"] == "needs_review"


async def test_unknown_document_can_be_typed_and_reprocessed(api):
    from app.worker.tasks import process_document_pipeline
    doc = await api.process(api.admin, "x.txt", b"Reference ABC with no known markers")
    assert doc["document_type_code"] is None
    r = await api.client.post(f"{DOCS}/{doc['id']}/reprocess", headers=api.admin, json={"document_type_code": "commercial_invoice"})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    async with api.Session() as db:
        await process_document_pipeline(doc["id"], doc["tenant_id"], db=db)
    again = (await api.client.get(f"{DOCS}/{doc['id']}", headers=api.admin)).json()
    assert again["document_type_code"] == "commercial_invoice" and again["extracted_fields"]


async def test_failed_file_deletion_keeps_the_document(api, monkeypatch, eid_text):
    from app.services.storage_service import storage_service
    doc = await api.process(api.admin, "e.txt", eid_text())
    def refuse(*a, **k):
        raise RuntimeError("storage down")
    monkeypatch.setattr(storage_service, "delete_document_artifacts", refuse)
    assert (await api.client.delete(f"{DOCS}/{doc['id']}", headers=api.admin)).status_code == 502
    assert (await api.client.get(f"{DOCS}/{doc['id']}", headers=api.admin)).status_code == 200
    async with api.Session() as db:
        assert not (await db.execute(select(AuditLog).where(AuditLog.action == "DOCUMENT_DELETE"))).scalars().all()


async def test_delete_removes_everything(api, eid_text):
    doc = await api.process(api.admin, "e.txt", eid_text())
    assert (await api.client.delete(f"{DOCS}/{doc['id']}", headers=api.admin)).status_code == 200
    async with api.Session() as db:
        for model in (Document, ExtractedField, DocumentPage, DocumentChunk):
            assert not (await db.execute(select(model))).scalars().all()
    assert not os.path.exists(os.path.join(settings.LOCAL_STORAGE_DIR, doc["tenant_id"], doc["id"]))


# ------------------------------------------------------------------ privacy

async def test_viewer_never_sees_personal_data(api, eid_text):
    viewer = await api.user("viewer")
    doc = await api.process(api.admin, "e.txt", eid_text(number="784-1988-3138412-9"))
    await api.client.patch(V1 + "/tenants/me", headers=api.admin, json={"pii_masking_default": False})
    detail = await api.client.get(f"{DOCS}/{doc['id']}", headers=viewer)
    for secret in ("3138412", "SALEM", "1988-11-14"):
        assert secret not in detail.text
    assert (await api.client.get(f"{DOCS}/{doc['id']}/file", headers=viewer)).status_code == 403
    assert (await api.client.get(f"{DOCS}/{doc['id']}/preview", headers=viewer)).status_code == 403
    export = await api.client.get(f"{DOCS}/{doc['id']}/export", headers=viewer)
    assert export.json()["pii_masked"] is True and "3138412" not in export.text
    assert (await api.client.get(f"{DOCS}/{doc['id']}/export?mask_pii=false", headers=viewer)).status_code == 403


async def test_masking_helpers():
    assert "3138412" not in mask_pii_text("id 784198831384122 end")
    assert "3138412" not in mask_pii_value("id_number", "784 1988 3138412 2")
    assert mask_pii_value("full_name_en", "SALEM RASHED") == "S*** R***"


async def test_audit_log_is_append_only_and_masks_corrections(api, eid_text):
    doc = await api.process(api.admin, "e.txt", eid_text(expiry="01/01/2020"))
    await api.client.patch(f"{DOCS}/{doc['id']}/fields/full_name_en", headers=api.admin, json={"corrected_value": "FATIMA ALI"})
    async with api.Session() as db:
        row = (await db.execute(select(AuditLog).where(AuditLog.action == "FIELD_CORRECT"))).scalar_one()
        assert "FATIMA" not in str(row.details) and "SALEM" not in str(row.details)
        row.action = "TAMPERED"
        with pytest.raises(RuntimeError):
            await db.flush()


async def test_long_user_agent_does_not_break_requests(api):
    r = await api.client.post(V1 + "/auth/demo-login", headers={"User-Agent": "x" * 900})
    assert r.status_code == 200
    async with api.Session() as db:
        rows = (await db.execute(select(AuditLog.user_agent))).scalars().all()
    assert max(len(u or "") for u in rows) <= 255


async def test_csv_export_is_not_executable(api):
    doc = await api.process(api.admin, "i.txt", INVOICE.replace(b"BARAKAH LLC", b"=HYPERLINK BARAKAH"), code="commercial_invoice")
    async with api.Session() as db:
        f = (await db.execute(select(ExtractedField).where(ExtractedField.document_id == doc["id"], ExtractedField.field_name == "supplier_name"))).scalar_one()
        f.value = "=HYPERLINK(1)"
        await db.commit()
    csv_bytes = (await api.client.get(f"{DOCS}/{doc['id']}/export?format=csv", headers=api.admin)).content
    assert csv_bytes.startswith(b"\xef\xbb\xbf") and b"'=HYPERLINK" in csv_bytes


# ------------------------------------------------------------------ uploads

async def test_zip_bomb_is_rejected(api, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UNCOMPRESSED_OFFICE_MB", 5)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"<a>" + b" " * (8 * 1024 * 1024) + b"</a>")
    assert len(buf.getvalue()) < 100_000
    assert (await api.upload(api.admin, "b.docx", buf.getvalue(), "application/octet-stream")).status_code == 400


async def test_very_long_text_is_rejected(api, monkeypatch):
    monkeypatch.setattr(settings, "MAX_PDF_PAGES", 3)
    assert (await api.upload(api.admin, "l.txt", b"line\n" * 500)).status_code == 400


async def test_huge_image_and_long_names(api, monkeypatch):
    from PIL import Image
    monkeypatch.setattr(settings, "MAX_IMAGE_PIXELS", 10_000)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "PNG")
    assert (await api.upload(api.admin, "big.png", buf.getvalue(), "image/png")).status_code == 400
    r = await api.upload(api.admin, "n" * 400 + ".txt", b"hello world")
    assert r.status_code == 201 and len(r.json()["file_name"]) <= 255 and r.json()["file_name"].endswith(".txt")


# ------------------------------------------------------------------ RAG

async def _seed_people(api):
    people = [("SALEM RASHED", "سالم راشد", "784-1988-3138412-2", "2030-01-01"), ("FATIMA ALI", "فاطمة علي", "784-1990-7654321-0", "2031-02-02")]
    async with api.Session() as db:
        for i, (en, ar, number, expiry) in enumerate(people):
            db.add(Document(id=f"p{i}", tenant_id=settings.DEFAULT_TENANT_ID, file_name=f"card{i}.png", file_size=1,
                            mime_type="image/png", storage_path="x", status="approved",
                            created_at=datetime.now(timezone.utc) + timedelta(minutes=i)))
            for k, v in (("id_number", number), ("full_name_en", en), ("full_name_ar", ar), ("expiry_date", expiry)):
                db.add(ExtractedField(document_id=f"p{i}", tenant_id=settings.DEFAULT_TENANT_ID, field_name=k, value=v, confidence=0.99))
        await db.commit()


async def _ask(api, query, headers=None, **extra):
    r = await api.client.post(V1 + "/rag/query", headers=headers or api.admin, json={"query": query, **extra})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("question,expected", [
    ("What is Salem's Emirates ID number?", "784-1988-3138412-2"),
    ("What is Fatima's Emirates ID number?", "784-1990-7654321-0"),
    ("When does Salem's Emirates ID expire?", "2030-01-01"),
    ("ما هو رقم الهوية لسالم؟", "784-1988-3138412-2"),
    ("متى تنتهي هوية فاطمة؟", "2031-02-02"),
])
async def test_rag_answers_about_the_right_person(api, question, expected):
    await _seed_people(api)
    answer = await _ask(api, question)
    assert answer["mode"] == "structured_field" and expected in answer["answer"]
    assert len(answer["citations"]) == 1


async def test_rag_unknown_person_is_not_found(api):
    await _seed_people(api)
    async with api.Session() as db:
        t = "emirates id number 784-1990-7654321-0 name fatima ali"
        db.add(DocumentChunk(document_id="p1", tenant_id=settings.DEFAULT_TENANT_ID, chunk_text=t, chunk_text_normalized=t, embedding=[0.1] * 128))
        await db.commit()
    answer = await _ask(api, "What is Khalid's Emirates ID number?")
    assert "784-" not in answer["answer"] and answer["answer"].startswith("Not found")


async def test_rag_asks_when_ambiguous_and_follows_up(api):
    await _seed_people(api)
    assert (await _ask(api, "What is the expiry date?"))["mode"] == "clarification"
    follow = await _ask(api, "And the expiry date?", history=["What is Salem's Emirates ID number?"])
    assert "2030-01-01" in follow["answer"]


async def test_rag_uses_approved_documents_only(api):
    async with api.Session() as db:
        for status in ("rejected", "needs_review", "approved"):
            db.add(Document(id=status, tenant_id=settings.DEFAULT_TENANT_ID, file_name=status + ".png", file_size=1,
                            mime_type="image/png", storage_path="x", status=status))
            t = "zebra quantum certificate"
            db.add(DocumentChunk(document_id=status, tenant_id=settings.DEFAULT_TENANT_ID, chunk_text=t, chunk_text_normalized=t, embedding=[0.1] * 128))
        await db.commit()
    answer = await _ask(api, "zebra quantum certificate")
    assert [c["document_name"] for c in answer["citations"]] == ["approved.png"]
    assert answer["ai_offline"] is True and "offline" in answer["answer"]


async def test_rag_does_not_cross_tenants(api):
    await _seed_people(api)
    other = await api.tenant("otherco")
    answer = await _ask(api, "What is Salem's Emirates ID number?", headers=other)
    assert "784-" not in answer["answer"] and not answer["citations"]


async def test_rag_masks_for_viewers_and_is_audited(api, eid_text):
    viewer = await api.user("viewer")
    await api.process(api.admin, "e.txt", eid_text())
    for q in ("What is Salem's Emirates ID number?", "Identity Card SALEM RASHED details"):
        answer = await _ask(api, q, headers=viewer)
        assert answer["citations"]
        # The question itself is echoed back; everything else must be masked
        text = str({k: v for k, v in answer.items() if k != "query"})
        assert "3138412" not in text and "SALEM" not in text
    async with api.Session() as db:
        logs = (await db.execute(select(AuditLog).where(AuditLog.action == "RAG_QUERY"))).scalars().all()
    assert len(logs) == 2


async def test_stream_masks_values_split_across_tokens(api, eid_text, monkeypatch):
    from app.services.rag.rag_service import rag_service
    viewer = await api.user("viewer")
    await api.process(api.admin, "e.txt", eid_text())
    async def tokens(query, chunks, history=None):
        for t in ("The number is 784-19", "88-3138", "412-2 for SAL", "EM RASHED"):
            yield {"token": t, "real_time": True}
    monkeypatch.setattr(rag_service.generator, "stream_generate", tokens)
    r = await api.client.get(V1 + "/rag/stream?query=Identity Card SALEM RASHED details", headers=viewer)
    assert r.status_code == 200 and "784-****" in r.text
    assert "3138" not in r.text and "SALEM" not in r.text


async def test_llm_host_outside_allowlist_is_never_contacted(monkeypatch):
    import app.services.rag.providers as providers
    class Forbidden:
        def __init__(self, *a, **k):
            raise AssertionError("network access attempted")
    monkeypatch.setattr(providers.httpx, "AsyncClient", Forbidden)
    gen = providers.LocalOllamaGenerator(base_url="https://foreign.example.com")
    chunks = [{"id": "1", "chunk_text": "text", "rerank_score": 0.9}]
    assert (await gen.generate_async("q", chunks))["ai_offline"] is True
    assert [t async for t in gen.stream_generate("q", chunks)][0]["real_time"] is False


# ------------------------------------------------------------------ platform

async def test_worker_runs_delayed_retries(monkeypatch):
    from app.worker import cli
    import rq
    seen = {}
    class FakeWorker:
        def __init__(self, *a, **k): pass
        def work(self, **k): seen.update(k)
    monkeypatch.setattr(cli, "get_worker_redis_client", lambda: object())
    monkeypatch.setattr(cli, "start_scheduler_thread", lambda: None)
    monkeypatch.setattr(rq, "SimpleWorker", FakeWorker)
    monkeypatch.setattr(rq, "Queue", lambda *a, **k: None)
    cli.main()
    assert seen.get("with_scheduler") is True


async def test_events_cross_threads():
    import asyncio, threading
    from app.services.event_bus import PipelineEventBus
    bus = PipelineEventBus()
    stream = bus.subscribe_tenant("t1")
    first = asyncio.ensure_future(stream.__anext__())
    await asyncio.sleep(0.05)
    threading.Thread(target=lambda: asyncio.run(bus.emit_event("t1", "d1", "ocr", "processing"))).start()
    event = await asyncio.wait_for(first, timeout=3)
    assert event["stage"] == "ocr"
    await stream.aclose()


async def test_webhook_only_goes_to_allowlisted_https_hosts(monkeypatch):
    from app.services import webhook_service as ws
    sent = []
    class Client:
        def __init__(self, **k): assert k["follow_redirects"] is False
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, content, headers):
            sent.append((url, headers["X-DocIntel-Signature"]))
            return type("R", (), {"status_code": 200})()
    monkeypatch.setattr(ws.httpx, "AsyncClient", Client)
    call = lambda url: ws.dispatch_document_approved_webhook("t", "d", {}, url)
    assert (await call("https://hooks.bank.ae/x"))["reason"] == "webhook_dispatch_disabled"
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_ENABLED", True)
    monkeypatch.setattr(settings, "WEBHOOK_SIGNING_SECRET", "s" * 32)
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", "hooks.bank.ae")
    assert (await call("https://169.254.169.254/"))["reason"] == "webhook_host_not_allowed"
    assert (await call("https://hooks.bank.ae/x"))["dispatched"] is True
    assert len(sent) == 1 and sent[0][1].startswith("sha256=")


def _alembic(tmp_path, *args):
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{(tmp_path / 'm.db').as_posix()}"}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=backend, env=env, capture_output=True, text=True)


async def test_migrations_match_models_and_protect_audit(tmp_path):
    import sqlite3
    assert _alembic(tmp_path, "upgrade", "head").returncode == 0
    check = _alembic(tmp_path, "check")
    assert check.returncode == 0, check.stdout + check.stderr
    con = sqlite3.connect(tmp_path / "m.db")
    con.execute("INSERT INTO audit_logs (id,tenant_id,actor_id,actor_role,action,entity_type,entity_id,created_at) VALUES ('1','t','a','r','X','e','i','2026-01-01')")
    for sql in ("UPDATE audit_logs SET action='Y'", "DELETE FROM audit_logs"):
        with pytest.raises(sqlite3.DatabaseError):
            con.execute(sql)
    con.close()
    assert _alembic(tmp_path, "downgrade", "base").returncode == 0


# --- names across scripts, collection questions, masking of file names ---

async def test_names_across_scripts():
    from app.services.cross_script import names_agree, same_name
    assert same_name("بركة", "Barakah") and same_name("سالم", "Salem") and same_name("فاطمة", "FATIMA")
    assert not same_name("سلمى", "Salem")  # Salma is not Salem
    assert not same_name("زايد", "Zayed")  # too few consonants to be sure
    assert names_agree("ADEL KARIM MAHMOUD ALKHOORI", "عادل كريم محمود الخوري")
    assert not names_agree("ADEL KARIM MAHMOUD ALKHOORI", "كريم محمود الخوري")
    assert not names_agree("SHAIKHA OMAR KHALIFA ALSUWAIDI", "شيخة عمر خليفة السويدم")


def _field(key, value):
    from app.services.model_engine.base import ExtractedFieldData
    return ExtractedFieldData(field_name=key, value=value, raw_value=value, confidence=0.95)


async def test_cross_checks_stop_automatic_approval():
    from app.pipeline.validator import run_validation_rules
    bad = run_validation_rules("emirates_id", [
        _field("id_number", "784-1988-1234567-0"), _field("full_name_en", "ADEL KARIM ALKHOORI"),
        _field("full_name_ar", "كريم الخوري"), _field("date_of_birth", "1990-01-01"),
    ])
    failed = {r["rule_name"] for r in bad if not r["passed"]}
    assert {"NAMES_AGREE", "ID_BIRTH_YEAR_AGREE"} <= failed
    for total, vat, ok in (("14500.00", "725.00", True), ("15225.00", "725.00", True), ("3800.00", "2690.00", False), ("900", "0", True)):
        rules = run_validation_rules("commercial_invoice", [_field("total_amount", total), _field("vat_amount", vat)])
        assert next(r["passed"] for r in rules if r["rule_name"] == "VAT_AMOUNT_AGREES") is ok


CONTRACT = ("SERVICE AGREEMENT between Falcon Cooling Systems and Marina Heights Tower. The provider shall maintain "
            "twelve rooftop chillers every quarter. Either party may terminate by giving sixty days written notice.").encode()


async def _plain_contract(api, name="contract of Salem Alshamsi.txt"):
    from app.worker.tasks import process_document_pipeline
    doc_id = (await api.upload(api.admin, name, CONTRACT)).json()["id"]
    async with api.Session() as db:
        await process_document_pipeline(doc_id, settings.DEFAULT_TENANT_ID, db)
    return doc_id


async def test_plain_documents_need_a_person_but_no_override(api):
    doc_id = await _plain_contract(api)
    doc = (await api.client.get(f"/api/v1/documents/{doc_id}", headers=api.admin)).json()
    assert doc["status"] == "needs_review"
    assert [v["severity"] for v in doc["validation_results"] if not v["passed"]] == ["warning"]
    reviewer = await api.user("reviewer")
    assert (await api.client.post(f"/api/v1/documents/{doc_id}/approve", headers=reviewer)).status_code == 200


async def test_unreadable_document_still_needs_an_override(api):
    from app.worker.tasks import process_document_pipeline
    doc_id = (await api.upload(api.admin, "s.txt", b"abc def")).json()["id"]
    async with api.Session() as db:
        await process_document_pipeline(doc_id, settings.DEFAULT_TENANT_ID, db)
    assert (await api.client.post(f"/api/v1/documents/{doc_id}/approve", headers=api.admin)).status_code == 409


async def test_collection_questions(api):
    await _seed_people(api)
    answer = await _ask(api, "List all my documents")
    assert answer["mode"] == "document_list" and answer["citations"]
    assert (await _ask(api, "How many invoices do I have?"))["mode"] == "document_list"
    assert "معتمدة" in (await _ask(api, "اعرض جميع المستندات"))["answer_ar"]
    assert (await _ask(api, "Summarize my documents"))["mode"] == "document_list"
    from app.services.rag.catalog import catalog_intent
    for other in ("How many chillers are maintained?", "Summarize the termination clause", "What documents must the client provide?",
                  "Which licenses expire in 2026?", "List the payment terms"):
        assert catalog_intent(other) is None


async def test_masked_roles_do_not_see_file_names(api):
    doc_id = await _plain_contract(api)
    await api.client.post(f"/api/v1/documents/{doc_id}/approve", headers=api.admin)
    viewer = await api.user("viewer")
    for url in ("/api/v1/documents/", f"/api/v1/documents/{doc_id}", f"/api/v1/documents/{doc_id}/export"):
        r = await api.client.get(url, headers=viewer)
        assert r.status_code == 200 and "Salem" not in r.text, url
    for q in ("List all my documents", "How much notice to terminate the agreement?"):
        r = await api.client.post("/api/v1/rag/query", headers=viewer, json={"query": q})
        assert r.status_code == 200 and "Salem" not in r.text
    assert "Salem" in (await api.client.get(f"/api/v1/documents/{doc_id}", headers=api.admin)).text


async def test_model_answers_are_checked():
    from app.services.rag.providers import has_content, numbers
    assert not has_content("[1]") and has_content("60 days [1]")
    assert numbers("AED 48,000.00") == numbers("٤٨٠٠٠ درهم") == {"48000"}
    assert not numbers("within 45 days") <= numbers("60 days written notice")


async def test_redis_without_our_worker_is_not_used(monkeypatch):
    """Another project's Redis on the default port used to swallow documents."""
    import threading
    import rq
    from app.worker import queue as q
    class Queue:
        def enqueue(self, *a, **k): raise AssertionError("queued with no worker")
    class Thread:
        def __init__(self, *a, **k): pass
        def start(self): pass
    monkeypatch.setattr(q, "get_job_queue", lambda: Queue())
    monkeypatch.setattr(rq.Worker, "count", classmethod(lambda cls, **k: 0))
    monkeypatch.setattr(threading, "Thread", Thread)
    assert q.enqueue_document_job("d", "t") == "thread-d"
