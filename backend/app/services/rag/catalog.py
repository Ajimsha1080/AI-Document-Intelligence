"""Answers questions about the collection itself: what is there, how many, and a short overview."""
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import mask_pii_value, public_file_name
from app.models.document import Document, ExtractedField
from app.models.document_chunk import DocumentChunk
from app.models.document_type import DocumentType
from app.services.rag.arabic_normalizer import normalize_arabic_text
from app.services.rag.prompt_guard import check_prompt_injection, sanitize_untrusted_text

MAX_LISTED = 20

_NOUN = r"(?:documents?|files?|uploads?|invoices?|bills?|licen[sc]es?|ids?|id cards?|identity cards?|emirates ids?|contracts?|agreements?|letters?|leases?)"
_LIST = re.compile(
    rf"^(?:please )?(?:list|show|display)(?: me)?(?: all| every)?(?: of)?(?: my| the| our)?(?: approved| uploaded| trade| tax| available)* {_NOUN}[.?! ]*$"
    rf"|^(?:what|which)(?: approved| trade| tax)* {_NOUN} (?:do (?:i|we|you) have|are (?:there|available|uploaded|approved))[.?! ]*$"
    r"|^(?:اعرض|اذكر|عدد|ما هي|ما)(?: لي)?(?: جميع| كل)? ?(?:المستندات|مستنداتي|الملفات|الفواتير|الرخص|الهويات)(?: لدي| المتوفره| المعتمده)?[؟.! ]*$",
    re.I,
)
_COUNT = re.compile(
    rf"^how many(?: approved| trade| tax)* {_NOUN} (?:do (?:i|we|you) have|are there|are (?:available|uploaded|approved))[.?! ]*$"
    r"|^كم (?:عدد )?(?:المستندات|الملفات|الفواتير|الرخص|الهويات|مستندا|فاتوره|رخصه)(?: لدي| المتوفره| المعتمده)?[؟.! ]*$",
    re.I,
)
_SUMMARY = re.compile(
    r"^(?:please )?(?:summari[sz]e|give (?:me )?(?:a |an )?(?:summary|overview) of)(?: all)?(?: of)?(?: my| the| our| these)? (?:documents?|files?|uploads?)[.?! ]*$"
    r"|^(?:لخص|اعطني ملخص|ملخص)(?: لي)?(?: جميع| كل)? ?(?:المستندات|مستنداتي|الملفات)[؟.! ]*$",
    re.I,
)
_TYPES = [
    ("commercial_invoice", re.compile(r"\binvoices?\b|\bbills?\b|فاتوره|الفواتير", re.I)),
    ("uae_trade_license", re.compile(r"\blicen[sc]es?\b|رخصه|الرخص", re.I)),
    ("emirates_id", re.compile(r"\bids?\b|\bid cards?\b|\bidentity cards?\b|الهويات", re.I)),
    ("", re.compile(r"\bcontracts?\b|\bagreements?\b|\bletters?\b|\bleases?\b", re.I)),
]
LABELS = {
    "emirates_id": ("Emirates ID", "هوية إماراتية"),
    "uae_trade_license": ("Trade license", "رخصة تجارية"),
    "commercial_invoice": ("Invoice", "فاتورة"),
    "": ("Other document", "مستند آخر"),
}
_HEADLINE = {
    "emirates_id": ["full_name_en", "full_name_ar", "expiry_date"],
    "uae_trade_license": ["company_name_en", "license_number", "expiry_date"],
    "commercial_invoice": ["supplier_name", "invoice_number", "invoice_date", "total_amount"],
}


def catalog_intent(query: str) -> Optional[str]:
    norm = re.sub(r"\s+", " ", normalize_arabic_text(query)).strip()
    for name, pattern in (("list", _LIST), ("count", _COUNT), ("summary", _SUMMARY)):
        if pattern.match(norm):
            return name
    return None


