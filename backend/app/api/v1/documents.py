import csv
import hashlib
import io
import json
import os
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, delete, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.file_validator import validate_file_size, validate_magic_bytes
from app.core.rbac import Permission, must_mask_pii
from app.core.security import mask_pii_value, public_file_name
from app.api.deps import require_permission, require_stream_permission, AuthenticatedActor
from app.models.audit import AuditLog
from app.models.base import generate_uuid
from app.models.document import Document, DocumentPage, ExtractedField, ValidationResult
from app.models.document_chunk import DocumentChunk
from app.models.document_type import DocumentType
from app.models.tenant import Tenant
from app.pipeline.validator import run_validation_rules
from app.schemas.document import (
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentPageResponse,
    DocumentResponse,
    DocumentStatsResponse,
    ExtractedFieldResponse,
    FieldCorrectionRequest,
    RejectDocumentRequest,
    ReprocessRequest,
)
from app.schemas.document_type import STANDARD_TYPE_CODES
from app.services.audit_service import log_audit_event
from app.services.document_text_extractor import get_document_page_count, render_document_page_png
from app.services.document_type_service import ensure_default_document_types
from app.services.event_bus import event_bus
from app.services.model_engine.base import ExtractedFieldData
from app.services.retention_service import run_retention_policy_sweep
from app.services.storage_service import storage_service
from app.services.webhook_service import dispatch_document_approved_webhook

router = APIRouter(prefix="/documents", tags=["Documents Management"])

# Stages at which the UI polls: auditing each poll would drown the log
IN_PROGRESS = ("queued", "processing")


async def _get_document(db: AsyncSession, actor: AuthenticatedActor, document_id: str) -> Document:
    stmt = select(Document).where(and_(Document.id == document_id, Document.tenant_id == actor.tenant_id))
    doc = (await db.execute(stmt)).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return doc


async def _resolve_type(db: AsyncSession, tenant_id: str, code: str) -> DocumentType:
    if code in STANDARD_TYPE_CODES:
        await ensure_default_document_types(db, tenant_id)
    dt = (
        await db.execute(
            select(DocumentType).where(
                DocumentType.tenant_id == tenant_id, DocumentType.code == code, DocumentType.is_active == True
            )
        )
    ).scalar_one_or_none()
    if not dt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown or inactive document type '{code}'"
        )
    return dt


async def _audit(db: AsyncSession, request: Request, actor: AuthenticatedActor, action: str, document_id: str,
                 details: Optional[dict] = None, entity_type: str = "document") -> None:
    await log_audit_event(
        db=db,
        tenant_id=actor.tenant_id,
        actor_id=actor.id,
        actor_email=actor.email,
        actor_role=actor.role,
        action=action,
        entity_type=entity_type,
        entity_id=document_id,
        ip_address=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent", "unknown"),
        details=details,
    )


async def _read_file(doc: Document) -> bytes:
    try:
        return await run_in_threadpool(storage_service.get_document_bytes, doc.storage_path)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The stored file is missing")


def _shown_name(actor: AuthenticatedActor, doc: Document) -> str:
    return public_file_name(doc.id, doc.file_name) if must_mask_pii(actor.role) else doc.file_name


def _shown_event(actor: AuthenticatedActor, event: dict) -> dict:
    details = event.get("details")
    if must_mask_pii(actor.role) and isinstance(details, dict) and "file_name" in details:
        name = public_file_name(event.get("document_id", ""), str(details["file_name"]))
        return {**event, "details": {**details, "file_name": name}}
    return event


def _require_unmasked(actor: AuthenticatedActor) -> None:
    """The original image shows every personal value, so masked roles cannot open it."""
    if must_mask_pii(actor.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role sees masked data only, so the original document is not available"
        )

