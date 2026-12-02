import csv
import io
import json
import re
import textwrap
import threading
import zipfile
from functools import lru_cache
import xml.etree.ElementTree as ET
from typing import List, Optional, Tuple
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.core.config import settings

# pdfium is not thread-safe: every use must hold this lock
PDFIUM_LOCK = threading.RLock()

# Pillow refuses images above twice this size and warns above it
Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS

# Layout of rendered text pages, shared with token positions so highlights line up
TEXT_PAGE_WIDTH, TEXT_PAGE_HEIGHT = 1240, 1754
TEXT_LEFT, TEXT_TOP, TEXT_LINE_HEIGHT, TEXT_FONT_SIZE = 48, 112, 34, 21


class UnsafeDocumentError(ValueError):
    """Document would exhaust resources or contains active XML constructs."""

OOXML_WORD_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OOXML_EXCEL_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OOXML_PPT_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

TEXT_MIME_TYPES = {
    "text/plain",
    "text/csv",
    "text/markdown",
    "application/json",
}

OOXML_MIME_TYPES = {
    OOXML_WORD_MIME,
    OOXML_EXCEL_MIME,
    OOXML_PPT_MIME,
}

STRUCTURED_TEXT_MIME_TYPES = TEXT_MIME_TYPES | OOXML_MIME_TYPES

IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/tiff",
    "image/webp",
    "image/bmp",
    "image/gif",
}


def check_office_archive(content: bytes) -> None:
    """Rejects ZIP bombs before anything is decompressed."""
    limit = settings.MAX_UNCOMPRESSED_OFFICE_MB * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
        infos = zf.infolist()
        if len(infos) > 5000 or sum(i.file_size for i in infos) > limit:
            raise UnsafeDocumentError("Office document expands beyond the permitted size")


def _read_xml(zf: zipfile.ZipFile, name: str) -> ET.Element:
    limit = settings.MAX_UNCOMPRESSED_OFFICE_MB * 1024 * 1024
    # Headers can lie about file_size, so bound the actual read too
    with zf.open(name) as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise UnsafeDocumentError("Office document expands beyond the permitted size")
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise UnsafeDocumentError("Office document contains a forbidden XML declaration")
    return ET.fromstring(data)


def detect_ooxml_mime(content: bytes) -> Optional[str]:
    """
    Inspects ZIP archive manifests to identify verified Office Open XML documents
    (.docx, .xlsx, .pptx). Rejects arbitrary/non-Office ZIP archives.
    """
    if not (content.startswith(b"PK\x03\x04") or content.startswith(b"PK\x05\x06")):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
            names = set(zf.namelist())
            if "word/document.xml" in names:
                return OOXML_WORD_MIME
            if "xl/workbook.xml" in names:
                return OOXML_EXCEL_MIME
            if "ppt/presentation.xml" in names:
                return OOXML_PPT_MIME
    except Exception:
        return None
    return None


def is_safe_utf8_text(content: bytes) -> bool:
    """
    Verifies content is valid UTF-8 text without null bytes, executable signatures,
    or dangerous SVG/script payloads.
    """
    if not content or b"\x00" in content:
        return False
    if content.startswith(b"MZ") or content.startswith(b"\x7fELF") or content.startswith(b"#!"):
        return False

    head_lower = content[:4096].lower()
    if b"<svg" in head_lower or b"<script" in head_lower:
        return False

    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False

    if not decoded.strip():
        return False

    # Reject binary payloads disguised as high-control UTF-8 streams
    disallowed_ctrl = sum(
        1 for ch in decoded[:4096]
        if ord(ch) < 32 and ch not in ("\n", "\r", "\t")
    )
    return disallowed_ctrl == 0


def _paginate_lines(lines: List[str], max_chars: int = 92, lines_per_page: int = 42, repeat: Optional[List[str]] = None) -> List[str]:
    """Wraps and pages text. `repeat` (a table's title and header row) is shown again at the top of every later page."""
    if repeat:
        head = _paginate_lines(repeat, max_chars, lines_per_page=10_000)[0].split("\n")
        body = _paginate_lines(lines, max_chars, lines_per_page=10_000)[0].split("\n")
        first, rest = body[:lines_per_page], body[lines_per_page:]
        room = max(1, lines_per_page - len(head))
        pages = ["\n".join(first)]
        for start in range(0, len(rest), room):
            pages.append("\n".join(head + rest[start:start + room]))
        return pages
    wrapped: List[str] = []
    for raw_line in lines:
        expanded = raw_line.replace("\t", "    ").rstrip()
        if not expanded:
            wrapped.append("")
            continue
        chunks = textwrap.wrap(expanded, width=max_chars, break_long_words=True, break_on_hyphens=False)
        wrapped.extend(chunks or [""])

    if not wrapped:
        return ["(Empty document)"]

    pages: List[str] = []
    for start in range(0, len(wrapped), lines_per_page):
        pages.append("\n".join(wrapped[start:start + lines_per_page]))
    return pages or ["(Empty document)"]


