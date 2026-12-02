import asyncio
import json
import logging
import math
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.services.cross_script import name_variants, same_name
from app.services.rag.arabic_normalizer import normalize_arabic_text, singular
from app.services.rag.prompt_guard import check_prompt_injection
from app.services.rag.providers import (
    RAG_STOPWORDS,
    EmbeddingProvider,
    LexicalSemanticReranker,
    LocalHashingSemanticEmbedding,
    RerankerProvider,
    get_default_embedding_provider,
)

logger = logging.getLogger("rag_retriever")

HASH_DIM = 128
VECTOR_DIM = 384
CANDIDATES = 50
RRF_K = 60


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    n1 = math.sqrt(sum(a * a for a in v1))
    n2 = math.sqrt(sum(b * b for b in v2))
    return dot / (n1 * n2) if n1 > 1e-9 and n2 > 1e-9 else 0.0


def query_terms(query: str) -> List[str]:
    stop = {normalize_arabic_text(w) for w in RAG_STOPWORDS}
    words = [w.strip("?.,!؟،:;\"'()") for w in normalize_arabic_text(query).split()]
    terms = [w for w in words if len(w) > 1 and w not in stop]
    return list(dict.fromkeys(terms or [w for w in words if w]))


class HybridRetriever:
    """
    Vector + lexical search fused with Reciprocal Rank Fusion, then reranked.
    Searches approved documents only; a document asked for by id may also be under review.
    On PostgreSQL the vector search runs in pgvector; SQLite (local development) scans in Python.
    """

    def __init__(
        self,
        embedding_provider: Optional[EmbeddingProvider] = None,
        reranker_provider: Optional[RerankerProvider] = None
    ):
        self.embedder = embedding_provider or get_default_embedding_provider()
        self.hash_embedder = LocalHashingSemanticEmbedding(dim=HASH_DIM)
        self.reranker = reranker_provider or LexicalSemanticReranker()

    def _scope(self, tenant_id: str, document_id: Optional[str]):
        statuses = ["approved", "needs_review"] if document_id else ["approved"]
        stmt = (
            select(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                Document.tenant_id == tenant_id,
                Document.status.in_(statuses),
            )
        )
        return stmt.where(DocumentChunk.document_id == document_id) if document_id else stmt

    async def _candidates(
        self, db: AsyncSession, tenant_id: str, query: str, document_id: Optional[str], query_vec: List[float]
    ) -> List[DocumentChunk]:
        scope = self._scope(tenant_id, document_id)
        if db.get_bind().dialect.name != "postgresql":
            return list((await db.execute(scope)).scalars().all())

        found: Dict[str, DocumentChunk] = {}
        if len(query_vec) == VECTOR_DIM:
            stmt = (
                scope.where(text("document_chunks.embedding_vec IS NOT NULL"))
                .order_by(text("document_chunks.embedding_vec <=> CAST(:qvec AS vector)"))
                .limit(CANDIDATES)
                .params(qvec=json.dumps(query_vec))
            )
            for ch in (await db.execute(stmt)).scalars():
                found[ch.id] = ch
        terms = sorted(query_terms(query), key=len, reverse=True)[:6]
        if terms:
            clauses = [
                DocumentChunk.chunk_text_normalized.contains(form, autoescape=True)
                for t in terms for form in {t, singular(t)}
            ]
            for ch in (await db.execute(scope.where(or_(*clauses)).limit(CANDIDATES * 4))).scalars():
                found[ch.id] = ch
        return list(found.values())

    async def retrieve(
        self,
        db: AsyncSession,
        tenant_id: str,
        query: str,
        document_id: Optional[str] = None,
        top_k: int = 5
    ) -> List[Dict[str, Any]]:
        model_vec = await asyncio.to_thread(self.embedder.embed_query, query)
        chunks = await self._candidates(db, tenant_id, query, document_id, model_vec)
        chunks = [ch for ch in chunks if not check_prompt_injection(ch.chunk_text or "")[0]]
        if not chunks:
            return []

        # Documents indexed before a model was installed keep hash vectors: compare like with like
        vectors = {len(model_vec): model_vec}
        if HASH_DIM not in vectors:
            vectors[HASH_DIM] = self.hash_embedder.embed_query(query)

        terms = set(query_terms(query))
        norm_query = normalize_arabic_text(query)
        items: List[Dict[str, Any]] = []
        for ch in chunks:
            embedding = ch.embedding or []
            norm_chunk = ch.chunk_text_normalized or normalize_arabic_text(ch.chunk_text)
            words = {w.strip("?.,!؟،:;\"'()") for w in norm_chunk.split()}
            singles = {singular(w) for w in words}
            hits = sum(
                1 for t in terms
                if t in words or singular(t) in singles or any(same_name(v, w) for v in name_variants(t) for w in words)
            )
            lexical = hits / max(1, len(terms))
            if norm_query and norm_query in norm_chunk:
                lexical += 0.5
            items.append({
                "id": ch.id,
                "document_id": ch.document_id,
                "page_number": ch.page_number,
                "chunk_text": ch.chunk_text,
                "chunk_text_normalized": norm_chunk,
                "bounding_box": ch.bounding_box,
                "vector_score": cosine_similarity(vectors.get(len(embedding), []), embedding),
                # Hash vectors only capture spelling, so they must not count as meaning
                "semantic": len(embedding) not in (0, HASH_DIM),
                "lexical_score": lexical,
                "rrf_score": 0.0,
            })

        for key in ("vector_score", "lexical_score"):
            for rank, item in enumerate(sorted(items, key=lambda i: i[key], reverse=True), start=1):
                if item[key] > 0:
                    item["rrf_score"] += 1.0 / (RRF_K + rank)

        fused = sorted(items, key=lambda i: i["rrf_score"], reverse=True)
        return self.reranker.rerank(query, fused[: max(top_k * 4, 20)])[:top_k]


async def store_pgvectors(db: AsyncSession, document_id: str) -> None:
    """Copies JSON embeddings into the pgvector column (PostgreSQL only)."""
    if db.get_bind().dialect.name != "postgresql":
        return
    await db.execute(
        text(
            "UPDATE document_chunks SET embedding_vec = CAST(embedding::text AS vector) "
            "WHERE document_id = :d AND embedding IS NOT NULL "
            "AND json_typeof(embedding) = 'array' AND json_array_length(embedding) = :dim"
        ),
        {"d": document_id, "dim": VECTOR_DIM},
    )