async def _enqueue(doc: Document, db: AsyncSession) -> None:
    from app.worker import queue as worker_queue
    job_id = await run_in_threadpool(worker_queue.enqueue_document_job, doc.id, doc.tenant_id)
    if job_id is None and settings.ENVIRONMENT.lower() == "production":
        doc.status = "failed"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The processing queue is unavailable. The document was stored; reprocess it later."
        )
    await event_bus.emit_event(
        tenant_id=doc.tenant_id, document_id=doc.id, stage="queued", status="queued", progress_pct=5,
        details={"file_name": doc.file_name},
    )


async def _find_duplicate(db: AsyncSession, tenant_id: str, content: bytes, digest: str) -> Optional[Document]:
    """
    A document in this workspace with exactly the same bytes, unless it was rejected (re-submitting after a
    rejection is allowed). Uploads from before fingerprints existed are fingerprinted here when their size matches.
    """
    rows = (await db.execute(
        select(Document).where(
            Document.tenant_id == tenant_id,
            Document.status != "rejected",
            (Document.content_sha256 == digest)
            | (Document.content_sha256.is_(None) & (Document.file_size == len(content))),
        )
    )).scalars().all()
    for doc in rows:
        if doc.content_sha256 is None:
            try:
                stored = await run_in_threadpool(storage_service.get_document_bytes, doc.storage_path)
            except Exception:
                continue
            doc.content_sha256 = hashlib.sha256(stored).hexdigest()
        if doc.content_sha256 == digest:
            return doc
    return None


@router.post("/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    document_type_code: Optional[str] = Form(None),
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_UPLOAD)),
    db: AsyncSession = Depends(get_db)
):
    """
    Ingests and stores business documents into sovereign S3 storage.
    Validates file content by magic bytes and size ceiling.
    Enforces tenant isolation and records immutable audit event.
    """
    # 1. Read and validate content (check size while reading chunks)
    chunk_size = 1024 * 1024  # 1MB
    chunks = []
    total_size = 0
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded file exceeds maximum permissible size limit of {settings.MAX_UPLOAD_SIZE_MB}MB"
            )
        chunks.append(chunk)
    content = b"".join(chunks)

    validate_file_size(len(content))
    verified_mime = await run_in_threadpool(validate_magic_bytes, content, file.filename)

    digest = hashlib.sha256(content).hexdigest()
    existing = await _find_duplicate(db, actor.tenant_id, content, digest)
    if existing is not None:
        await db.commit()  # keep fingerprints worked out for older uploads
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": f'This file is already in the workspace as "{existing.file_name}".',
                "message_ar": f'هذا الملف موجود بالفعل باسم "{existing.file_name}".',
                "existing_document_id": existing.id,
                "existing_status": existing.status,
            },
        )

    # 2. Resolve document type if specified ("auto" triggers classification)
    doc_type_id = None
    normalized_type_code = (document_type_code or "").strip()
    if normalized_type_code and normalized_type_code.lower() != "auto":
        doc_type_id = (await _resolve_type(db, actor.tenant_id, normalized_type_code)).id

    # 3. Store the file, then record it
    doc_id = generate_uuid()
    raw_filename = file.filename or f"upload_{doc_id}"
    cleaned_basename = os.path.basename(raw_filename.replace("\\", "/"))
    if not cleaned_basename or cleaned_basename in [".", ".."]:
        cleaned_basename = f"upload_{doc_id}"
    if len(cleaned_basename) > 255:
        stem, ext = os.path.splitext(cleaned_basename)
        cleaned_basename = stem[:255 - len(ext)] + ext

    storage_path = await run_in_threadpool(
        storage_service.upload_document_file,
        tenant_id=actor.tenant_id,
        document_id=doc_id,
        filename=cleaned_basename,
        content=content,
        mime_type=verified_mime
    )

    new_doc = Document(
        id=doc_id,
        tenant_id=actor.tenant_id,
        document_type_id=doc_type_id,
        file_name=cleaned_basename,
        file_size=len(content),
        content_sha256=digest,
        mime_type=verified_mime,
        storage_path=storage_path,
        status="queued",
        uploaded_by=actor.id
    )
    db.add(new_doc)
    await db.flush()

    # 4. Record the audit event
    await _audit(db, request, actor, "DOCUMENT_UPLOAD", doc_id, {
        "file_name": cleaned_basename,
        "file_size": len(content),
        "mime_type": verified_mime,
        "document_type_code": document_type_code,
    })
    try:
        await db.commit()
    except Exception:
        # Do not leave an orphaned file behind
        await run_in_threadpool(storage_service.delete_document_artifacts, actor.tenant_id, doc_id, storage_path)
        raise
    await db.refresh(new_doc)

    # 5. Enqueue background extraction
    await _enqueue(new_doc, db)

    return DocumentResponse(
        id=new_doc.id,
        tenant_id=new_doc.tenant_id,
        document_type_id=new_doc.document_type_id,
        document_type_code=document_type_code,
        file_name=new_doc.file_name,
        file_size=new_doc.file_size,
        mime_type=new_doc.mime_type,
        status=new_doc.status,
        confidence_score=new_doc.confidence_score,
        language_detected=new_doc.language_detected,
        created_at=new_doc.created_at,
        updated_at=new_doc.updated_at
    )

