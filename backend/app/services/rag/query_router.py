"""
Answers questions about one extracted field ("What is Salem's Emirates ID number?").

The person, company or reference in the question decides which document is used. If nothing in the
question matches a document the router steps aside, and if several documents match it says so
instead of guessing.
"""
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import mask_pii_value, public_file_name
from app.models.document import Document, ExtractedField
from app.models.document_type import DocumentType
from app.services.cross_script import same_name
from app.services.rag.arabic_normalizer import normalize_arabic_text
from app.services.rag.providers import RAG_STOPWORDS

# Most specific attribute first: "When does the Emirates ID expire?" is about expiry, not the number.
# Patterns run on normalized text (ه for ة, ا for أ/إ).
INTENTS: List[Tuple[str, str, List[str]]] = [
    ("expiry_date", r"\bexpir\w*|valid (?:until|till)|\bvalidity\b|تاريخ الانتهاء|ينتهي|تنتهي|انتهاء|صلاحيه", ["expiry_date"]),
    ("date_of_birth", r"\bbirth\s*date\b|\bdate of birth\b|\bdob\b|\bborn\b|تاريخ الميلاد|ولد|مواليد", ["date_of_birth"]),
    ("nationality", r"\bnationality\b|\bcitizen(?:ship)?\b|الجنسيه|جنسيه", ["nationality_en", "nationality_ar"]),
    ("invoice_date", r"\binvoice date\b|\bdate of (?:the )?invoice\b|تاريخ الفاتوره", ["invoice_date"]),
    ("issue_date", r"\bissue date\b|\bdate of issue\b|تاريخ الاصدار", ["issue_date"]),
    ("vat_amount", r"\bvat\b|\btax amount\b|ضريبه القيمه المضافه", ["vat_amount"]),
    ("total_amount", r"\btotal\b|\binvoice amount\b|\bamount due\b|المبلغ الاجمالي|اجمالي", ["total_amount"]),
    ("trn", r"\btrn\b|\btax registration\b|رقم التسجيل الضريبي", ["trn"]),
    ("issuing_authority", r"\bissuing authority\b|\bwho issued\b|\bissued by\b|سلطه الترخيص|جهه الاصدار", ["issuing_authority"]),
    ("license_number", r"\blicen[sc]e (?:number|no)\b|رقم الرخصه", ["license_number"]),
    ("invoice_number", r"\binvoice (?:number|no)\b|رقم الفاتوره", ["invoice_number"]),
    ("supplier_name", r"\b(?:vendor|supplier)(?: name)?\b|اسم المورد", ["supplier_name", "vendor_name"]),
    ("customer_name", r"\b(?:customer|client|buyer) name\b|اسم العميل|اسم المشتري", ["customer_name"]),
    ("company_name", r"\b(?:company|trade|business|entity) name\b|اسم الشركه|الاسم التجاري", ["company_name_en", "company_name_ar"]),
    ("id_number", r"\bemirates id\b|\bid (?:number|no)\b|\bidentity number\b|رقم الهويه|رقم البطاقه", ["id_number"]),
    ("name", r"\b(?:full|holder|person)(?:'s)? name\b|\bname\b|الاسم|اسم صاحب", ["full_name_en", "full_name_ar", "name_en", "name_ar"]),
]
INTENTS_COMPILED = [(name, re.compile(pattern, re.I), fields) for name, pattern, fields in INTENTS]

TYPE_HINTS = [
    ("emirates_id", re.compile(r"\bemirates id\b|\bidentity card\b|\bid card\b|الهويه", re.I)),
    ("uae_trade_license", re.compile(r"\blicen[sc]e\b|رخصه", re.I)),
    ("commercial_invoice", re.compile(r"\binvoice\b|فاتوره", re.I)),
]

# Questions over many documents belong to search, not to a single-field lookup
MULTI_DOCUMENT = re.compile(
    r"\bwhich\b|\bhow many\b|\blist\b|\bany\b|\ball\b|\bevery\b|\bcompare\b|\bsum\b|\baverage\b|كم عدد|اي من|جميع|كل ", re.I
)