async def answer_catalog(
    db: AsyncSession, tenant_id: str, query: str, mask: bool = False, hide_names: bool = False
) -> Optional[Dict[str, Any]]:
    """None when the question is about something else. Counts approved documents only, like the rest of search."""
    intent = catalog_intent(query)
    if not intent:
        return None
    norm = normalize_arabic_text(query)
    wanted = next((code for code, pattern in _TYPES if pattern.search(norm)), None)

    rows = (
        await db.execute(
            select(Document, DocumentType)
            .outerjoin(DocumentType, Document.document_type_id == DocumentType.id)
            .where(Document.tenant_id == tenant_id, Document.status == "approved")
            .order_by(Document.created_at.desc())
        )
    ).all()
    docs = [(d, t.code if t else "", t) for d, t in rows]
    if wanted is not None:
        docs = [x for x in docs if x[1] == wanted]
    if not docs:
        return {
            "answer": "There are no approved documents of that kind yet." if wanted is not None else "There are no approved documents yet.",
            "answer_ar": "لا توجد مستندات معتمدة من هذا النوع بعد." if wanted is not None else "لا توجد مستندات معتمدة بعد.",
            "citations": [],
        }

    def label(code: str, dt) -> tuple:
        return LABELS.get(code) or ((dt.name_en, dt.name_ar or dt.name_en) if dt else LABELS[""])

    counts: Dict[tuple, int] = {}
    for _, code, dt in docs:
        counts[label(code, dt)] = counts.get(label(code, dt), 0) + 1
    by_type = "; ".join(f"{k[0]}: {n}" for k, n in counts.items())
    by_type_ar = "؛ ".join(f"{k[1]}: {n}" for k, n in counts.items())
    head = f"{len(docs)} approved document{'s' if len(docs) != 1 else ''} ({by_type})."
    head_ar = f"عدد المستندات المعتمدة: {len(docs)} ({by_type_ar})."
    if intent == "count":
        return {"answer": head, "answer_ar": head_ar, "citations": []}

    shown = docs[:MAX_LISTED]
    ids = [d.id for d, _, _ in shown]
    values: Dict[str, Dict[str, str]] = {}
    for f in (
        await db.execute(
            select(ExtractedField).where(ExtractedField.tenant_id == tenant_id, ExtractedField.document_id.in_(ids))
        )
    ).scalars():
        if f.value:
            values.setdefault(f.document_id, {})[f.field_name] = str(mask_pii_value(f.field_name, f.value) if mask else f.value)

    openings: Dict[str, str] = {}
    if intent == "summary" and not mask:
        # Free text cannot be reliably masked, so masked roles get fields only
        for c in (
            await db.execute(
                select(DocumentChunk).where(
                    DocumentChunk.tenant_id == tenant_id, DocumentChunk.document_id.in_(ids), DocumentChunk.chunk_index == 0
                ).order_by(DocumentChunk.page_number)
            )
        ).scalars():
            if c.document_id not in openings and not check_prompt_injection(c.chunk_text or "")[0]:
                openings[c.document_id] = " ".join(sanitize_untrusted_text(c.chunk_text).split())[:160]

    lines: List[str] = []
    lines_ar: List[str] = []
    citations = []
    for d, code, dt in shown:
        name = public_file_name(d.id, d.file_name) if hide_names else d.file_name
        found = values.get(d.id, {})
        keys = _HEADLINE.get(code) or list(found)[:3]
        facts = ", ".join(found[k] for k in keys if k in found)
        if not facts:
            facts = openings.get(d.id, "")
        en, ar = label(code, dt)
        lines.append(f"- {name} — {en}" + (f": {facts}" if facts else ""))
        lines_ar.append(f"- {name} — {ar}" + (f": {facts}" if facts else ""))
        citations.append({
            "chunk_id": d.id, "document_id": d.id, "document_name": name, "page": 1, "bounding_box": None,
            "snippet": facts or en,
        })
    if len(docs) > len(shown):
        lines.append(f"…and {len(docs) - len(shown)} more.")
        lines_ar.append(f"…و{len(docs) - len(shown)} أخرى.")
    return {
        "answer": "\n".join([head] + lines),
        "answer_ar": "\n".join([head_ar] + lines_ar),
        "citations": citations,
    }
