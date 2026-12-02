"""
Layout-aware field extraction.

Tokens are grouped into visual lines per page. A field value is the text next to its label,
bounded by the next label, so neighbouring lines, columns and pages can never be merged.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

from app.pipeline.emirates_id_parser import (
    normalize_arabic_digits,
    parse_date_string,
    validate_emirates_id_number,
)
from app.services.model_engine.base import BoundingBox, ExtractedFieldData
from app.services.rag.arabic_normalizer import normalize_arabic_text

Token = Dict[str, Any]
Line = List[Token]

ARABIC = re.compile(r"[\u0621-\u064A]")
LATIN = re.compile(r"[A-Za-z]")
EDGE_PUNCT = " \t:/\\•.,-–—|()[]{}#*؛،'\"«»=_"

# Labels seen on UAE documents, most specific first
FIELD_ALIASES: Dict[str, List[str]] = {
    "id_number": ["identity number", "id number", "emirates id number", "id no", "رقم الهوية", "رقم بطاقة الهوية"],
    "full_name_en": ["full name", "holder name", "name"],
    "full_name_ar": ["الاسم الكامل", "الاسم", "اسم"],
    "nationality_en": ["nationality", "الجنسية"],
    "nationality_ar": ["الجنسية", "nationality"],
    "date_of_birth": ["date of birth", "birth date", "dob", "تاريخ الميلاد"],
    "expiry_date": ["expiry date", "date of expiry", "expiration date", "valid until", "expiry", "تاريخ الانتهاء", "تاريخ انتهاء الرخصة"],
    "issue_date": ["issue date", "date of issue", "تاريخ الاصدار"],
    "sex": ["sex", "gender", "الجنس"],
    "license_number": ["license number", "licence number", "license no", "licence no", "trade license number", "رقم الرخصة"],
    "company_name_en": ["company name", "trade name", "business name", "اسم الشركة"],
    "company_name_ar": ["الاسم التجاري", "اسم الشركة", "trade name", "company name"],
    "issuing_authority": ["issuing authority", "licensing authority", "issued by", "سلطة الترخيص", "جهة الاصدار"],
    "legal_form": ["legal form", "legal type", "الشكل القانوني"],
    "invoice_number": ["invoice number", "invoice no", "tax invoice no", "inv no", "رقم الفاتورة"],
    "invoice_date": ["invoice date", "date of invoice", "تاريخ الفاتورة"],
    "trn": ["tax registration number", "trn", "رقم التسجيل الضريبي"],
    "supplier_name": ["supplier name", "vendor name", "supplier", "vendor", "seller", "اسم المورد", "المورد"],
    "customer_name": ["customer name", "client name", "bill to", "buyer", "اسم العميل"],
    "total_amount": ["total amount", "grand total", "total due", "amount due", "invoice total", "المبلغ الاجمالي", "الاجمالي"],
    "vat_amount": ["vat amount", "vat 5%", "tax amount", "vat", "ضريبة القيمة المضافة"],
    "subtotal": ["subtotal", "sub total", "net amount"],
}

# Never use these alone as a label unless listed above
GENERIC_WORDS = {"amount", "number", "date", "name", "total", "code", "type", "id", "no", "num", "title", "value"}
NAME_QUALIFIERS = {"company", "trade", "supplier", "vendor", "customer", "client", "business", "father", "mother", "bank"}

VALID_ID_CONFIDENCE = 0.95
# "(EN)", "(AR)", "(E)" after a label: a language marker, not part of the value
LANGUAGE_MARKER = re.compile(r"^\((?:en|ar|eng|ara|english|arabic|e|a)\):?$", re.IGNORECASE)
# Legal suffixes OCR often gets in mixed case ("L.L.c.")
LEGAL_SUFFIX = re.compile(r"\b(l\.?\s?l\.?\s?c|f\.?z\.?e|f\.?z\.?c\.?o|fz-llc|p\.?j\.?s\.?c|pjsc|llc)\b\.?", re.IGNORECASE)

EMIRATES_ID_FIELDS = [
    {"key": "full_name_en"}, {"key": "full_name_ar"}, {"key": "nationality_en"}, {"key": "nationality_ar"},
    {"key": "date_of_birth", "data_type": "date"}, {"key": "expiry_date", "data_type": "date"}, {"key": "sex"},
]


def norm_word(text: str) -> str:
    return normalize_arabic_text(text).strip(EDGE_PUNCT)


def _split_glued(tokens: List[Token]) -> List[Token]:
    """'Name:SALEM' or 'Nationality/الجنسية' become separate tokens."""
    out: List[Token] = []
    for t in tokens:
        parts = re.split(r"(?<=[^\d\s:/])([:/])(?=[^\s:/\\])", t["text"])
        if len(parts) < 3 or "//" in t["text"] or "@" in t["text"]:
            out.append(t)
            continue
        pieces = [parts[0]]
        for i in range(1, len(parts), 2):
            pieces[-1] += parts[i] if parts[i] == ":" else ""
            if parts[i] == "/":
                pieces.append("/")
            pieces.append(parts[i + 1])
        total = sum(len(p) for p in pieces) or 1
        width = t["right"] - t["left"]
        x = t["left"]
        for p in pieces:
            w = width * len(p) / total
            out.append({**t, "text": p, "left": x, "right": x + w, "center_x": x + w / 2})
            x += w
    return out


def _estimate_skew(tokens: List[Token]) -> float:
    """Median slope (dy/dx) of OCR lines, so a tilted scan still groups correctly."""
    groups: Dict[Tuple, List[Token]] = {}
    for t in tokens:
        if t.get("ocr"):
            groups.setdefault((t["block_num"], t.get("par_num", 0), t["line_num"]), []).append(t)
    slopes = []
    for group in groups.values():
        first = min(group, key=lambda t: t["center_x"])
        last = max(group, key=lambda t: t["center_x"])
        dx = last["center_x"] - first["center_x"]
        if len(group) >= 3 and dx > 0.15:
            slopes.append((last["center_y"] - first["center_y"]) / dx)
    if len(slopes) < 2:
        return 0.0
    slopes.sort()
    return slopes[len(slopes) // 2]


def build_lines(tokens: List[Token]) -> List[Line]:
    """Groups tokens into visual lines: same page, vertically aligned, sorted left to right."""
    lines: List[Line] = []
    by_page: Dict[int, List[Token]] = {}
    for t in tokens:
        by_page.setdefault(t.get("page_number", 1), []).append(t)

    for page in sorted(by_page):
        page_tokens = _split_glued(by_page[page])
        skew = _estimate_skew(page_tokens)
        heights = sorted(t["bottom"] - t["top"] for t in page_tokens)
        typical = heights[len(heights) // 2] or 0.01

        rows: List[Dict[str, Any]] = []
        for t in sorted(page_tokens, key=lambda t: t["center_y"] - skew * t["center_x"]):
            y = t["center_y"] - skew * t["center_x"]
            tolerance = 0.5 * max(typical, min(t["bottom"] - t["top"], 2 * typical))
            if rows and abs(y - rows[-1]["y"]) <= tolerance:
                row = rows[-1]
                row["tokens"].append(t)
                row["y"] += (y - row["y"]) / len(row["tokens"])
            else:
                rows.append({"y": y, "tokens": [t]})
        for row in rows:
            lines.append(sorted(row["tokens"], key=lambda t: t["left"]))
    return lines


def union_box(tokens: List[Token]) -> Optional[BoundingBox]:
    tokens = [t for t in tokens if t.get("page_number", 1) == tokens[0].get("page_number", 1)] if tokens else []
    if not tokens:
        return None
    x, y = min(t["left"] for t in tokens), min(t["top"] for t in tokens)
    r, b = max(t["right"] for t in tokens), max(t["bottom"] for t in tokens)
    return BoundingBox(x=round(x, 4), y=round(y, 4), width=round(max(0.001, r - x), 4), height=round(max(0.001, b - y), 4))


def average_confidence(tokens: List[Token]) -> float:
    return round(sum(t["conf"] for t in tokens) / len(tokens), 2) if tokens else 0.0


def join_tokens(tokens: List[Token]) -> str:
    """Joins in reading order: right-to-left when positions are visual and the text is Arabic."""
    words = [t for t in tokens if t["text"].strip(EDGE_PUNCT) or t["text"] == "&"]
    arabic = sum(1 for t in words if ARABIC.search(t["text"]))
    if words and arabic > len(words) / 2 and any(t.get("visual") for t in words):
        words = sorted(words, key=lambda t: -t["left"])
    return " ".join(t["text"].strip(":;،|") for t in words).strip(" :/-–|,")


def field_aliases(spec: Dict[str, Any]) -> List[List[str]]:
    key = spec["key"]
    phrases = list(FIELD_ALIASES.get(key, []))
    base = re.sub(r"_(en|ar)$", "", key).replace("_", " ")
    for raw in (spec.get("name_en"), spec.get("name_ar"), base):
        cleaned = re.sub(r"\(.*?\)", " ", raw or "").strip()
        if not cleaned:
            continue
        words = cleaned.lower().split()
        if len(words) == 1 and (words[0] in GENERIC_WORDS or len(words[0]) < 3):
            continue
        phrases.append(cleaned)
        # "(TRN)" style abbreviations are useful labels too
        for abbr in re.findall(r"\(([A-Z]{2,6})\)", raw or ""):
            phrases.append(abbr)

    out: List[List[str]] = []
    for phrase in phrases:
        words = [w for w in (norm_word(x) for x in phrase.split()) if w]
        if words and words not in out:
            out.append(words)
    return out


class LabelMatch:
    __slots__ = ("line", "start", "end", "keys")

    def __init__(self, line: int, start: int, end: int, keys: Dict[str, int]):
        self.line, self.start, self.end, self.keys = line, start, end, keys


def find_labels(lines: List[Line], aliases: Dict[str, List[List[str]]]) -> List[List[LabelMatch]]:
    """All label occurrences per line; where two overlap, the longer one wins."""
    result: List[List[LabelMatch]] = []
    for li, line in enumerate(lines):
        words = [norm_word(t["text"]) for t in line]
        found: Dict[Tuple[int, int], Dict[str, int]] = {}
        for key, options in aliases.items():
            for priority, alias in enumerate(options):
                variants = [alias]
                if len(alias) > 1 and ARABIC.search(alias[0]):
                    variants.append(alias[::-1])
                for variant in variants:
                    n = len(variant)
                    for i in range(len(words) - n + 1):
                        if words[i:i + n] != variant:
                            continue
                        if variant == ["name"] and i > 0 and words[i - 1] in NAME_QUALIFIERS:
                            continue
                        keys = found.setdefault((i, i + n), {})
                        keys[key] = min(priority, keys.get(key, 99))
        kept: List[LabelMatch] = []
        for (start, end), keys in sorted(found.items(), key=lambda x: (x[0][0] - x[0][1], x[0][0])):
            if all(end <= m.start or start >= m.end for m in kept):
                kept.append(LabelMatch(li, start, end, keys))
        result.append(sorted(kept, key=lambda m: m.start))
    return result


def _strip_bilingual_tail(tokens: List[Token]) -> List[Token]:
    """'Label / تسمية: value' -> drop the second-language label when it is not a known alias."""
    if tokens and tokens[0]["text"].strip() in ("/", "|", "•", "-"):
        for i, t in enumerate(tokens[:8]):
            if t["text"].rstrip().endswith(":"):
                return tokens[i + 1:]
    return tokens


def _segment(line: Line, matches: List[LabelMatch], match: LabelMatch, key: str) -> Tuple[List[Token], List[Token]]:
    """Tokens after and before a label, bounded by labels of other fields."""
    def labelled(i: int) -> Optional[LabelMatch]:
        return next((m for m in matches if m.start <= i < m.end), None)

    after: List[Token] = []
    for i in range(match.end, len(line)):
        m = labelled(i)
        if m and key not in m.keys:
            break
        if not m:
            after.append(line[i])
    before: List[Token] = []
    for i in range(match.start - 1, -1, -1):
        m = labelled(i)
        if m and key not in m.keys:
            break
        if not m:
            before.append(line[i])
    return _strip_bilingual_tail(after), before[::-1]


def _windows(tokens: List[Token], size: int):
    for i in range(len(tokens)):
        for n in range(1, size + 1):
            if i + n <= len(tokens):
                yield tokens[i:i + n]


def _pick_value(spec: Dict[str, Any], tokens: List[Token]) -> Optional[Tuple[str, str, List[Token]]]:
    """Chooses (value, raw, tokens) that fit the field type, or None."""
    key = spec["key"]
    data_type = spec.get("data_type") or "string"
    tokens = [t for t in tokens if t["text"].strip(EDGE_PUNCT) or t["text"] == "&"]
    while tokens and LANGUAGE_MARKER.match(tokens[0]["text"].strip()):
        tokens = tokens[1:]
    if not tokens:
        return None

    if data_type == "date":
        for win in _windows(tokens, 3):
            raw = "".join(t["text"] for t in win) if len(win) > 1 else win[0]["text"]
            parsed = parse_date_string(raw)
            if parsed:
                return parsed, " ".join(t["text"] for t in win), win
        return None

    if data_type in ("number", "currency"):
        for t in tokens:
            text = normalize_arabic_digits(t["text"]).replace("٬", ",").replace("٫", ".")
            m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
            if m and not text.rstrip(")").endswith("%"):
                return m.group(0).replace(",", ""), t["text"], [t]
        return None

    pattern = None
    if key == "trn":
        pattern = r"\d{15}"
    elif spec.get("validation_regex"):
        pattern = spec["validation_regex"].lstrip("^").rstrip("$")
    if pattern:
        for win in _windows(tokens, 5):
            joined = normalize_arabic_digits("".join(t["text"] for t in win))
            try:
                m = re.search(pattern, joined)
            except re.error:
                break
            if m:
                return m.group(0), " ".join(t["text"] for t in win), win

    if key == "sex":
        for t in tokens:
            word = norm_word(t["text"])
            if word in ("m", "male", "ذكر"):
                return "M", t["text"], [t]
            if word in ("f", "female", "انثي"):
                return "F", t["text"], [t]
        return None

    if key.endswith("_number") or key == "trn":
        for t in tokens:
            digits = re.sub(r"\D", "", normalize_arabic_digits(t["text"]))
            if digits and (key != "trn" or len(digits) >= 10):
                return t["text"].strip(EDGE_PUNCT), t["text"], [t]
        return None

    if key in ("full_name_en", "full_name_ar", "nationality_en", "nationality_ar"):
        tokens = [t for t in tokens if not re.search(r"\d", normalize_arabic_digits(t["text"]))]
    if key.endswith("_ar"):
        tokens = [t for t in tokens if ARABIC.search(t["text"])]
    elif key.endswith("_en"):
        tokens = [t for t in tokens if not ARABIC.search(t["text"]) and (LATIN.search(t["text"]) or re.search(r"\d|&", t["text"]))]
    elif any(LATIN.search(t["text"]) for t in tokens):
        # Latin value: drop a leading second-language label
        while tokens and ARABIC.search(tokens[0]["text"]):
            tokens = tokens[1:]
    tokens = [t for t in tokens if re.search(r"\w", t["text"]) or t["text"] == "&"][:12]
    raw = join_tokens(tokens)
    value = raw
    if key.startswith("company_name") or key in ("supplier_name", "customer_name"):
        value = LEGAL_SUFFIX.sub(lambda m: m.group(0).upper(), value)
    return (value, raw, tokens) if value else None


def _below(lines: List[Line], labels: List[List[LabelMatch]], match: LabelMatch) -> List[Token]:
    """Tokens on the next line under the label, within its column."""
    if match.line + 1 >= len(lines):
        return []
    line, nxt = lines[match.line], lines[match.line + 1]
    first, last = line[match.start], line[match.end - 1]
    if nxt[0].get("page_number", 1) != first.get("page_number", 1):
        return []
    if nxt[0]["top"] - first["bottom"] > 3 * max(0.005, first["bottom"] - first["top"]):
        return []
    if ARABIC.search(first["text"]) and first.get("visual"):
        # Right-to-left: the column runs leftwards from the label's right edge
        preceding = [m for m in labels[match.line] if m.end <= match.start]
        right = last["right"] + 0.05
        left = line[preceding[-1].end - 1]["right"] + 0.005 if preceding else min(first["left"] - 0.35, last["right"] - 0.5)
    else:
        following = [m for m in labels[match.line] if m.start >= match.end]
        left = first["left"] - 0.05
        right = line[following[0].start]["left"] - 0.005 if following else max(last["right"] + 0.35, first["left"] + 0.5)
    picked = []
    for i, t in enumerate(nxt):
        if any(m.start <= i < m.end for m in labels[match.line + 1]):
            # The next line starts its own label in this column: the value is simply empty
            if left <= t["left"] < right:
                return []
            continue
        if t["right"] > left and t["left"] < right:
            picked.append(t)
    return picked


def extract_by_labels(specs: List[Dict[str, Any]], tokens: List[Token]) -> List[ExtractedFieldData]:
    """Extracts each field spec ({key, name_en, name_ar, data_type, validation_regex})."""
    lines = build_lines(tokens)
    aliases = {s["key"]: field_aliases(s) for s in specs}
    labels = find_labels(lines, aliases)

    fields: List[ExtractedFieldData] = []
    for spec in specs:
        key = spec["key"]
        occurrences = sorted(
            (m for row in labels for m in row if key in m.keys),
            key=lambda m: (m.keys[key], m.line, m.start),
        )
        picked = None
        for m in occurrences:
            after, before = _segment(lines[m.line], labels[m.line], m, key)
            picked = _pick_value(spec, after)
            if not picked and ARABIC.search(lines[m.line][m.start]["text"]):
                picked = _pick_value(spec, before)
            if not picked and not after:
                picked = _pick_value(spec, _below(lines, labels, m))
            if picked:
                break
        if picked:
            value, raw, used = picked
            fields.append(ExtractedFieldData(
                field_name=key,
                value=value[:1000],
                raw_value=raw[:1000],
                confidence=average_confidence(used),
                page_number=used[0].get("page_number", 1),
                bounding_box=union_box(used),
            ))
        else:
            fields.append(empty_field(key))
    return fields


def empty_field(key: str) -> ExtractedFieldData:
    return ExtractedFieldData(field_name=key, value=None, raw_value=None, confidence=0.0)


def find_emirates_id_number(tokens: List[Token]) -> ExtractedFieldData:
    """Finds 784-YYYY-NNNNNNN-C on one line; a number with a valid check digit always wins."""
    candidates: List[Tuple[str, List[Token]]] = []
    for line in build_lines(tokens):
        for win in _windows(line, 6):
            joined = normalize_arabic_digits("".join(t["text"] for t in win))
            m = re.search(r"(?<!\d)784[-–\s]?\d{4}[-–\s]?\d{7}[-–\s]?\d(?!\d)", joined)
            if not m:
                continue
            valid, formatted, _ = validate_emirates_id_number(m.group(0))
            if valid:
                field = _id_field(formatted, win)
                # The check digit catches any single misread digit, so a number that passes it
                # is trustworthy even when OCR was unsure (coloured or embossed print)
                field.confidence = max(field.confidence, VALID_ID_CONFIDENCE)
                return field
            digits = re.sub(r"\D", "", m.group(0))
            candidates.append((f"{digits[:3]}-{digits[3:7]}-{digits[7:14]}-{digits[14]}", win))
    if candidates:
        return _id_field(*candidates[0])

    # Partially read number next to its label: keep it for the reviewer (validation will fail)
    partial = extract_by_labels([{"key": "id_number"}], tokens)[0]
    if partial.value and len(re.sub(r"\D", "", normalize_arabic_digits(partial.value))) >= 6:
        return partial
    return empty_field("id_number")


def _id_field(value: str, tokens: List[Token]) -> ExtractedFieldData:
    return ExtractedFieldData(
        field_name="id_number",
        value=value,
        raw_value=" ".join(t["text"] for t in tokens),
        confidence=average_confidence(tokens),
        page_number=tokens[0].get("page_number", 1),
        bounding_box=union_box(tokens),
    )


def extract_emirates_id(schema_fields: List[Dict[str, Any]], tokens: List[Token]) -> List[ExtractedFieldData]:
    specs = [dict(s) for s in EMIRATES_ID_FIELDS]
    known = {s["key"] for s in specs} | {"id_number", "name_en", "name_ar", "nationality"}
    specs += [s for s in schema_fields if s["key"] not in known]
    # The ID label takes part so it can bound neighbouring values
    labelled = extract_by_labels(specs + [{"key": "id_number"}], tokens)
    fields = [find_emirates_id_number(tokens)] + [f for f in labelled if f.field_name != "id_number"]
    return _arabic_name_beside_latin(fields, tokens)


def _arabic_name_beside_latin(fields: List[ExtractedFieldData], tokens: List[Token]) -> List[ExtractedFieldData]:
    """
    The Arabic name label is small and often misread, but the name itself sits within a few lines of the
    English one. An all-Arabic line there that spells the same person is the Arabic name.
    """
    from app.services.cross_script import names_agree

    by_key = {f.field_name: f for f in fields}
    latin, arabic = by_key.get("full_name_en"), by_key.get("full_name_ar")
    if not latin or not latin.value or not arabic or names_agree(latin.value, arabic.value):
        return fields
    lines = build_lines(tokens)
    anchor = next(
        (i for i, line in enumerate(lines) if latin.bounding_box and any(
            abs(t["top"] - latin.bounding_box.y) < 0.01 and t.get("page_number", 1) == latin.page_number for t in line
        )),
        None,
    )
    if anchor is None:
        return fields
    for i in sorted(range(max(0, anchor - 3), min(len(lines), anchor + 4)), key=lambda i: abs(i - anchor)):
        words = [t for t in lines[i] if ARABIC.search(t["text"]) and not re.search(r"\d", t["text"])]
        if not 2 <= len(words) <= 8:
            continue
        value = join_tokens(words)
        if names_agree(latin.value, value):
            found = ExtractedFieldData(
                field_name="full_name_ar",
                value=value,
                raw_value=value,
                confidence=average_confidence(words),
                page_number=words[0].get("page_number", 1),
                bounding_box=union_box(words),
            )
            return [found if f.field_name == "full_name_ar" else f for f in fields]
    return fields


def normalize_specs(schema: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    specs = []
    for f in (schema or {}).get("fields", []) or []:
        key = f.get("key") or f.get("name")
        if key:
            specs.append({
                "key": key,
                "name_en": f.get("name_en", ""),
                "name_ar": f.get("name_ar", ""),
                "data_type": f.get("data_type", "string"),
                "validation_regex": f.get("validation_regex"),
            })
    return specs
