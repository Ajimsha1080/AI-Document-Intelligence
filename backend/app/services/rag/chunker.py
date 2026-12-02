from typing import Any, Dict, List, Optional, Tuple
from app.services.rag.arabic_normalizer import normalize_arabic_text

def _get_coord(b: Any, key: str, default: float = 0.0) -> float:
    if isinstance(b, dict):
        return b.get(key, default)
    return getattr(b, key, default)

def build_bounding_box_union(boxes: List[Any], page: int = 1) -> Optional[Dict[str, Any]]:
    """Computes normalized union bounding box from token boxes."""
    if not boxes:
        return None
    min_x = min(_get_coord(b, "x", 0.0) for b in boxes)
    min_y = min(_get_coord(b, "y", 0.0) for b in boxes)
    max_r = max(_get_coord(b, "x", 0.0) + _get_coord(b, "width", 0.0) for b in boxes)
    max_b = max(_get_coord(b, "y", 0.0) + _get_coord(b, "height", 0.0) for b in boxes)

    return {
        "x": round(max(0.0, min_x), 4),
        "y": round(max(0.0, min_y), 4),
        "width": round(max(0.01, min(1.0 - min_x, max_r - min_x)), 4),
        "height": round(max(0.01, min(1.0 - min_y, max_b - min_y)), 4),
        "page": page
    }

Word = Tuple[str, Any]


def _lines(words: List[Word]) -> List[List[Word]]:
    """Visual lines: a new line starts where the next word sits lower or jumps back left."""
    lines: List[List[Word]] = []
    prev = None
    for text, box in words:
        if box and prev is not None:
            y, x = _get_coord(box, "y"), _get_coord(box, "x")
            h = max(0.004, _get_coord(prev, "height"))
            if abs(y - _get_coord(prev, "y")) > 0.5 * h or x < _get_coord(prev, "x") - 0.2:
                lines.append([])
        if not lines:
            lines.append([])
        lines[-1].append((text, box))
        prev = box or prev
    return lines


def _is_table_row(line: List[Word]) -> bool:
    return sum(1 for text, _ in line if text == "|") >= 1


def _split_long(lines: List[List[Word]], size: int, piece: int) -> List[List[Word]]:
    """A line longer than a chunk (a paragraph stored on one line) is cut into pieces small enough to overlap."""
    out: List[List[Word]] = []
    for line in lines:
        step = size if len(line) <= size else max(1, piece)
        for i in range(0, len(line), step):
            out.append(line[i:i + step])
    return out


def chunk_document_tokens(
    tokens: List[Dict[str, Any]],
    target_chunk_tokens: int = 100,
    page_number: int = 1,
    overlap: int = 25,
) -> List[Dict[str, Any]]:
    """
    Layout-aware chunking with the union bounding box of every chunk.
    - Chunks end between lines, so a table row or a sentence on one line is never cut in two.
    - Neighbouring chunks share about `overlap` words of whole lines, so a rule stays with its condition.
    - A chunk that starts inside a table repeats the table's header row, so its numbers keep their meaning.
    """
    words = [(t.get("text", "").strip(), t.get("box") or {}) for t in tokens or []]
    words = [w for w in words if w[0]]
    if not words:
        return []

    size = max(1, target_chunk_tokens)
    overlap = max(0, min(overlap, size - 1))
    lines = _split_long(_lines(words), size, overlap or size)

    # Header row of the table each line belongs to (the first row after non-table text)
    headers: List[Optional[int]] = []
    current: Optional[int] = None
    for i, line in enumerate(lines):
        if _is_table_row(line):
            if current is None:
                current = i
        else:
            current = None
        headers.append(current)

    spans: List[Tuple[int, int]] = []
    start = 0
    while start < len(lines):
        end, count = start, 0
        while end < len(lines) and (count == 0 or count + len(lines[end]) <= size):
            count += len(lines[end])
            end += 1
        spans.append((start, end))
        if end >= len(lines):
            break
        # Step back whole lines worth about `overlap` words, always moving forward
        back, kept = end, 0
        while back - 1 > start and kept + len(lines[back - 1]) <= overlap:
            back -= 1
            kept += len(lines[back])
        start = back

    chunks: List[Dict[str, Any]] = []
    for chunk_index, (start, end) in enumerate(spans):
        part = [w for line in lines[start:end] for w in line]
        header = headers[start]
        prefix = ""
        if header is not None and header < start:
            prefix = " ".join(text for text, _ in lines[header]) + " "
        chunk_text = prefix + " ".join(text for text, _ in part)
        chunks.append({
            "chunk_index": chunk_index,
            "page_number": page_number,
            "chunk_text": chunk_text,
            "chunk_text_normalized": normalize_arabic_text(chunk_text),
            "bounding_box": build_bounding_box_union([box for _, box in part if box], page=page_number),
            "token_count": len(part),
        })
    return chunks

def chunk_text_fallback(
    raw_text: str,
    target_words: int = 50,
    page_number: int = 1
) -> List[Dict[str, Any]]:
    """
    Fallback layout chunker when token positions are unavailable.
    Generates sensible page-spanning layout chunks.
    """
    if not raw_text or not raw_text.strip():
        return []

    words = raw_text.strip().split()
    chunks: List[Dict[str, Any]] = []
    chunk_index = 0

    for i in range(0, len(words), target_words):
        slice_words = words[i:i + target_words]
        chunk_text = " ".join(slice_words)
        # Approximate vertical position down page
        y_pos = min(0.9, 0.05 + (chunk_index * 0.15))
        chunks.append({
            "chunk_index": chunk_index,
            "page_number": page_number,
            "chunk_text": chunk_text,
            "chunk_text_normalized": normalize_arabic_text(chunk_text),
            "bounding_box": {
                "x": 0.05,
                "y": round(y_pos, 4),
                "width": 0.90,
                "height": 0.12,
                "page": page_number
            },
            "token_count": len(slice_words)
        })
        chunk_index += 1

    return chunks