@router.get("", response_model=DocumentListResponse, include_in_schema=False)
@router.get("/", response_model=DocumentListResponse)
async def list_documents(
    status: Optional[str] = Query(None),
    document_type_code: Optional[str] = Query(None),
    from_date: Optional[datetime] = Query(None),
    to_date: Optional[datetime] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Lists documents with query-level tenant isolation and filtering."""
    conditions = [Document.tenant_id == actor.tenant_id]

    if status:
        conditions.append(Document.status == status)
    if from_date:
        conditions.append(Document.created_at >= from_date)
    if to_date:
        conditions.append(Document.created_at <= to_date)
    if document_type_code:
        dt_stmt = select(DocumentType.id).where(
            and_(DocumentType.tenant_id == actor.tenant_id, DocumentType.code == document_type_code)
        )
        dt_res = await db.execute(dt_stmt)
        dt_id = dt_res.scalar_one_or_none()
        if dt_id:
            conditions.append(Document.document_type_id == dt_id)
        else:
            return DocumentListResponse(total=0, documents=[])

    # Count total
    count_stmt = select(func.count(Document.id)).where(and_(*conditions))
    total_res = await db.execute(count_stmt)
    total = total_res.scalar() or 0

    # Query page with document_type_code and page_count
    page_count_sq = (
        select(DocumentPage.document_id, func.count(DocumentPage.id).label("page_count"))
        .where(DocumentPage.tenant_id == actor.tenant_id)
        .group_by(DocumentPage.document_id)
        .subquery()
    )

    stmt = (
        select(Document, DocumentType.code, func.coalesce(page_count_sq.c.page_count, 1))
        .outerjoin(DocumentType, Document.document_type_id == DocumentType.id)
        .outerjoin(page_count_sq, Document.id == page_count_sq.c.document_id)
        .where(and_(*conditions))
        .order_by(desc(Document.created_at))
        .limit(limit)
        .offset(offset)
    )
    res = await db.execute(stmt)
    rows = res.all()

    return DocumentListResponse(
        total=total,
        documents=[
            DocumentResponse(
                id=d.id,
                tenant_id=d.tenant_id,
                document_type_id=d.document_type_id,
                document_type_code=code,
                file_name=_shown_name(actor, d),
                file_size=d.file_size,
                mime_type=d.mime_type,
                status=d.status,
                confidence_score=d.confidence_score,
                language_detected=d.language_detected,
                page_count=int(p_count or 1),
                created_at=d.created_at,
                updated_at=d.updated_at
            )
            for d, code, p_count in rows
        ]
    )

@router.get("/stats", response_model=DocumentStatsResponse)
async def document_stats(
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Real totals for the dashboard, measured from documents and processing audit events."""
    by_status = dict((await db.execute(
        select(Document.status, func.count(Document.id))
        .where(Document.tenant_id == actor.tenant_id).group_by(Document.status)
    )).all())
    by_type = {code or "unknown": n for code, n in (await db.execute(
        select(DocumentType.code, func.count(Document.id))
        .select_from(Document)
        .outerjoin(DocumentType, Document.document_type_id == DocumentType.id)
        .where(Document.tenant_id == actor.tenant_id).group_by(DocumentType.code)
    )).all()}
    logs = (await db.execute(
        select(AuditLog.entity_id, AuditLog.details)
        .where(AuditLog.tenant_id == actor.tenant_id, AuditLog.action == "DOCUMENT_PROCESSED")
        .order_by(desc(AuditLog.created_at)).limit(1000)
    )).all()
    latest = {}
    for entity_id, details in logs:
        latest.setdefault(entity_id, details or {})
    auto_approved = sum(1 for d in latest.values() if d.get("status") == "approved")
    times = sorted(d["processing_ms"] for d in latest.values() if isinstance(d.get("processing_ms"), (int, float)))
    return DocumentStatsResponse(
        total=sum(by_status.values()),
        by_status=by_status,
        by_type=by_type,
        auto_approved=auto_approved,
        processed=len(latest),
        straight_through_rate=round(auto_approved / len(latest), 4) if latest else None,
        p95_processing_ms=times[min(len(times) - 1, int(len(times) * 0.95))] if times else None,
    )

# Place /events routes BEFORE /{id} routes to prevent router shadowing
@router.get("/events/stream")
@router.get("/events")
async def stream_tenant_events(
    request: Request,
    actor: AuthenticatedActor = Depends(require_stream_permission(Permission.DOCUMENT_VIEW)),
):
    """
    Server-Sent Events (SSE) stream for all pipeline events belonging to the current tenant.
    Enforces strict tenant isolation: users never receive another tenant's events.
    """
    import asyncio

    async def event_generator():
        yield ": connected\n\n"
        try:
            async for evt in event_bus.subscribe_tenant(actor.tenant_id):
                if await request.is_disconnected():
                    break
                data = json.dumps(_shown_event(actor, evt), ensure_ascii=False)
                yield f"data: {data}\n\n"
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )

