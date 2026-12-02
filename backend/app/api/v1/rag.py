import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rbac import Permission, must_mask_pii
from app.core.security import mask_pii_text
from app.api.deps import require_permission, require_stream_permission, AuthenticatedActor
from app.schemas.rag import RAGQueryRequest, RAGQueryResponse
from app.services.audit_service import log_audit_event
from app.services.rag.rag_service import rag_service

router = APIRouter(prefix="/rag", tags=["Sovereign RAG"])

SSE_HEADERS = {"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"}


def _must_mask(actor: AuthenticatedActor) -> bool:
    return actor.role != "admin"


async def _audit_query(
    db: AsyncSession, request: Request, actor: AuthenticatedActor, query: str, document_id: Optional[str],
    mode: str, citations: list
) -> None:
    await log_audit_event(
        db=db,
        tenant_id=actor.tenant_id,
        actor_id=actor.id,
        actor_email=actor.email,
        actor_role=actor.role,
        action="RAG_QUERY",
        entity_type="rag_query",
        entity_id=document_id or actor.tenant_id,
        ip_address=request.client.host if request.client else "unknown",
        user_agent=request.headers.get("user-agent", "unknown"),
        details={
            "question": mask_pii_text(query)[:500],
            "mode": mode,
            "document_ids": sorted({c["document_id"] for c in citations if c.get("document_id")}),
        },
    )
    await db.commit()


@router.post("/query", response_model=RAGQueryResponse)
async def query_documents(
    payload: RAGQueryRequest,
    request: Request,
    actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW)),
    db: AsyncSession = Depends(get_db)
):
    """Answers a question from approved documents. Masks personal data for non-admins. Audited."""
    result = await rag_service.answer_question(
        db=db,
        tenant_id=actor.tenant_id,
        query=payload.query,
        document_id=payload.document_id,
        top_k=payload.top_k,
        history=payload.history,
        mask=_must_mask(actor), hide_names=must_mask_pii(actor.role),
    )
    await _audit_query(db, request, actor, payload.query, payload.document_id, result["mode"], result["citations"])
    return result


@router.get("/info")
async def rag_info(actor: AuthenticatedActor = Depends(require_permission(Permission.DOCUMENT_VIEW))):
    """Where answers are written: tells the Ask screen whether questions leave this server."""
    return {"external_host": getattr(rag_service.generator, "external_host", None)}


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/stream")
async def stream_rag_answer(
    request: Request,
    query: str = Query(..., min_length=1, max_length=1000),
    document_id: Optional[str] = Query(None),
    actor: AuthenticatedActor = Depends(require_stream_permission(Permission.DOCUMENT_VIEW)),
    # Function scope: no database session is held while the answer streams
    db: AsyncSession = Depends(get_db, scope="function")
):
    """Server-Sent Events version of /query."""
    prepared = await rag_service.prepare(
        db=db, tenant_id=actor.tenant_id, query=query, document_id=document_id, mask=_must_mask(actor), hide_names=must_mask_pii(actor.role)
    )
    done = prepared.get("result")
    mode = done["mode"] if done else "hybrid_rag"
    citations = done["citations"] if done else prepared["citations"]
    await _audit_query(db, request, actor, query, document_id, mode, citations)

    async def events():
        confidence = done["confidence"] if done else prepared["confidence"]
        yield _sse("metadata", {"mode": mode, "citations": citations, "confidence": confidence})
        if done:
            yield _sse("message", {"answer": done["answer"], "real_time": False})
        else:
            async for item in rag_service.stream_answer(prepared):
                if item["real_time"]:
                    yield _sse("token", {"token": item["token"]})
                else:
                    yield _sse("message", {"answer": item["token"], "real_time": False})
        yield _sse("done", {"status": "complete"})

    return StreamingResponse(events(), media_type="text/event-stream", headers=SSE_HEADERS)