def _extract_docx_pages(content: bytes) -> List[str]:
    lines: List[str] = []
    with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
        root = _read_xml(zf, "word/document.xml")

    def local_tag(elem: ET.Element) -> str:
        return elem.tag.rsplit("}", 1)[-1]

    for elem in root.iter():
        tag = local_tag(elem)
        if tag == "p":
            texts = [t.text for t in elem.iter() if local_tag(t) == "t" and t.text]
            para = "".join(texts).strip()
            if para:
                lines.append(para)
                lines.append("")
    if not lines:
        all_texts = [t.text.strip() for t in root.iter() if t.tag.endswith("}t") and t.text and t.text.strip()]
        lines = all_texts
    return _paginate_lines(lines)


def _col_letters_to_index(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _xlsx_sheet_titles(zf: zipfile.ZipFile, names: set) -> dict:
    """Sheet names as the user sees them ("Price list 2026"), keyed by worksheet file. Empty if unreadable."""
    if "xl/workbook.xml" not in names or "xl/_rels/workbook.xml.rels" not in names:
        return {}
    try:
        targets = {}
        for rel in _read_xml(zf, "xl/_rels/workbook.xml.rels"):
            target = rel.attrib.get("Target", "").lstrip("/")
            targets[rel.attrib.get("Id")] = target if target.startswith("xl/") else f"xl/{target}"
        titles = {}
        for el in _read_xml(zf, "xl/workbook.xml").iter():
            if el.tag.endswith("}sheet"):
                rid = next((v for k, v in el.attrib.items() if k.endswith("}id")), None)
                if rid in targets and el.attrib.get("name"):
                    titles[targets[rid]] = el.attrib["name"]
        return titles
    except Exception:
        return {}


def _extract_xlsx_pages(content: bytes) -> List[str]:
    pages: List[str] = []
    with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
        names = set(zf.namelist())
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = _read_xml(zf, "xl/sharedStrings.xml")
            for si in ss_root:
                parts = [t.text or "" for t in si.iter() if t.tag.endswith("}t")]
                shared_strings.append("".join(parts))

        sheet_files = sorted(
            n for n in names
            if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)
        )
        sheet_files.sort(key=lambda n: int(re.findall(r"sheet(\d+)\.xml$", n)[0]))
        if not sheet_files:
            return ["(Empty workbook)"]

        titles = _xlsx_sheet_titles(zf, names)
        for s_idx, sheet_name in enumerate(sheet_files, start=1):
            s_root = _read_xml(zf, sheet_name)
            title = titles.get(sheet_name) or f"Worksheet {s_idx}"
            rows_lines: List[str] = [f"=== Sheet: {title} ===", ""]
            for row in s_root.iter():
                if not row.tag.endswith("}row"):
                    continue
                row_cells: dict[int, str] = {}
                max_col = -1
                for cell in row:
                    if not cell.tag.endswith("}c"):
                        continue
                    c_ref = cell.attrib.get("r", "")
                    c_idx = _col_letters_to_index(c_ref) if c_ref else (max_col + 1)
                    c_type = cell.attrib.get("t", "")
                    val = ""
                    if c_type == "inlineStr":
                        val = "".join(t.text or "" for t in cell.iter() if t.tag.endswith("}t"))
                    else:
                        v_elem = next((ch for ch in cell if ch.tag.endswith("}v")), None)
                        if v_elem is not None and v_elem.text is not None:
                            raw_v = v_elem.text
                            if c_type == "s":
                                try:
                                    val = shared_strings[int(raw_v)]
                                except Exception:
                                    val = raw_v
                            else:
                                val = raw_v
                    row_cells[c_idx] = val
                    max_col = max(max_col, c_idx)
                if max_col >= 0:
                    rendered = [row_cells.get(i, "").strip() for i in range(max_col + 1)]
                    if any(rendered):
                        rows_lines.append(" | ".join(rendered))
            header = next((l for l in rows_lines[1:] if l.strip()), None)
            pages.extend(_paginate_lines(rows_lines, repeat=[rows_lines[0]] + ([header] if header else [])))
    return pages or ["(Empty workbook)"]