@router.get("/{id}", response_model=DocumentDetailResponse)
async def get_document(
    id: str,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Retrieves document details, extracted fields, pages, and validation errors."""
    doc = await _get_document(db, actor, id)

    async def children(model, *order):
        stmt = select(model).where(and_(model.document_id == id, model.tenant_id == actor.tenant_id))
        return (await db.execute(stmt.order_by(*order) if order else stmt)).scalars().all()

    fields = await children(ExtractedField)
    pages = await children(DocumentPage, DocumentPage.page_number)
    validations = await children(ValidationResult)

    if pages:
        page_items = [DocumentPageResponse.model_validate(p) for p in pages]
    else:
        # Not processed yet: report pages without writing them, the pipeline owns those rows
        try:
            content = await _read_file(doc)
            count = await run_in_threadpool(get_document_page_count, content, doc.mime_type, doc.file_name or "")
        except Exception:
            count = 1
        page_items = [
            DocumentPageResponse(id=f"{doc.id}-{n}", page_number=n, width=1000, height=1400)
            for n in range(1, count + 1)
        ]

    if doc.status not in IN_PROGRESS:
        await _audit(db, request, actor, "DOCUMENT_VIEW", id)
        await db.commit()

    doc_type_code = None
    if doc.document_type_id:
        dt_res = await db.execute(select(DocumentType.code).where(DocumentType.id == doc.document_type_id))
        doc_type_code = dt_res.scalar_one_or_none()

    should_mask = must_mask_pii(actor.role)

    response_fields = []
    for f in fields:
        f_val = f.value
        f_raw = f.raw_value
        f_corr = f.corrected_value
        if should_mask:
            f_val = mask_pii_value(f.field_name, f.value) if f.value else f.value
            f_raw = mask_pii_value(f.field_name, f.raw_value) if f.raw_value else f.raw_value
            f_corr = mask_pii_value(f.field_name, f.corrected_value) if f.corrected_value else f.corrected_value
        response_fields.append(
            ExtractedFieldResponse(
                id=f.id,
                field_name=f.field_name,
                value=f_val,
                raw_value=f_raw,
                confidence=f.confidence,
                page_number=f.page_number,
                bounding_box=f.bounding_box,
                is_corrected=f.is_corrected,
                corrected_value=f_corr,
                corrected_at=f.corrected_at
            )
        )

    return DocumentDetailResponse(
        id=doc.id,
        tenant_id=doc.tenant_id,
        document_type_id=doc.document_type_id,
        document_type_code=doc_type_code,
        file_name=_shown_name(actor, doc),
        file_size=doc.file_size,
        mime_type=doc.mime_type,
        status=doc.status,
        confidence_score=doc.confidence_score,
        language_detected=doc.language_detected,
        page_count=len(page_items),
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        extracted_fields=response_fields,
        pages=page_items,
        validation_results=validations
    )

@router.get("/{id}/file")
async def get_document_file(
    id: str,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Streams the original document. Not available to roles that see masked data."""
    _require_unmasked(actor)
    doc = await _get_document(db, actor, id)
    content = await _read_file(doc)
    await _audit(db, request, actor, "DOCUMENT_DOWNLOAD", id, {"file_name": doc.file_name, "size": len(content)})
    await db.commit()

    ascii_filename = re.sub(r'[^\x20-\x7E]|["\\\\]', "_", doc.file_name)
    encoded_filename = urllib.parse.quote(doc.file_name, safe="")
    return Response(
        content=content,
        media_type=doc.mime_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_filename}\"; filename*=UTF-8''{encoded_filename}",
            "X-Content-Type-Options": "nosniff",
        }
    )

