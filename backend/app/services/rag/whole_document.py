"""
Questions about a whole document (summaries, lists, totals, counts, comparisons).

Excerpt search hands the model a few best-matching passages, which is right for "what is the hotel limit?"
but silently incomplete for "summarise this contract" or "total of the price list". For those questions the
model gets whole pages of the matching document(s), up to a word budget that fits the model's rate limit.
When a document is larger than the budget, the pages most related to the question are kept and the answer
says how much of the document it covers.
"""
import ast
import operator
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.document_chunk import DocumentChunk

_COMPARE = re.compile(
    r"\b(compare|comparison|difference|differences|differ|changed|changes|versus|vs\.?)\b|"
    r"قارن|مقارنة|الفرق|الاختلاف|تغير|تغيّر",
    re.IGNORECASE,
)
_COUNT = re.compile(r"\b(how many|count|number of)\b|كم عدد|عدد", re.IGNORECASE)
# "How many days do I have...?" asks for a quantity stated in the document, not for counting items
_QUANTITY = re.compile(
    r"\bhow (many|much) (working |calendar |business )?(days?|weeks?|months?|years?|hours?|minutes?|times?|"
    r"aed|dirhams?|usd|percent|%)\b|كم (يوم|يومًا|يوما|ساعة|شهر|سنة|درهم)",
    re.IGNORECASE,
)
_BROAD = re.compile(
    r"\b(summar\w*|overview|outline|key points|main points|in short|tl;?dr|"
    r"list (all|every|each)|all (the )?\w+ (in|from|of)|every \w+|each \w+|"
    r"total|sum|add up|average|mean|highest|lowest|maximum|minimum|most expensive|cheapest|"
    r"what (does|is) (this|the) (document|file|contract|policy|report|sheet|presentation) (say|about))\b|"
    r"لخص|ملخص|تلخيص|اذكر جميع|جميع|كل ال|إجمالي|اجمالي|مجموع|متوسط|أعلى|أقل|أغلى|أرخص",
    re.IGNORECASE,
)


def broad_intent(query: str) -> Optional[str]:
    """'compare', 'count' or 'broad' for whole-document questions; None for a fact lookup."""
    q = query or ""
    if _COMPARE.search(q):
        return "compare"
    if _COUNT.search(q) and not _QUANTITY.search(q):
        return "count"
    if _BROAD.search(q):
        return "broad"
    return None


def _join_overlapping(words: List[str], nxt: List[str]) -> List[str]:
    """
    Appends the next chunk without the words it repeats: the overlap with the previous chunk, and a table
    header row the chunker put in front of it.
    """
    for lead in range(0, min(16, len(nxt))):
        for k in range(min(40, len(words), len(nxt) - lead), 2, -1):
            if nxt[lead:lead + k] == words[-k:]:
                return words + nxt[lead + k:]
    return words + nxt


def pages_from_chunks(chunks: Sequence[Any]) -> List[Dict[str, Any]]:
    """Page texts rebuilt from a document's chunks (already ordered by page and position)."""
    pages: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for ch in chunks:
        key = (ch.document_id, ch.page_number)
        page = pages.get(key)
        words = (ch.chunk_text or "").split()
        if page is None:
            pages[key] = {"id": ch.id, "document_id": ch.document_id, "page_number": ch.page_number, "words": words}
        else:
            page["words"] = _join_overlapping(page["words"], words)
    out = []
    for page in pages.values():
        text = " ".join(page.pop("words"))
        out.append({**page, "chunk_text": text, "word_count": len(text.split()), "bounding_box": None})
    return out


async def load_pages(
    db: AsyncSession, tenant_id: str, document_ids: List[str], include_unreviewed: bool
) -> List[Dict[str, Any]]:
    """Whole pages of the given documents, under the same status rule as search."""
    statuses = ["approved", "needs_review"] if include_unreviewed else ["approved"]
    rows = (await db.execute(
        select(DocumentChunk)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.tenant_id == tenant_id,
            Document.tenant_id == tenant_id,
            Document.status.in_(statuses),
            DocumentChunk.document_id.in_(document_ids),
        )
    )).scalars().all()
    order = {d: i for i, d in enumerate(document_ids)}
    rows = sorted(rows, key=lambda c: (order.get(c.document_id, 99), c.page_number, c.chunk_index))
    return pages_from_chunks(rows)