def _extract_pptx_pages(content: bytes) -> List[str]:
    pages: List[str] = []
    with zipfile.ZipFile(io.BytesIO(content), "r") as zf:
        slide_files = [
            n for n in zf.namelist()
            if re.match(r"^ppt/slides/slide\d+\.xml$", n)
        ]
        slide_files.sort(key=lambda s: int(re.findall(r"slide(\d+)\.xml$", s)[0]))
        for idx, slide_path in enumerate(slide_files, start=1):
            root = _read_xml(zf, slide_path)
            lines = [f"=== Slide {idx} ===", ""]
            for p_elem in root.iter():
                if p_elem.tag.endswith("}p"):
                    texts = [t.text for t in p_elem.iter() if t.tag.endswith("}t") and t.text]
                    line = "".join(texts).strip()
                    if line:
                        lines.append(line)
            pages.extend(_paginate_lines(lines))
    return pages or ["(Empty presentation)"]


def extract_structured_pages_text(
    content: bytes,
    mime_type: Optional[str] = None,
    filename: str = "",
) -> Optional[List[str]]:
    """
    Extracts paginated plain text pages for Office documents (.docx, .xlsx, .pptx)
    and UTF-8 text documents (.txt, .csv, .md, .json).
    Returns None for PDFs or raster images.
    """
    ext = (filename or "").lower().rsplit(".", 1)[-1] if "." in (filename or "") else ""
    effective_mime = mime_type

    if not effective_mime:
        effective_mime = detect_ooxml_mime(content)

    if effective_mime == OOXML_WORD_MIME or (ext == "docx" and detect_ooxml_mime(content) == OOXML_WORD_MIME):
        return _extract_docx_pages(content)
    if effective_mime == OOXML_EXCEL_MIME or (ext == "xlsx" and detect_ooxml_mime(content) == OOXML_EXCEL_MIME):
        return _extract_xlsx_pages(content)
    if effective_mime == OOXML_PPT_MIME or (ext == "pptx" and detect_ooxml_mime(content) == OOXML_PPT_MIME):
        return _extract_pptx_pages(content)

    is_text = (
        effective_mime in TEXT_MIME_TYPES
        or (not effective_mime and ext in {"txt", "log", "csv", "tsv", "md", "markdown", "json"} and is_safe_utf8_text(content))
        or (not effective_mime and not ext and not content.startswith(b"%PDF") and is_safe_utf8_text(content))
    )
    if not is_text:
        return None

    decoded = content.decode("utf-8-sig", errors="replace")
    if effective_mime == "application/json" or ext == "json":
        try:
            parsed = json.loads(decoded)
            decoded = json.dumps(parsed, indent=2, ensure_ascii=False)
        except Exception:
            pass
    elif effective_mime == "text/csv" or ext in {"csv", "tsv"}:
        delimiter = "\t" if ext == "tsv" else ","
        try:
            reader = csv.reader(io.StringIO(decoded), delimiter=delimiter)
            formatted_rows = [" | ".join(cell.strip() for cell in row) for row in reader if any(c.strip() for c in row)]
            if formatted_rows:
                return _paginate_lines(formatted_rows, repeat=formatted_rows[:1])
        except Exception:
            pass

    return _paginate_lines(decoded.splitlines())


@lru_cache(maxsize=8)
def _load_preview_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        # Fonts with Arabic glyphs first
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size, layout_engine=ImageFont.Layout.BASIC)
        except Exception:
            continue
    return ImageFont.load_default()


def render_text_page_to_png(
    page_text: str,
    page_number: int = 1,
    total_pages: int = 1,
    title: str = "",
) -> bytes:
    """Renders a structured text/Office page onto a crisp A4 white PNG image."""
    width, height = TEXT_PAGE_WIDTH, TEXT_PAGE_HEIGHT
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    header_font = _load_preview_font(20)
    body_font = _load_preview_font(TEXT_FONT_SIZE)

    # Header strip
    draw.rectangle([(0, 0), (width, 76)], fill=(244, 244, 245))
    draw.line([(0, 76), (width, 76)], fill=(228, 228, 231), width=2)
    header_label = display_text((title or "Document Preview")[:64])
    draw.text((48, 26), header_label, fill=(24, 24, 27), font=header_font)
    page_label = f"Page {page_number} of {max(1, total_pages)}"
    draw.text((width - 210, 26), page_label, fill=(113, 113, 122), font=header_font)

    # Body text
    y = TEXT_TOP
    for line in page_text.splitlines():
        if y > height - 64:
            break
        draw.text((TEXT_LEFT, y), display_text(line), fill=(24, 24, 27), font=body_font)
        y += TEXT_LINE_HEIGHT

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