@router.get("/{id}/preview")
async def get_document_preview(
    id: str,
    page: int = Query(1, ge=1, le=5000),
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Renders a document page as PNG. Not available to roles that see masked data."""
    _require_unmasked(actor)
    doc = await _get_document(db, actor, id)
    content = await _read_file(doc)
    try:
        png_bytes, _, _ = await run_in_threadpool(
            render_document_page_png, content, page, doc.mime_type, doc.file_name or ""
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unable to render preview for this document"
        )
    return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "private, no-store"})

@router.post("/{id}/reprocess", response_model=DocumentResponse)
async def reprocess_document(
    id: str,
    payload: ReprocessRequest,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_REVIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Runs extraction again, optionally with a chosen document type. Replaces fields and corrections."""
    doc = await _get_document(db, actor, id)
    if doc.status not in ("needs_review", "failed", "rejected"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reprocess a document with status '{doc.status}'."
        )
    previous = doc.status
    code = (payload.document_type_code or "").strip()
    if code.lower() == "auto":
        doc.document_type_id = None
    elif code:
        doc.document_type_id = (await _resolve_type(db, actor.tenant_id, code)).id
    doc.status = "queued"
    await _audit(db, request, actor, "DOCUMENT_REPROCESS", id, {"previous_status": previous, "document_type_code": code or None})
    await db.commit()
    await db.refresh(doc)
    await _enqueue(doc, db)
    type_code = None
    if doc.document_type_id:
        type_code = (await db.execute(select(DocumentType.code).where(DocumentType.id == doc.document_type_id))).scalar_one_or_none()
    return DocumentResponse(
        id=doc.id, tenant_id=doc.tenant_id, document_type_id=doc.document_type_id, document_type_code=type_code,
        file_name=doc.file_name, file_size=doc.file_size, mime_type=doc.mime_type, status=doc.status,
        confidence_score=doc.confidence_score, language_detected=doc.language_detected,
        created_at=doc.created_at, updated_at=doc.updated_at,
    )

@router.delete("/{id}")
async def delete_document(
    id: str,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_DELETE)),
    db: AsyncSession = Depends(get_db)
):
    """
    Hard-deletes the stored file and all derived data, keeping only the audit record.
    If the file cannot be removed nothing is deleted, so the audit log never claims a false erasure.
    """
    doc = await _get_document(db, actor, id)
    file_name = doc.file_name
    try:
        await run_in_threadpool(storage_service.delete_document_artifacts, actor.tenant_id, id, doc.storage_path)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The stored file could not be deleted, so the document was kept. Please try again."
        )

    for model in (DocumentChunk, ExtractedField, ValidationResult, DocumentPage):
        await db.execute(delete(model).where(model.document_id == id))
    await db.execute(delete(Document).where(Document.id == id, Document.tenant_id == actor.tenant_id))
    await _audit(db, request, actor, "DOCUMENT_DELETE", id, {"file_name": file_name, "hard_deleted": True})
    await db.commit()
    return {"status": "deleted", "id": id, "file_name": file_name}

