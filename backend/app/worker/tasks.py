import asyncio
import io
import logging
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import bind_tenant
from app.models.document import Document, DocumentPage, ExtractedField, ValidationResult
from app.models.document_chunk import DocumentChunk
from app.models.document_type import DocumentType
from app.models.tenant import Tenant
from app.pipeline.preprocessor import ImagePreprocessor, map_box_to_original
from app.pipeline.validator import run_validation_rules
from app.schemas.document_type import STANDARD_TYPE_CODES
from app.services.audit_service import log_audit_event
from app.services.document_text_extractor import get_document_page_count
from app.services.document_type_service import ensure_default_document_types
from app.services.event_bus import event_bus
from app.services.model_engine.base import BoundingBox
from app.services.model_engine.factory import get_model_provider
from app.services.rag.chunker import _get_coord, chunk_document_tokens, chunk_text_fallback
from app.services.document_text_extractor import extract_structured_pages_text
from app.services.rag.arabic_ocr import repair_backwards_arabic
from app.services.rag.whole_document import table_summaries
from app.services.rag.providers import get_default_embedding_provider
from app.services.rag.retriever import store_pgvectors
from app.services.storage_service import storage_service

logger = logging.getLogger("worker_task")

# About what the embedding model reads (128 sub-word tokens); neighbours overlap by CHUNK_OVERLAP words
CHUNK_WORDS = 70  # about 115 tokens: the embedding model reads at most 128
CHUNK_OVERLAP = 20
TYPE_MISMATCH_CONFIDENCE = 0.85


def _frame_count(content: bytes) -> int:
    try:
        from PIL import Image
        with Image.open(io.BytesIO(content)) as img:
            return int(getattr(img, "n_frames", 1))
    except Exception:
        return 1


def _prepare(raw: bytes, mime_type: str, provider) -> tuple[bytes, Dict[str, Any]]:
    """Single images are cleaned here; PDFs, Office/text and multi-frame images are handled per page by the adapter."""
    if not (mime_type or "").startswith("image/") or _frame_count(raw) > 1:
        return raw, {"transforms": []}
    if hasattr(provider, "prepare_image"):
        # Reads the page once; the provider keeps that result for the steps below
        return provider.prepare_image(raw)
    return ImagePreprocessor.preprocess_image(raw)


def _map_box(box: Optional[BoundingBox], transforms: list) -> Optional[BoundingBox]:
    if box is None or not transforms:
        return box
    x, y, w, h = map_box_to_original(box.x, box.y, box.width, box.height, transforms)
    return BoundingBox(x=round(x, 4), y=round(y, 4), width=round(max(0.001, w), 4), height=round(max(0.001, h), 4))


def _is_plain_document(pages, confidence: float) -> bool:
    """Clearly legible running text, as opposed to a scan that could not be read or classified."""
    words = sum(1 for p in pages for b in p.blocks if len(b["text"]) >= 2)
    return words >= 20 and confidence >= 0.75


def _retries_left() -> int:
    try:
        from rq import get_current_job
        job = get_current_job()
        return int(job.retries_left or 0) if job else 0
    except Exception:
        return 0


async def _clear_derived(db: AsyncSession, document_id: str) -> None:
    for model in (ExtractedField, DocumentPage, DocumentChunk, ValidationResult):
        await db.execute(delete(model).where(model.document_id == document_id))
    await db.flush()


async def _index_chunks(db: AsyncSession, doc: Document, chunks: List[Dict[str, Any]]) -> None:
    if not chunks:
        return
    embedder = get_default_embedding_provider()
    vectors = await asyncio.to_thread(embedder.embed_texts, [c["chunk_text"] for c in chunks])
    for ch, vector in zip(chunks, vectors):
        db.add(DocumentChunk(
            document_id=doc.id,
            tenant_id=doc.tenant_id,
            page_number=ch["page_number"],
            chunk_index=ch["chunk_index"],
            chunk_text=ch["chunk_text"],
            chunk_text_normalized=ch["chunk_text_normalized"],
            bounding_box=ch["bounding_box"],
            embedding=vector,
            token_count=ch["token_count"],
        ))
    await db.flush()
    await store_pgvectors(db, doc.id)