# Words that describe the question rather than the subject
QUESTION_WORDS: Set[str] = {
    "emirates", "id", "identity", "card", "number", "no", "name", "full", "holder", "person", "date", "birth", "dob", "born",
    "expiry", "expire", "expires", "expired", "expiration", "valid", "until", "till", "validity", "nationality", "citizen",
    "citizenship", "trade", "license", "licence", "commercial", "invoice", "total", "amount", "vat", "tax", "registration",
    "trn", "issue", "issued", "issuing", "authority", "supplier", "vendor", "customer", "client", "buyer", "company",
    "business", "entity", "document", "documents", "when", "who", "whose", "where", "value", "due", "give", "his", "her",
    "its", "my", "our", "your", "has", "have", "any", "number?", "details", "latest", "current",
    "رقم", "الهويه", "هويه", "بطاقه", "البطاقه", "اسم", "الاسم", "تاريخ", "الميلاد", "الانتهاء", "انتهاء", "ينتهي", "تنتهي",
    "صلاحيه", "الجنسيه", "جنسيه", "رخصه", "الرخصه", "لرخصه", "فاتوره", "الفاتوره", "مبلغ", "المبلغ", "الاجمالي", "اجمالي",
    "ضريبه", "القيمه", "المضافه", "التسجيل", "الضريبي", "سلطه", "الترخيص", "جهه", "الاصدار", "المورد", "العميل", "الشركه",
    "صاحب", "متي", "من", "التجاري", "التجاريه", "الاماراتيه",
}

# Fields that identify the subject of a document
IDENTITY_FIELDS = {
    "full_name_en", "full_name_ar", "name_en", "name_ar", "company_name_en", "company_name_ar", "supplier_name",
    "vendor_name", "customer_name", "id_number", "license_number", "invoice_number", "trn",
}

_PUNCT = re.compile(r"[^\w؀-ۿ\-/&]+")


def _tokens(text: str) -> List[str]:
    text = re.sub(r"['’]s\b", "", normalize_arabic_text(text))
    return [t.strip("-/") for t in _PUNCT.sub(" ", text).split() if t.strip("-/")]


def subject_tokens(query: str) -> List[str]:
    """The words that name a person, company or reference."""
    stop = {normalize_arabic_text(w) for w in RAG_STOPWORDS} | QUESTION_WORDS
    out = []
    for t in _tokens(query):
        if t in stop or len(t) < 3:
            continue
        out.append(t)
    return out


def _variants(token: str) -> Set[str]:
    """Arabic prefixes (ل، ب، و، ال) are attached to names."""
    out = {token}
    if re.match(r"^[؀-ۿ]", token):
        for prefix in ("لل", "ال", "ل", "ب", "و", "ف"):
            if token.startswith(prefix) and len(token) - len(prefix) >= 3:
                out.add(token[len(prefix):])
    return out


def _matches(token: str, words: Set[str]) -> bool:
    for v in _variants(token):
        if v in words:
            return True
        if len(v) >= 4 and any(w.startswith(v) or (len(w) >= 4 and v.startswith(w)) for w in words):
            return True
    return False


def _matches_other_script(token: str, words: Set[str]) -> bool:
    return any(same_name(v, w) for v in _variants(token) for w in words)


def names_subject(query: str, text: str, context: str = "") -> bool:
    """
    False when a question about one field names someone or something the text does not mention,
    e.g. another person's ID card. General questions always pass.
    """
    if not detect_intent(query) or MULTI_DOCUMENT.search(normalize_arabic_text(query)):
        return True
    subject = subject_tokens(query) or (subject_tokens(context) if context else [])
    if not subject:
        return True
    words = set(_tokens(text))
    return any(_matches(t, words) or _matches_other_script(t, words) for t in subject)


def detect_intent(query: str) -> Optional[Tuple[str, List[str]]]:
    norm = normalize_arabic_text(query)
    for name, pattern, fields in INTENTS_COMPILED:
        if pattern.search(norm):
            return name, fields
    return None


async def route_and_lookup_structured_field(
    db: AsyncSession,
    tenant_id: str,
    query: str,
    document_id: Optional[str] = None,
    mask: bool = False,
    context: str = "",
    hide_names: bool = False,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """
    Returns (handled, result). (False, None) means: use document search.
    `context` is the previous user question, used only to resolve "his"/"its" style follow-ups.
    """
    intent = detect_intent(query)
    if not intent or MULTI_DOCUMENT.search(normalize_arabic_text(query)):
        return False, None
    _, field_names = intent

    allowed = ["approved", "needs_review"] if document_id else ["approved"]
    stmt = (
        select(Document, DocumentType.code)
        .outerjoin(DocumentType, Document.document_type_id == DocumentType.id)
        .join(ExtractedField, ExtractedField.document_id == Document.id)
        .where(
            Document.tenant_id == tenant_id,
            Document.status.in_(allowed),
            ExtractedField.tenant_id == tenant_id,
            ExtractedField.field_name.in_(field_names),
            ExtractedField.value.is_not(None),
        )
        .order_by(Document.created_at.desc())
        .distinct()
    )
    if document_id:
        stmt = stmt.where(Document.id == document_id)
    rows = (await db.execute(stmt)).all()
    docs: Dict[str, Tuple[Document, Optional[str]]] = {d.id: (d, code) for d, code in rows}
    if not docs:
        return False, None

    norm = normalize_arabic_text(query)
    hint = next((code for code, pattern in TYPE_HINTS if pattern.search(norm)), None)
    if hint and not document_id:
        hinted = {k: v for k, v in docs.items() if v[1] == hint}
        if hinted:
            docs = hinted

    fields = (
        await db.execute(
            select(ExtractedField).where(
                ExtractedField.tenant_id == tenant_id, ExtractedField.document_id.in_(list(docs))
            )
        )
    ).scalars().all()
    by_doc: Dict[str, List[ExtractedField]] = {}
    for f in fields:
        by_doc.setdefault(f.document_id, []).append(f)

    if not document_id:
        subject = subject_tokens(query) or (subject_tokens(context) if context else [])
        if subject:
            scores: Dict[str, int] = {}
            identity: Dict[str, Set[str]] = {}
            for did, (doc, _) in docs.items():
                words: Set[str] = set(_tokens(re.sub(r"[_.]", " ", doc.file_name)))
                for f in by_doc.get(did, []):
                    if f.field_name in IDENTITY_FIELDS and f.value:
                        words.update(_tokens(f.value))
                identity[did] = words
                scores[did] = sum(1 for t in subject if _matches(t, words))
            if max(scores.values()) == 0:
                # Asked in Arabic about a name written only in English, or the reverse
                scores = {did: sum(1 for t in subject if _matches_other_script(t, w)) for did, w in identity.items()}
            best = max(scores.values())
            if best == 0:
                # The question names someone or something we hold no document for
                return False, None
            docs = {did: docs[did] for did, s in scores.items() if s == best}

    is_arabic = bool(re.search(r"[؀-ۿ]", query))
    answers: List[Tuple[Document, ExtractedField]] = []
    for did, (doc, _) in docs.items():
        options = [f for f in by_doc.get(did, []) if f.field_name in field_names and f.value]
        if options:
            suffix = "_ar" if is_arabic else "_en"
            options.sort(key=lambda f: (not f.field_name.endswith(suffix), field_names.index(f.field_name)))
            answers.append((doc, options[0]))
    if not answers:
        return False, None

    def shown(f: ExtractedField) -> str:
        return str(mask_pii_value(f.field_name, f.value) if mask else f.value)

    def title(doc: Document) -> str:
        return public_file_name(doc.id, doc.file_name) if hide_names else doc.file_name

    def note(doc: Document, arabic: bool = False) -> str:
        if doc.status != "needs_review":
            return ""
        return " (قيد المراجعة)" if arabic else " (unreviewed)"

    def citation(doc: Document, f: ExtractedField) -> Dict[str, Any]:
        return {
            "chunk_id": f.id,
            "document_id": doc.id,
            "document_name": title(doc),
            "page": f.page_number,
            "bounding_box": f.bounding_box,
            "snippet": f"{f.field_name.replace('_', ' ')}: {shown(f)}{note(doc)}",
        }

    if len({a[1].value for a in answers}) == 1:
        doc, f = answers[0]
        label = f.field_name.replace("_", " ")
        return True, {
            "mode": "structured_field",
            "field_name": f.field_name,
            "answer": f"The {label} is: {shown(f)}{note(doc)} (from {title(doc)})",
            "answer_ar": f"{label}: {shown(f)}{note(doc, True)} (من {title(doc)})",
            "confidence": f.confidence if f.confidence is not None else 0.0,
            "citations": [citation(doc, f)],
        }

    listed = answers[:5]
    names = "; ".join(f"{title(doc)}: {shown(f)}{note(doc)}" for doc, f in listed)
    more = f" and {len(answers) - 5} more" if len(answers) > 5 else ""
    more_ar = f" و{len(answers) - 5} أخرى" if len(answers) > 5 else ""
    return True, {
        "mode": "clarification",
        "field_name": listed[0][1].field_name,
        "answer": f"{len(answers)} documents match, so please say which person, company or reference you mean. {names}{more}.",
        "answer_ar": f"يوجد {len(answers)} مستندات مطابقة، يرجى تحديد الشخص أو الشركة أو المرجع. {names}{more_ar}.",
        "confidence": 0.0,
        "citations": [citation(doc, f) for doc, f in listed],
    }