@router.post("/retention/sweep")
async def trigger_retention_sweep(
    actor: AuthenticatedActor = Depends(require_permission(Permission.RETENTION_MANAGE)),
    db: AsyncSession = Depends(get_db)
):
    """Manually triggers the tenant retention policy sweep (purging caller's tenant only)."""
    result = await run_retention_policy_sweep(db, tenant_id=actor.tenant_id)
    return result

@router.patch("/{id}/fields/{field_name}", response_model=ExtractedFieldResponse)
async def correct_document_field(
    id: str,
    field_name: str,
    payload: FieldCorrectionRequest,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_REVIEW)),
    db: AsyncSession = Depends(get_db)
):
    """
    Reviewer field correction endpoint.
    Status rule: correct only from needs_review; else 409.
    Correction uses the document's real type and recalculates confidence.
    """
    doc = await _get_document(db, actor, id)

    if doc.status != "needs_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot correct field: document status is '{doc.status}'. Corrections are only permitted from 'needs_review'."
        )

    stmt = select(ExtractedField).where(
        and_(
            ExtractedField.document_id == id,
            ExtractedField.field_name == field_name,
            ExtractedField.tenant_id == actor.tenant_id
        )
    )
    res = await db.execute(stmt)
    field = res.scalar_one_or_none()
    if not field:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Field '{field_name}' not found on document {id}"
        )

    original_val = field.value
    field.is_corrected = True
    field.corrected_value = payload.corrected_value
    field.value = payload.corrected_value or None
    field.corrected_by = actor.id
    field.corrected_at = datetime.now(timezone.utc)
    field.confidence = 1.0 if field.value else 0.0  # Human reviewer verified

    # Re-evaluate validation rules for this document
    all_fields_res = await db.execute(
        select(ExtractedField).where(
            and_(ExtractedField.document_id == id, ExtractedField.tenant_id == actor.tenant_id)
        )
    )
    all_fields = all_fields_res.scalars().all()

    field_data_list = [
        ExtractedFieldData(
            field_name=f.field_name,
            value=f.value,
            raw_value=f.raw_value or "",
            confidence=f.confidence,
            page_number=f.page_number
        )
        for f in all_fields
    ]

    doc_type = await db.get(DocumentType, doc.document_type_id) if doc.document_type_id else None
    if not doc_type:
        # Without a type there are no rules to run, and existing failures must not disappear
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Choose a document type and reprocess before correcting fields."
        )
    val_outcomes = run_validation_rules(doc_type.code, field_data_list, doc_type.schema_definition or {})

    # Recalculate document overall confidence
    all_found = [f for f in all_fields if f.value is not None]
    doc.confidence_score = round(sum(f.confidence for f in all_found) / len(all_found), 2) if all_found else 0.0

    # Replace rule results; keep document-level findings a correction cannot resolve
    await db.execute(
        delete(ValidationResult).where(
            and_(
                ValidationResult.document_id == id,
                ValidationResult.tenant_id == actor.tenant_id,
                ValidationResult.rule_name.not_in(
                    ["DOCUMENT_TYPE_CLASSIFICATION", "DOCUMENT_TYPE_MISMATCH", "OCR_PAGE_LIMIT"]
                ),
            )
        )
    )
    for vo in val_outcomes:
        db.add(ValidationResult(
            document_id=id,
            tenant_id=actor.tenant_id,
            rule_name=vo["rule_name"],
            passed=vo["passed"],
            severity=vo["severity"],
            message=vo["message"]
        ))

    await _audit(db, request, actor, "FIELD_CORRECT", field.id, {
        "document_id": id,
        "field_name": field_name,
        # Masked by field, so the append-only log does not accumulate personal data
        "original_value": mask_pii_value(field_name, original_val),
        "corrected_value": mask_pii_value(field_name, payload.corrected_value),
        "reason": payload.reason,
        "recalculated_confidence": doc.confidence_score,
    }, entity_type="extracted_field")
    await db.commit()
    await db.refresh(field)

    return field