def fit_budget(
    pages: List[Dict[str, Any]], scores: Dict[Tuple[str, int], float], budget_words: int
) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Keeps every page when they fit; otherwise the pages most related to the question, in reading order.
    Returns the pages kept, and how many pages were kept out of how many.
    """
    total = sum(p["word_count"] for p in pages)
    if total <= budget_words:
        return pages, len(pages), len(pages)
    ranked = sorted(
        range(len(pages)),
        key=lambda i: (-scores.get((pages[i]["document_id"], pages[i]["page_number"]), 0.0), i),
    )
    keep, used = set(), 0
    for i in ranked:
        if used + pages[i]["word_count"] <= budget_words:
            keep.add(i)
            used += pages[i]["word_count"]
    if not keep:  # one page larger than the budget: its beginning
        first = pages[ranked[0]]
        words = first["chunk_text"].split()[:budget_words]
        return [{**first, "chunk_text": " ".join(words), "word_count": len(words)}], 1, len(pages)
    return [pages[i] for i in sorted(keep)], len(keep), len(pages)


# --- Checking calculations written in an answer ------------------------------------------------------------

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_NUM = r"\d[\d,]*(?:\.\d+)?"
_EXPR = re.compile(rf"([\d,.\s()+\-−×x*/÷]*?\d[\d,.\s()+\-−×x*/÷]*?)\s*=\s*({_NUM})")
_UNITS = re.compile(r"\b(AED|USD|EUR|SAR|Dhs?|dirhams?)\b\.?|درهم|\$|€", re.IGNORECASE)


def _evaluate(expression: str) -> Optional[float]:
    def walk(node):
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        raise ValueError("not arithmetic")

    try:
        return walk(ast.parse(expression, mode="eval").body)
    except Exception:
        return None


def checked_results(answer: str) -> Tuple[set, bool]:
    """
    Results of calculations written out in the answer ("120 + 80 = 200"), and whether every one was right.
    Units are ignored ("AED 750 + AED 200 = AED 950"). A wrong calculation makes the answer untrustworthy.
    """
    plain = _UNITS.sub(" ", (answer or "").replace("٬", ",").replace("٫", "."))
    results, all_right = set(), True
    for expr, claimed in _EXPR.findall(plain):
        expr = expr.strip()
        # Drop brackets left unmatched by where the match starts or ends
        while expr.startswith(")") or (expr.count("(") > expr.count(")") and expr.startswith("(")):
            expr = expr[1:].strip()
        while expr.count(")") > expr.count("(") and expr.endswith(")"):
            expr = expr[:-1].strip()
        if not re.search(r"\d\s*[-−+×x*/÷]\s*\(?\s*\d", expr):
            continue  # not a calculation, e.g. "page 2 = ..."
        value = _evaluate(expr.replace(",", "").replace("−", "-").replace("×", "*").replace("x", "*").replace("÷", "/"))
        if value is None:
            continue  # unreadable: its result is not trusted, but nothing is shown to be wrong
        target = float(claimed.replace(",", ""))
        if abs(value - target) > max(0.01, abs(target) * 0.0005):
            all_right = False
            continue
        results.add(re.sub(r"\.0+$", "", claimed.replace(",", "")))
    return results, all_right


# --- Column statistics for tables (spreadsheets, CSV) -------------------------------------------------------

_SHEET = re.compile(r"^=== Sheet: (.+) ===$")


def _number(cell: str) -> Optional[float]:
    text = _UNITS.sub("", cell).replace(",", "").strip()
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return None
    return float(text)


def _fmt(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def table_summaries(pages: List[str]) -> List[str]:
    """
    For each table in a spreadsheet or CSV (already turned into 'a | b | c' lines), the count, total, average,
    highest and lowest of every numeric column, worked out exactly here. A language model is unreliable at adding
    up dozens of numbers; with these lines in the index it only has to quote them.
    """
    tables: List[Tuple[str, List[str], List[List[str]]]] = []
    title, header, rows = "Table", None, []

    def close():
        if header and rows:
            tables.append((title, header, rows))

    for page in pages:
        for line in page.splitlines():
            line = line.strip()
            sheet = _SHEET.match(line)
            if sheet:
                if sheet.group(1) != title:
                    close()
                    title, header, rows = sheet.group(1), None, []
                continue
            if " | " not in line:
                continue
            cells = [c.strip() for c in line.split(" | ")]
            if header is None:
                header = cells
            elif cells == header:
                continue  # header repeated at the top of a later page
            elif len(cells) == len(header):
                rows.append(cells)
    close()

    out = []
    for title, header, rows in tables:
        parts = []
        for col, name in enumerate(header):
            values = [(_number(r[col]), r) for r in rows]
            numeric = [(v, r) for v, r in values if v is not None]
            if len(numeric) < 2 or len(numeric) < 0.8 * len(rows):
                continue
            label = lambda r: " ".join(c for i, c in enumerate(r) if i != col and _number(c) is None)[:60]
            high = max(numeric, key=lambda x: x[0])
            low = min(numeric, key=lambda x: x[0])
            total = sum(v for v, _ in numeric)
            parts.append(
                f"{name}: {len(numeric)} rows, total {_fmt(total)}, average {_fmt(total / len(numeric))}, "
                f"highest {_fmt(high[0])} ({label(high[1])}), lowest {_fmt(low[0])} ({label(low[1])})."
            )
        if parts:
            out.append(f"Column totals worked out by the system for {title} ({len(rows)} rows): " + " ".join(parts))
    return out