def _page_chunks(pages, transforms: list) -> List[Dict[str, Any]]:
    chunks: List[Dict[str, Any]] = []
    for p in pages:
        blocks = [{"text": b["text"], "box": _map_box(b.get("box"), transforms)} for b in p.blocks]
        # Arabic that OCR read backwards is put right for search (fields are extracted separately)
        line_ids, line, prev = [], 0, None
        for b in blocks:
            box = b["box"]
            if box and prev and abs(_get_coord(box, "y") - _get_coord(prev, "y")) > 0.5 * max(_get_coord(prev, "height"), 0.004):
                line += 1
            line_ids.append(line)
            prev = box or prev
        repaired = repair_backwards_arabic([b["text"] for b in blocks], line_ids)
        # Words move only within their line, and chunks end at line ends, so each chunk's box is unchanged
        blocks = [{"text": text, "box": b["box"]} for text, b in zip(repaired, blocks)]
        chunks.extend(chunk_document_tokens(
            blocks, target_chunk_tokens=CHUNK_WORDS, page_number=p.page_number, overlap=CHUNK_OVERLAP
        ))
    return chunks


def _table_summary_chunks(content: bytes, doc: Document, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Exact column totals for spreadsheets and CSV files, indexed next to the table itself."""
    try:
        pages = extract_structured_pages_text(content, mime_type=doc.mime_type, filename=doc.file_name or "")
    except Exception:
        return []
    if not pages:
        return []
    last_page = max((c.get("page_number", 1) for c in chunks), default=1)
    next_index = 1 + max((c.get("chunk_index", 0) for c in chunks if c.get("page_number", 1) == last_page), default=-1)
    out: List[Dict[str, Any]] = []
    for summary in table_summaries(pages):
        out.extend(chunk_text_fallback(summary, target_words=CHUNK_WORDS, page_number=last_page))
    for i, chunk in enumerate(out):
        chunk["chunk_index"] = next_index + i  # after the table, in reading order
    return out


async def reindex_document(document_id: str, tenant_id: str, db: AsyncSession) -> int:
    """
    Rebuilds only the search chunks and embeddings of a document, from its stored file.
    Status, approval, fields and corrections are left exactly as they are. Returns the chunk count.
    """
    await bind_tenant(db, tenant_id)
    doc = (await db.execute(
        select(Document).where(and_(Document.id == document_id, Document.tenant_id == tenant_id))
    )).scalar_one_or_none()
    if not doc:
        return 0
    raw_bytes = await asyncio.to_thread(storage_service.get_document_bytes, doc.storage_path)
    provider = get_model_provider()
    processed, meta = await asyncio.to_thread(_prepare, raw_bytes, doc.mime_type, provider)
    if not hasattr(provider, "_get_document_tokens_and_pages"):
        return 0
    _, pages, _ = await asyncio.to_thread(
        provider._get_document_tokens_and_pages, processed, doc.mime_type, doc.file_name or ""
    )
    chunks = _page_chunks(pages, meta.get("transforms") or [])
    chunks += _table_summary_chunks(raw_bytes, doc, chunks)
    if not chunks:
        fields = (await db.execute(select(ExtractedField).where(ExtractedField.document_id == doc.id))).scalars().all()
        lines = [f"{f.field_name}: {f.corrected_value or f.value}" for f in fields if (f.corrected_value or f.value)]
        chunks = chunk_text_fallback(" \n ".join(lines), target_words=30, page_number=1)
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    await _index_chunks(db, doc, chunks)
    await db.commit()
    return len(chunks)


async def _run_pipeline_core(document_id: str, tenant_id: str, db: AsyncSession) -> Optional[Document]:
    await bind_tenant(db, tenant_id)
    stmt = select(Document).where(and_(Document.id == document_id, Document.tenant_id == tenant_id))
    doc = (await db.execute(stmt)).scalar_one_or_none()
    if not doc:
        logger.error(f"Document {document_id} for tenant {tenant_id} not found.")
        return None

    started = time.perf_counter()
    doc.status = "processing"
    await db.commit()

    async def emit(stage: str, status: str, pct: int, duration: float = 0.0, details: Optional[dict] = None):
        await event_bus.emit_event(
            tenant_id=tenant_id, document_id=document_id, stage=stage, status=status,
            stage_duration_ms=duration, progress_pct=pct, details=details,
        )

    await emit("preprocessing", "processing", 15, details={"file_name": doc.file_name})

    try:
        # 1. Load and prepare
        raw_bytes = await asyncio.to_thread(storage_service.get_document_bytes, doc.storage_path)
        t0 = time.perf_counter()
        provider = get_model_provider()
        processed, meta = await asyncio.to_thread(_prepare, raw_bytes, doc.mime_type, provider)
        transforms = meta.get("transforms") or []
        await emit("ocr", "processing", 40, (time.perf_counter() - t0) * 1000)

        # 2. Read text once (cached in the provider for classification and extraction)
        t0 = time.perf_counter()
        if hasattr(provider, "_get_document_tokens_and_pages"):
            await asyncio.to_thread(
                provider._get_document_tokens_and_pages, processed, doc.mime_type, doc.file_name or ""
            )
        classification = await provider.classify_document(processed, doc.file_name)
        doc.language_detected = classification.language

        # 3. Resolve the document type
        await ensure_default_document_types(db, doc.tenant_id)
        doc_type: Optional[DocumentType] = None
        if doc.document_type_id:
            doc_type = await db.get(DocumentType, doc.document_type_id)
        elif classification.document_type_code != "unknown":
            doc_type = (
                await db.execute(
                    select(DocumentType).where(
                        DocumentType.tenant_id == doc.tenant_id,
                        DocumentType.code == classification.document_type_code,
                        DocumentType.is_active == True,
                    )
                )
            ).scalar_one_or_none()
            if doc_type:
                doc.document_type_id = doc_type.id

        type_code = doc_type.code if doc_type else "unknown"
        schema_def = (doc_type.schema_definition or {}) if doc_type else {}

        # 4. Extract
        extraction = await provider.extract_fields(
            document_bytes=processed, document_type_code=type_code, schema_definition=schema_def
        )
        fields = extraction.fields if doc_type else []
        await emit("parsing", "processing", 70, (time.perf_counter() - t0) * 1000, {"fields_extracted": len(fields)})

        # 5. Replace derived data
        await _clear_derived(db, doc.id)
        page_total = max(
            len(extraction.pages),
            await asyncio.to_thread(get_document_page_count, raw_bytes, doc.mime_type, doc.file_name or ""),
        )
        sizes = {p.page_number: p for p in extraction.pages}
        for number in range(1, page_total + 1):
            p = sizes.get(number)
            db.add(DocumentPage(
                document_id=doc.id, tenant_id=doc.tenant_id, page_number=number, image_path=doc.storage_path,
                width=p.width if p else 1000, height=p.height if p else 1400,
            ))
        for f in fields:
            box = _map_box(f.bounding_box, transforms)
            f.bounding_box = box
            db.add(ExtractedField(
                document_id=doc.id, tenant_id=doc.tenant_id, field_name=f.field_name,
                value=f.value[:1000] if f.value else f.value,
                raw_value=f.raw_value[:1000] if f.raw_value else f.raw_value,
                confidence=f.confidence, page_number=f.page_number,
                bounding_box=box.model_dump() if box else None,
            ))

        # 6. Index for search
        chunks = _page_chunks(extraction.pages, transforms)
        chunks += _table_summary_chunks(raw_bytes, doc, chunks)
        if not chunks:
            lines = [f"{f.field_name}: {f.value}" for f in fields if f.value]
            chunks = chunk_text_fallback(" \n ".join(lines), target_words=30, page_number=1)
        await _index_chunks(db, doc, chunks)

        # 7. Validate
        t0 = time.perf_counter()
        await emit("validating", "processing", 85)
        outcomes = run_validation_rules(type_code, fields, schema_def) if doc_type else []

        def fail(rule: str, message: str, severity: str = "error"):
            outcomes.append({"rule_name": rule, "passed": False, "severity": severity, "message": message})

        if not doc_type and _is_plain_document(extraction.pages, getattr(provider, "mean_confidence", 0.0)):
            # Contracts, letters, reports: no fields to check, but useful for search once a person has looked
            fail(
                "UNSTRUCTURED_DOCUMENT",
                "No standard form recognised. Approve to make its text searchable, or choose a type and reprocess.",
                "warning",
            )
        elif not doc_type:
            fail("DOCUMENT_TYPE_CLASSIFICATION", "Document type not recognised. Choose a type and reprocess.")
        elif not any(f.value for f in fields):
            fail("NO_FIELDS_EXTRACTED", "No field values could be read from this document.")
        if (
            doc_type
            and type_code in STANDARD_TYPE_CODES
            and classification.document_type_code not in ("unknown", type_code)
            and classification.confidence >= TYPE_MISMATCH_CONFIDENCE
        ):
            fail(
                "DOCUMENT_TYPE_MISMATCH",
                f"The content looks like '{classification.document_type_code}', not '{type_code}'.",
                "warning",
            )
        skipped = getattr(provider, "skipped_ocr_pages", 0)
        if skipped:
            fail("OCR_PAGE_LIMIT", f"{skipped} scanned page(s) beyond the OCR limit were not read.", "warning")

        for o in outcomes:
            db.add(ValidationResult(
                document_id=doc.id, tenant_id=doc.tenant_id, rule_name=o["rule_name"][:100],
                passed=o["passed"], severity=o["severity"], message=o["message"][:500],
            ))

        # 8. Approve automatically only when there is something to approve and nothing to question
        has_errors = any(not o["passed"] and o["severity"] == "error" for o in outcomes)
        all_passed = all(o["passed"] for o in outcomes)
        doc.confidence_score = extraction.overall_confidence if doc_type else classification.confidence
        auto_approve = bool(doc_type) and all_passed and any(f.value for f in fields)
        doc.status = "approved" if auto_approve else "needs_review"

        total_ms = round((time.perf_counter() - started) * 1000, 2)
        await log_audit_event(
            db=db, tenant_id=doc.tenant_id, actor_id="system_worker", actor_email="worker@pipeline.local",
            actor_role="system", action="DOCUMENT_PROCESSED", entity_type="document", entity_id=doc.id,
            details={
                "status": doc.status,
                "confidence": doc.confidence_score,
                "validation_errors": has_errors,
                "processing_ms": total_ms,
                "backend_used": getattr(provider, "backend_name", "local"),
            },
        )
        await db.commit()
        await db.refresh(doc)

        await emit(
            doc.status, doc.status, 100, (time.perf_counter() - t0) * 1000,
            {"total_processing_ms": total_ms, "confidence": doc.confidence_score, "has_validation_errors": has_errors},
        )

        # 9. Notify after the approval is durable
        if auto_approve:
            try:
                from app.services.webhook_service import dispatch_document_approved_webhook
                tenant = await db.get(Tenant, doc.tenant_id)
                await dispatch_document_approved_webhook(
                    tenant_id=doc.tenant_id,
                    document_id=doc.id,
                    document_data={
                        "file_name": doc.file_name,
                        "status": "approved",
                        "confidence_score": doc.confidence_score,
                        "fields": {f.field_name: f.value for f in fields},
                    },
                    webhook_url=tenant.webhook_url if tenant else None,
                )
            except Exception as wh_err:
                logger.warning(f"Auto-approve webhook error: {type(wh_err).__name__}")
        return doc

    except Exception as e:
        logger.exception(f"Pipeline error processing document {document_id}")
        await db.rollback()
        will_retry = _retries_left() > 0
        status = "queued" if will_retry else "failed"
        try:
            failed_doc = (await db.execute(stmt)).scalar_one_or_none()
            if failed_doc:
                failed_doc.status = status
                await log_audit_event(
                    db=db, tenant_id=tenant_id, actor_id="system_worker", actor_email="worker@pipeline.local",
                    actor_role="system", action="DOCUMENT_PROCESS_RETRY" if will_retry else "DOCUMENT_PROCESS_FAILED",
                    entity_type="document", entity_id=document_id, details={"error": type(e).__name__},
                )
                await db.commit()
        except Exception as save_err:
            logger.error(f"Failed to record status in DB: {save_err}")
            await db.rollback()
        await emit(
            status, status, 5 if will_retry else 100, (time.perf_counter() - started) * 1000,
            {"error": "Processing failed"},
        )
        # Re-raise so RQ can retry
        raise


async def process_document_pipeline(
    document_id: str,
    tenant_id: str,
    db: Optional[AsyncSession] = None
) -> Optional[Document]:
    """Runs the pipeline with the given session, or with a dedicated worker engine."""
    if db is not None:
        return await _run_pipeline_core(document_id, tenant_id, db)

    from app.core.database import create_worker_engine, create_worker_sessionmaker
    worker_engine = create_worker_engine()
    worker_session_maker = create_worker_sessionmaker(worker_engine)
    try:
        async with worker_session_maker() as session:
            return await _run_pipeline_core(document_id, tenant_id, session)
    finally:
        await worker_engine.dispose()