@router.post("/{id}/approve")
async def approve_document(
    id: str,
    request: Request,
    force: bool = Query(False),
    reason: Optional[str] = Query(None, max_length=500),
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_APPROVE)),
    db: AsyncSession = Depends(get_db)
):
    """
    Approves document.
    Status rules: approve only from needs_review/approved and not with failed error validations
    (unless admin force=true, audited); else 409.
    """
    doc = await _get_document(db, actor, id)

    if doc.status not in ("needs_review", "approved"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve document with status '{doc.status}'. Approvals only permitted from 'needs_review' or 'approved'."
        )

    # Check for failed error validations
    val_stmt = select(ValidationResult).where(
        and_(
            ValidationResult.document_id == id,
            ValidationResult.tenant_id == actor.tenant_id,
            ValidationResult.passed == False,
            ValidationResult.severity == "error"
        )
    )
    failed_errors = (await db.execute(val_stmt)).scalars().all()
    if failed_errors and not (force and actor.role == "admin"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve document with {len(failed_errors)} failed error validations without admin force=true."
        )

    is_forced = bool(failed_errors and force and actor.role == "admin")
    if is_forced and not (reason or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="A reason is required to override validation."
        )
    already_approved = doc.status == "approved"
    doc.status = "approved"
    await _audit(db, request, actor, "DOCUMENT_APPROVE_FORCED" if is_forced else "DOCUMENT_APPROVE", id, {
        "file_name": doc.file_name,
        "force_override": is_forced,
        "reason": reason,
        "failed_validations_count": len(failed_errors),
    })
    await db.commit()

    # Notify only once, after the approval is durable
    webhook_meta = {"dispatched": False, "reason": "already_approved"}
    if not already_approved:
        fields = (await db.execute(
            select(ExtractedField).where(
                and_(ExtractedField.document_id == id, ExtractedField.tenant_id == actor.tenant_id)
            )
        )).scalars().all()
        tenant = await db.get(Tenant, actor.tenant_id)
        webhook_meta = await dispatch_document_approved_webhook(
            tenant_id=actor.tenant_id,
            document_id=id,
            document_data={
                "file_name": doc.file_name,
                "status": "approved",
                "confidence_score": doc.confidence_score,
                "fields": {f.field_name: f.value for f in fields},
            },
            webhook_url=tenant.webhook_url if tenant else None,
        )
        await event_bus.emit_event(
            tenant_id=actor.tenant_id, document_id=id, stage="approved", status="approved", progress_pct=100
        )

    return {
        "status": "approved",
        "document_id": id,
        "force_override": is_forced,
        "webhook": {
            "dispatched": webhook_meta.get("dispatched", False),
            "reason": webhook_meta.get("reason", "no_webhook_endpoint_configured"),
            "signature": webhook_meta.get("signature"),
            "timestamp": webhook_meta.get("timestamp")
        }
    }