_RTL = re.compile(r"[\u0590-\u08FF]")


def display_text(line: str) -> str:
    """Joins and orders right-to-left text for drawing (the font layout engine does not)."""
    return get_display(arabic_reshaper.reshape(line)) if _RTL.search(line) else line


def layout_text_page(page_text: str) -> List[dict]:
    """Word positions (normalized 0-1) exactly where render_text_page_to_png draws them."""
    font = _load_preview_font(TEXT_FONT_SIZE)
    words: List[dict] = []
    for line_idx, line in enumerate(page_text.splitlines()):
        y = TEXT_TOP + line_idx * TEXT_LINE_HEIGHT
        if y > TEXT_PAGE_HEIGHT - 64:
            break
        rtl_width = font.getlength(display_text(line)) if _RTL.search(line) else None
        for match in re.finditer(r"\S+", line):
            if rtl_width is not None:
                # Reordered lines: highlight the whole line rather than guess word positions
                x0, x1 = TEXT_LEFT, TEXT_LEFT + rtl_width
            else:
                x0 = TEXT_LEFT + font.getlength(line[:match.start()])
                x1 = x0 + font.getlength(match.group(0))
            words.append({
                "text": match.group(0),
                "line": line_idx,
                "x": min(1.0, x0 / TEXT_PAGE_WIDTH),
                "y": y / TEXT_PAGE_HEIGHT,
                "width": max(0.001, min(1.0, x1 / TEXT_PAGE_WIDTH) - min(1.0, x0 / TEXT_PAGE_WIDTH)),
                "height": (TEXT_FONT_SIZE + 4) / TEXT_PAGE_HEIGHT,
            })
    return words


def get_document_page_count(
    content: bytes,
    mime_type: Optional[str] = None,
    filename: str = "",
) -> int:
    """Determines exact page count across PDF, multi-frame TIFF/GIF/WEBP, text, and Office files."""
    if content.startswith(b"%PDF") or mime_type == "application/pdf":
        try:
            import pypdfium2 as pdfium
            with PDFIUM_LOCK:
                pdf_doc = pdfium.PdfDocument(content)
                try:
                    return max(1, len(pdf_doc))
                finally:
                    pdf_doc.close()
        except Exception:
            return 1

    structured = extract_structured_pages_text(content, mime_type=mime_type, filename=filename)
    if structured is not None:
        return max(1, len(structured))

    try:
        with Image.open(io.BytesIO(content)) as img:
            return max(1, int(getattr(img, "n_frames", 1)))
    except Exception:
        return 1


def safe_render_scale(pdf_page, wanted: float) -> float:
    """Caps rendering so oversized pages cannot exhaust memory."""
    longest = max(1.0, *pdf_page.get_size())
    return min(wanted, settings.MAX_RENDER_DIMENSION / longest)


def render_document_page_png(
    content: bytes,
    page: int = 1,
    mime_type: Optional[str] = None,
    filename: str = "",
) -> Tuple[bytes, int, int]:
    """
    Renders the requested 1-indexed page of any supported document into PNG bytes
    alongside (width, height).
    """
    if content.startswith(b"%PDF") or mime_type == "application/pdf":
        import pypdfium2 as pdfium
        with PDFIUM_LOCK:
            pdf = pdfium.PdfDocument(content)
            try:
                if len(pdf) == 0:
                    raise ValueError("PDF has no pages")
                pdf_page = pdf[max(0, min(page - 1, len(pdf) - 1))]
                pil_image = pdf_page.render(scale=safe_render_scale(pdf_page, 2.5)).to_pil().copy()
            finally:
                pdf.close()
        buf = io.BytesIO()
        pil_image.save(buf, format="PNG")
        return buf.getvalue(), pil_image.width, pil_image.height

    structured = extract_structured_pages_text(content, mime_type=mime_type, filename=filename)
    if structured is not None:
        total = max(1, len(structured))
        idx = max(0, min(page - 1, total - 1))
        png_bytes = render_text_page_to_png(
            structured[idx],
            page_number=idx + 1,
            total_pages=total,
            title=filename,
        )
        return png_bytes, TEXT_PAGE_WIDTH, TEXT_PAGE_HEIGHT

    with Image.open(io.BytesIO(content)) as img:
        n_frames = max(1, int(getattr(img, "n_frames", 1)))
        if n_frames > 1:
            img.seek(max(0, min(page - 1, n_frames - 1)))
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), img.width, img.height
