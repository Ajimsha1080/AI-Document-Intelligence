import logging
import re
from typing import Any, AsyncIterator, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import BIRTH_DATE_KEYS, PERSON_NAME_KEYS, mask_known_values, mask_pii_text, public_file_name
from app.models.document import Document, ExtractedField
from app.services.rag.catalog import answer_catalog
from app.services.rag.prompt_guard import check_prompt_injection, sanitize_untrusted_text
from app.services.rag.providers import get_default_generator_provider
from app.services.rag.query_router import names_subject, route_and_lookup_structured_field, subject_tokens
from app.services.rag.retriever import HybridRetriever
from app.services.rag.whole_document import broad_intent, fit_budget, load_pages

logger = logging.getLogger("rag_service")

NOT_FOUND_EN = "Not found in your documents."
NOT_FOUND_AR = "غير موجود في مستنداتك."


class PiiMasker:
    """Masks IDs, contacts, and the names and birth dates held for the cited documents."""

    def __init__(self, known_values: Optional[List[str]] = None, enabled: bool = False):
        self.known = known_values or []
        self.enabled = enabled

    def __call__(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        return mask_known_values(mask_pii_text(text), self.known)


async def build_masker(db: AsyncSession, tenant_id: str, document_ids: List[str], enabled: bool) -> PiiMasker:
    if not enabled or not document_ids:
        return PiiMasker(enabled=enabled)
    rows = (
        await db.execute(
            select(ExtractedField.value, ExtractedField.raw_value).where(
                ExtractedField.tenant_id == tenant_id,
                ExtractedField.document_id.in_(document_ids),
                ExtractedField.field_name.in_(list(PERSON_NAME_KEYS | BIRTH_DATE_KEYS)),
            )
        )
    ).all()
    return PiiMasker([v for row in rows for v in row if v], enabled=True)


class SovereignRAGService:
    def __init__(self):
        self.retriever = HybridRetriever()
        self.generator = get_default_generator_provider()

    async def prepare(
        self,
        db: AsyncSession,
        tenant_id: str,
        query: str,
        document_id: Optional[str] = None,
        top_k: int = 5,
        history: Optional[List[str]] = None,
        mask: bool = False,
        hide_names: bool = False,
    ) -> Dict[str, Any]:
        """
        Everything before text generation. Returns either a finished answer under "result",
        or "chunks" + "citations" + "masker" for the generator.
        """
        suspicious, reason = check_prompt_injection(query)
        if suspicious:
            logger.warning(f"Prompt guard refused a query: {reason}")
            return {"result": self._result(
                query,
                "Request refused: the question looks like an attempt to override the assistant.",
                "تم رفض الطلب: يبدو السؤال محاولة لتجاوز تعليمات المساعد.",
                "refusal", flagged=True,
            )}

        history = [h for h in (history or []) if h.strip() and not check_prompt_injection(h)[0]]
        previous = history[-1] if history else ""
        clean_query = sanitize_untrusted_text(query)

        if not document_id:
            catalog = await answer_catalog(db, tenant_id, clean_query, mask=mask, hide_names=hide_names)
            if catalog:
                result = self._result(
                    query, catalog["answer"], catalog["answer_ar"], "document_list",
                    confidence=1.0, citations=catalog["citations"],
                )
                result["generator"] = "structured_fields"
                return {"result": result}

        handled, structured = await route_and_lookup_structured_field(
            db=db, tenant_id=tenant_id, query=clean_query, document_id=document_id, mask=mask, context=previous,
            hide_names=hide_names,
        )
        if handled and structured:
            result = self._result(
                query, structured["answer"], structured["answer_ar"], structured["mode"],
                confidence=structured["confidence"], citations=structured["citations"],
            )
            result["generator"] = "structured_fields"
            return {"result": result}

        # A follow-up without its own subject ("and the total?") borrows the previous question's
        search_query = clean_query
        if previous and not subject_tokens(clean_query):
            search_query = f"{previous} {clean_query}"

        intent = broad_intent(clean_query) if getattr(self.generator, "whole_documents", False) else None
        chunks = await self.retriever.retrieve(
            db=db, tenant_id=tenant_id, query=search_query, document_id=document_id,
            top_k=max(top_k, 30) if intent else top_k,
        )
        relevant = [
            c for c in chunks
            if c.get("rerank_score", 0.0) >= self.generator.threshold
            and names_subject(clean_query, c["chunk_text"], previous)
        ]
        coverage = None
        if intent:
            # Summaries, totals, lists, counts, comparisons: whole pages of the best-matching document(s)
            ranked = relevant or [c for c in chunks if names_subject(clean_query, c["chunk_text"], previous)]
            if document_id:
                targets = [document_id]
            else:
                # Every document whose best match is close to the best one (a list of staff can lose to a long
                # policy that mentions "employees" often), at most three; the page budget then keeps the best pages
                best: Dict[str, float] = {}
                for c in ranked:
                    best[c["document_id"]] = max(best.get(c["document_id"], 0.0), c.get("rerank_score", 0.0))
                top = max(best.values(), default=0.0)
                targets = [d for d, score in sorted(best.items(), key=lambda kv: -kv[1]) if score >= 0.6 * top][:3]
            if targets:
                pages = await load_pages(db, tenant_id, targets, include_unreviewed=bool(document_id))
                scores: Dict[tuple, float] = {}
                for c in chunks:
                    key = (c["document_id"], c.get("page_number", 1))
                    scores[key] = max(scores.get(key, 0.0), c.get("rerank_score", 0.0))
                if len(targets) > 1:
                    # Several documents: one that fits the budget is read whole; a larger one gives only the
                    # pages that matched, so it cannot crowd out a short list or use up the model's rate limit
                    size: Dict[str, int] = {}
                    for p in pages:
                        size[p["document_id"]] = size.get(p["document_id"], 0) + p["word_count"]
                    pages = [
                        p for p in pages
                        if size[p["document_id"]] <= settings.LLM_CONTEXT_WORDS
                        or scores.get((p["document_id"], p["page_number"]), 0.0) > 0
                    ]
                kept, used, total = fit_budget(pages, scores, settings.LLM_CONTEXT_WORDS)
                if kept:
                    for page in kept:
                        page["rerank_score"] = scores.get((page["document_id"], page["page_number"]), 0.0)
                    relevant = kept
                    # The note is about one document read in part; with several it would mislead
                    coverage = (used, total) if used < total and len(targets) == 1 else None
        if not relevant:
            return {"result": self._result(query, NOT_FOUND_EN, NOT_FOUND_AR, "hybrid_rag")}

        if not intent:
            relevant = relevant[: getattr(self.generator, "max_excerpts", 3)]
        doc_ids = list(dict.fromkeys(c["document_id"] for c in relevant))
        rows = (
            await db.execute(
                select(Document.id, Document.file_name, Document.created_at).where(
                    Document.tenant_id == tenant_id, Document.id.in_(doc_ids)
                )
            )
        ).all()
        names = {r[0]: r[1] for r in rows}
        uploaded = {r[0]: r[2] for r in rows}
        masker = await build_masker(db, tenant_id, doc_ids, mask)
        if hide_names:
            names = {did: public_file_name(did, name) for did, name in names.items()}
        # The model is told which document and page each excerpt is from, so it can tell versions apart
        for c in relevant:
            when = uploaded.get(c["document_id"])
            c["source_label"] = f'{names.get(c["document_id"]) or "document"}, page {c.get("page_number", 1)}' + (
                f", uploaded {when:%Y-%m-%d %H:%M}" if when else ""
            )
        citations = [
            {
                "chunk_id": c["id"],
                "document_id": c["document_id"],
                "document_name": names.get(c["document_id"]),
                "page": c.get("page_number", 1),
                "bounding_box": c.get("bounding_box"),
                "snippet": masker(sanitize_untrusted_text(c["chunk_text"])[:200]),
                "score": round(c["rerank_score"], 3),
            }
            for c in relevant
        ]
        return {
            "chunks": relevant,
            "citations": citations,
            "masker": masker,
            "query": clean_query,
            "history": history,
            "confidence": round(max(c.get("rerank_score", 0.0) for c in relevant), 3),
            "intent": intent,
            "coverage": coverage,
        }

    async def answer_question(
        self,
        db: AsyncSession,
        tenant_id: str,
        query: str,
        document_id: Optional[str] = None,
        top_k: int = 5,
        history: Optional[List[str]] = None,
        mask: bool = False,
        hide_names: bool = False,
    ) -> Dict[str, Any]:
        prepared = await self.prepare(db, tenant_id, query, document_id, top_k, history, mask, hide_names)
        if "result" in prepared:
            return prepared["result"]

        generated = await self.generator.generate_async(
            prepared["query"], prepared["chunks"], prepared["history"], **generator_options(prepared)
        )
        masker: PiiMasker = prepared["masker"]
        not_found = generated["answer"].strip().rstrip(".").lower() == NOT_FOUND_EN.rstrip(".").lower()
        # Show only the sources the answer cites, numbered 1..n in the order the interface lists them
        citations = prepared["citations"]
        mapping = cited_only(generated["answer"], citations)
        if mapping:
            citations = [citations[old - 1] for old in mapping]
            generated["answer"] = renumber(generated["answer"], mapping)
            generated["answer_ar"] = renumber(generated["answer_ar"], mapping)
        if prepared.get("coverage") and not not_found and generated.get("generator", "").startswith("api/"):
            used, total = prepared["coverage"]
            generated["answer"] += f"\n\n(Based on the {used} of {total} pages most related to the question.)"
            generated["answer_ar"] += f"\n\n(استنادًا إلى {used} من {total} صفحة الأكثر صلة بالسؤال.)"
        result = self._result(
            query,
            NOT_FOUND_EN if not_found else masker(generated["answer"]),
            NOT_FOUND_AR if not_found else masker(generated["answer_ar"]),
            "hybrid_rag",
            confidence=0.0 if not_found else prepared["confidence"],
            citations=[] if not_found else citations,
        )
        result["generator"] = generated["generator"]
        result["ai_offline"] = generated["ai_offline"]
        return result

    async def stream_answer(self, prepared: Dict[str, Any]) -> AsyncIterator[Dict[str, Any]]:
        """
        Streams answer text. When masking applies the text is released only once complete,
        because a value split across tokens cannot be recognised.
        """
        masker: PiiMasker = prepared["masker"]
        buffer: List[str] = []
        async for item in self.generator.stream_generate(
            prepared["query"], prepared["chunks"], prepared["history"], **generator_options(prepared)
        ):
            if masker.enabled:
                buffer.append(item["token"])
            else:
                yield item
        if masker.enabled:
            yield {"token": masker("".join(buffer)), "real_time": False}

    @staticmethod
    def _result(query, answer, answer_ar, mode, confidence=0.0, citations=None, flagged=False) -> Dict[str, Any]:
        return {
            "query": query,
            "answer": answer,
            "answer_ar": answer_ar,
            "mode": mode,
            "confidence": confidence,
            "citations": citations or [],
            "prompt_guard_flagged": flagged,
            "generator": None,
            "ai_offline": False,
        }


CITE = re.compile(r"\[(\d+)\]")


def generator_options(prepared: Dict[str, Any]) -> Dict[str, Any]:
    """Extra arguments for a generator that reads whole documents; none for the others."""
    if not prepared.get("intent"):
        return {}
    return {"intent": prepared["intent"], "partial": bool(prepared.get("coverage"))}


def cited_only(answer: str, citations: List[Dict[str, Any]]) -> Dict[int, int]:
    """
    Which sources the answer cites as [n] (n counts from 1 in the order the excerpts were given),
    as old number -> new number. Empty when the answer cites nothing valid (the extractive fallback).
    """
    used = sorted({int(n) for n in CITE.findall(answer or "") if 1 <= int(n) <= len(citations)})
    return {old: new for new, old in enumerate(used, start=1)}


def renumber(text: str, mapping: Dict[int, int]) -> str:
    return CITE.sub(lambda m: f"[{mapping.get(int(m.group(1)), m.group(1))}]", text or "")


rag_service = SovereignRAGService()