@router.post("/{id}/reject")
async def reject_document(
    id: str,
    payload: RejectDocumentRequest,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_APPROVE)),
    db: AsyncSession = Depends(get_db)
):
    """
    Rejects document with reason and immutable audit log.
    Status rule: reject from needs_review/approved; else 409.
    """
    doc = await _get_document(db, actor, id)

    if doc.status not in ("needs_review", "approved"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject document with status '{doc.status}'. Rejections only permitted from 'needs_review' or 'approved'."
        )

    doc.status = "rejected"
    await _audit(db, request, actor, "DOCUMENT_REJECT", id, {
        "file_name": doc.file_name,
        "rejection_reason": payload.rejection_reason,
    })
    await db.commit()
    await event_bus.emit_event(
        tenant_id=actor.tenant_id, document_id=id, stage="rejected", status="rejected", progress_pct=100
    )

    return {
        "status": "rejected",
        "document_id": id,
        "rejection_reason": payload.rejection_reason
    }

@router.get("/{id}/export")
async def export_document_data(
    id: str,
    request: Request,
    format: str = Query("json", pattern="^(json|csv)$"),
    mask_pii: Optional[bool] = Query(None),
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_EXPORT)),
    db: AsyncSession = Depends(get_db)
):
    """
    Exports extracted structured data as JSON or CSV.
    Supports PII masking option for Emirates ID and confidential data compliance.
    """
    doc = await _get_document(db, actor, id)

    fields_res = await db.execute(
        select(ExtractedField).where(
            and_(ExtractedField.document_id == id, ExtractedField.tenant_id == actor.tenant_id)
        )
    )
    fields = fields_res.scalars().all()

    # Masked roles are always masked; the tenant default applies to admins and reviewers
    tenant = await db.get(Tenant, actor.tenant_id)
    default_mask = tenant.pii_masking_default if tenant is not None else True
    if must_mask_pii(actor.role):
        if mask_pii is False:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: your role may only export masked data"
            )
        should_mask = True
    elif mask_pii is False and actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Only administrators may unmask PII during export"
        )
    else:
        should_mask = default_mask if mask_pii is None else mask_pii

    export_data = {}
    for f in fields:
        raw_val = f.value
        val = mask_pii_value(f.field_name, raw_val) if should_mask else raw_val
        export_data[f.field_name] = {
            "value": val,
            "confidence": f.confidence,
            "is_corrected": f.is_corrected,
            "page_number": f.page_number
        }

    if not should_mask:
        await _audit(db, request, actor, "PII_UNMASKED", id, {"format": format, "reason": "unmasked export"})
    await _audit(db, request, actor, "DOCUMENT_EXPORT", id, {"format": format, "mask_pii": should_mask})
    await db.commit()

    if format == "csv":
        def safe_cell(value):
            # Stops spreadsheet apps from running document text as a formula
            text = "" if value is None else str(value)
            return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["field_name", "value", "confidence", "is_corrected", "page_number"])
        for k, v in export_data.items():
            writer.writerow([safe_cell(k), safe_cell(v["value"]), v["confidence"], v["is_corrected"], v["page_number"]])
        return Response(
            # BOM so Excel reads Arabic correctly
            content=output.getvalue().encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="document_{id}_export.csv"'}
        )

    return Response(
        content=json.dumps({
            "document_id": doc.id,
            "file_name": public_file_name(doc.id, doc.file_name) if should_mask else doc.file_name,
            "status": doc.status,
            "confidence_score": doc.confidence_score,
            "pii_masked": should_mask,
            "fields": export_data
        }, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="document_{id}_export.json"'}
    )


@router.get("/{id}/events")
async def stream_document_events(
    id: str,
    request: Request,
    actor: AuthenticatedActor = Depends(require_stream_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db, scope="function")
):
    """
    Server-Sent Events (SSE) stream for a specific document.
    Enforces tenant isolation: rejects requests if document belongs to another tenant.
    """
    await _get_document(db, actor, id)
    import asyncio

    async def event_generator():
        yield ": connected\n\n"
        try:
            async for evt in event_bus.subscribe_document(actor.tenant_id, id):
                if await request.is_disconnected():
                    break
                data = json.dumps(_shown_event(actor, evt), ensure_ascii=False)
                yield f"data: {data}\n\n"
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )
