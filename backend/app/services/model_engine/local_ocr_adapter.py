import io
import os
import re
import shutil
import hashlib
import logging
from typing import Dict, Any, List, Optional, Tuple
from PIL import Image

from app.core.config import settings
from app.services.model_engine.base import (
    BaseModelProvider,
    ClassificationResult,
    ExtractionResult,
    BoundingBox,
    DocumentPageLayout
)
from app.services.model_engine.field_extraction import (
    EMIRATES_ID_FIELDS,
    empty_field,
    extract_by_labels,
    extract_emirates_id,
    normalize_specs,
)
from app.pipeline.emirates_id_parser import normalize_arabic_digits, validate_emirates_id_number
from app.services.cross_script import names_agree
from app.services.document_text_extractor import (
    PDFIUM_LOCK,
    TEXT_PAGE_HEIGHT,
    TEXT_PAGE_WIDTH,
    extract_structured_pages_text,
    layout_text_page,
    safe_render_scale,
)

logger = logging.getLogger("local_ocr_adapter")

# One thread per page is faster than Tesseract's own threading, which mostly spins
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

MAX_CHARS_PER_PDF_PAGE = 30000
# Invisible direction marks Tesseract adds around Arabic words
BIDI_MARKS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")

class LocalOCRAdapter(BaseModelProvider):
    """
    Air-gapped Local OCR & Document Extraction Adapter.
    Uses Tesseract (ara+eng) or in-memory OCR layout analysis.
    Zero outbound network calls at runtime.
    Caches OCR extraction per document bytes so OCR and preprocessing run only once.
    """
    backend_name = "local"
    is_mock = False

    def __init__(self):
        self._cache: Dict[str, Tuple[List[Dict[str, Any]], List[DocumentPageLayout], str]] = {}
        # Pages that needed OCR but were beyond MAX_OCR_PAGES in the last document
        self.skipped_ocr_pages = 0
        self.mean_confidence = 0.0
        # First scanned pages, kept for the English-only second pass
        self._ocr_images: Dict[int, Image.Image] = {}

    @classmethod
    def get_tesseract_cmd(cls) -> Optional[str]:
        user_home = os.path.expanduser("~")
        standard_paths = [
            shutil.which("tesseract"),
            os.path.join(user_home, "Tesseract-OCR", "tesseract.exe"),
            os.path.join(user_home, "AppData", "Local", "Programs", "Tesseract-OCR", "tesseract.exe"),
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            "/usr/bin/tesseract",
            "/usr/local/bin/tesseract"
        ]
        for p in standard_paths:
            if p and os.path.exists(p):
                return p
        return None

    @classmethod
    def is_available(cls) -> bool:
        """Checks if local OCR binary is installed and accessible."""
        return cls.get_tesseract_cmd() is not None

    @classmethod
    def get_ocr_info(cls) -> Dict[str, Any]:
        """Returns OCR engine name and list of loaded languages."""
        tess_cmd = cls.get_tesseract_cmd()
        if not tess_cmd:
            return {"ocr_engine": "none", "ocr_languages": []}
        try:
            import subprocess
            res = subprocess.run([tess_cmd, "--list-langs"], capture_output=True, text=True, timeout=5)
            langs = [line.strip() for line in res.stdout.splitlines() if line.strip() and not line.lower().startswith("list of")]
            return {"ocr_engine": "tesseract", "ocr_languages": langs}
        except Exception as e:
            logger.warning(f"Failed to query tesseract languages: {e}")
            return {"ocr_engine": "tesseract", "ocr_languages": []}

    def _get_tesseract_cmd(self) -> Optional[str]:
        return self.get_tesseract_cmd()

    @staticmethod
    def _token(text, x, y, width, height, conf, page_number, visual, **extra) -> Dict[str, Any]:
        return {
            "text": text,
            "box": BoundingBox(x=round(x, 4), y=round(y, 4), width=round(width, 4), height=round(height, 4)),
            "conf": conf,
            "left": x,
            "top": y,
            "right": x + width,
            "bottom": y + height,
            "center_x": x + width / 2,
            "center_y": y + height / 2,
            "page_number": page_number,
            # visual: x positions follow what is seen on the page (matters for right-to-left text)
            "visual": visual,
            **extra,
        }

    def _build_tokens_from_plain_text(self, text: str, page_number: int) -> List[Dict[str, Any]]:
        """Tokens for text/Office pages, positioned exactly as the preview renders them."""
        return [
            self._token(w["text"], w["x"], w["y"], w["width"], w["height"], 0.99, page_number, False)
            for w in layout_text_page(text)
        ]

    def _pdf_page_tokens(self, page, page_number: int) -> List[Dict[str, Any]]:
        """Words of a digital PDF page with their real positions."""
        import ctypes
        import pypdfium2.raw as pdfium_c

        textpage = page.get_textpage()
        tokens: List[Dict[str, Any]] = []
        chars: List[str] = []
        boxes: List[Tuple[float, float, float, float]] = []

        def to_unit(px: float, py: float) -> Tuple[float, float]:
            # Handles page rotation and crop boxes
            dx, dy = ctypes.c_int(), ctypes.c_int()
            pdfium_c.FPDF_PageToDevice(page, 0, 0, 10000, 10000, 0, px, py, dx, dy)
            return min(1.0, max(0.0, dx.value / 10000)), min(1.0, max(0.0, dy.value / 10000))

        def flush():
            if chars and boxes:
                x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
                x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
                tokens.append(self._token(
                    "".join(chars), x0, y0, max(0.001, x1 - x0), max(0.001, y1 - y0), 0.99, page_number, True
                ))
            chars.clear()
            boxes.clear()

        try:
            for i in range(min(textpage.count_chars(), MAX_CHARS_PER_PDF_PAGE)):
                code = pdfium_c.FPDFText_GetUnicode(textpage, i)
                ch = chr(code) if code else " "
                if ch.isspace() or not ch.isprintable():
                    flush()
                    continue
                l, b, r, t = textpage.get_charbox(i, loose=True)
                ux0, uy0 = to_unit(l, t)
                ux1, uy1 = to_unit(r, b)
                box = (min(ux0, ux1), min(uy0, uy1), max(ux0, ux1), max(uy0, uy1))
                # A large jump without a space starts a new word
                if boxes:
                    height = max(0.001, box[3] - box[1])
                    if abs(box[1] - boxes[-1][1]) > height or box[0] - boxes[-1][2] > height or boxes[-1][0] - box[2] > height:
                        flush()
                chars.append(ch)
                boxes.append(box)
            flush()
        finally:
            textpage.close()
        return tokens

    def _page_layout(self, page_number: int, width: int, height: int, tokens) -> DocumentPageLayout:
        return DocumentPageLayout(
            page_number=page_number,
            width=max(1, int(width)),
            height=max(1, int(height)),
            blocks=[{"text": t["text"], "box": t["box"]} for t in tokens],
        )

    @staticmethod
    def _confident_words(tokens) -> int:
        return sum(1 for t in tokens if t["conf"] >= 0.8 and len(t["text"]) >= 3)

    def prepare_image(self, content: bytes) -> Tuple[bytes, Dict[str, Any]]:
        """
        Cleans a single image for OCR. Orientation detection is as slow as OCR itself, so it only runs
        when the page cannot be read as it is.
        """
        from app.pipeline.preprocessor import ImagePreprocessor
        processed, meta = ImagePreprocessor.preprocess_image(content, detect_orientation=False)
        if not meta["original_width"] or not self.is_available():
            return processed, meta
        tokens, _, _ = self._get_document_tokens_and_pages(processed)
        good = self._confident_words(tokens)
        if meta["denoised"]:
            # The noise test also fires on small crisp text, which the filter erases: keep the better read
            state = (self._ocr_images, self.mean_confidence, self.skipped_ocr_pages)
            plain, plain_meta = ImagePreprocessor.preprocess_image(content, detect_orientation=False, denoise=False)
            plain_tokens, _, _ = self._get_document_tokens_and_pages(plain)
            if self._confident_words(plain_tokens) > good:
                processed, meta, tokens = plain, plain_meta, plain_tokens
                good = self._confident_words(plain_tokens)
            else:
                # Later passes re-read the pages of the version that is kept
                self._ocr_images, self.mean_confidence, self.skipped_ocr_pages = state
        if good >= 10 and good >= 0.4 * sum(1 for t in tokens if len(t["text"]) >= 3):
            return processed, meta
        turned, turned_meta = ImagePreprocessor.preprocess_image(content, detect_orientation=True)
        if not turned_meta["rotated_degrees"]:
            return processed, meta
        self._cache.clear()
        return turned, turned_meta

    def _get_document_tokens_and_pages(
        self,
        document_bytes: bytes,
        mime_type: Optional[str] = None,
        filename: str = "",
    ) -> Tuple[List[Dict[str, Any]], List[DocumentPageLayout], str]:
        """
        Extracts tokens and pages once per document.
        Supports PDFs (digital or scanned), single and multi-frame images, Office files and text files.
        """
        doc_hash = hashlib.sha256(document_bytes).hexdigest()
        if doc_hash in self._cache:
            return self._cache[doc_hash]

        all_tokens: List[Dict[str, Any]] = []
        pages: List[DocumentPageLayout] = []
        has_ocr = self.is_available()
        self.skipped_ocr_pages = 0
        self._ocr_images = {}
        ocr_used = 0

        structured_pages = extract_structured_pages_text(document_bytes, mime_type=mime_type, filename=filename)
        if structured_pages is not None:
            for page_number, page_text in enumerate(structured_pages, start=1):
                p_tokens = self._build_tokens_from_plain_text(page_text, page_number)
                all_tokens.extend(p_tokens)
                pages.append(self._page_layout(page_number, TEXT_PAGE_WIDTH, TEXT_PAGE_HEIGHT, p_tokens))
        elif document_bytes.startswith(b"%PDF"):
            import pypdfium2 as pdfium
            with PDFIUM_LOCK:
                pdf = pdfium.PdfDocument(document_bytes)
                page_total = len(pdf)
            try:
                for page_idx in range(page_total):
                    page_number = page_idx + 1
                    image = None
                    with PDFIUM_LOCK:
                        page = pdf[page_idx]
                        width, height = page.get_size()
                        p_tokens = self._pdf_page_tokens(page, page_number)
                        needs_ocr = sum(len(t["text"]) for t in p_tokens) < 15
                        if needs_ocr and has_ocr:
                            if ocr_used < settings.MAX_OCR_PAGES:
                                ocr_used += 1
                                # 300 DPI equivalent, capped for oversized pages
                                image = page.render(scale=safe_render_scale(page, 3.0)).to_pil().copy()
                            else:
                                self.skipped_ocr_pages += 1
                        page.close()
                    if image is not None:
                        p_tokens, image = self._ocr_best(image, page_number)
                        if len(self._ocr_images) < 3:
                            self._ocr_images[page_number] = image
                        width, height = image.size
                    all_tokens.extend(p_tokens)
                    pages.append(self._page_layout(page_number, width, height, p_tokens))
            finally:
                with PDFIUM_LOCK:
                    pdf.close()
        else:
            with Image.open(io.BytesIO(document_bytes)) as img:
                n_frames = max(1, int(getattr(img, "n_frames", 1)))
                for frame_idx in range(n_frames):
                    if n_frames > 1:
                        img.seek(frame_idx)
                    frame = img.convert("RGB")
                    p_tokens = []
                    if has_ocr:
                        if ocr_used < settings.MAX_OCR_PAGES:
                            ocr_used += 1
                            if n_frames > 1:
                                # Single images were already preprocessed by the pipeline
                                from app.pipeline.preprocessor import ImagePreprocessor, map_box_to_original
                                buf = io.BytesIO()
                                frame.save(buf, format="PNG")
                                cleaned, meta = ImagePreprocessor.preprocess_image(buf.getvalue())
                                with Image.open(io.BytesIO(cleaned)) as clean_img:
                                    p_tokens = self._ocr_image(clean_img.convert("RGB"), frame_idx + 1)
                                for i, t in enumerate(p_tokens):
                                    x, y, bw, bh = map_box_to_original(
                                        t["left"], t["top"], t["right"] - t["left"], t["bottom"] - t["top"], meta["transforms"]
                                    )
                                    extra = {k: t[k] for k in ("ocr", "line_num", "par_num", "block_num")}
                                    p_tokens[i] = self._token(t["text"], x, y, bw, bh, t["conf"], frame_idx + 1, True, **extra)
                            else:
                                p_tokens, frame = self._ocr_best(frame, frame_idx + 1)
                                self._ocr_images[frame_idx + 1] = frame
                        else:
                            self.skipped_ocr_pages += 1
                    all_tokens.extend(p_tokens)
                    pages.append(self._page_layout(frame_idx + 1, frame.width, frame.height, p_tokens))

        if not pages:
            pages = [DocumentPageLayout(page_number=1, width=1000, height=600, blocks=[])]

        self.mean_confidence = sum(t["conf"] for t in all_tokens) / len(all_tokens) if all_tokens else 0.0
        full_text = " ".join(t["text"] for t in all_tokens)
        self._cache[doc_hash] = (all_tokens, pages, full_text)
        return all_tokens, pages, full_text

    def _ocr_best(self, image: Image.Image, page_number: int) -> Tuple[List[Dict[str, Any]], Image.Image]:
        """Reads a page; if hardly anything is legible, evens out shadows and reads it again."""
        from app.pipeline.preprocessor import ImagePreprocessor
        tokens = self._ocr_image(image, page_number)
        good = self._confident_words(tokens)
        if good >= 12:
            return tokens, image
        flat = ImagePreprocessor.flatten_lighting(image)
        flat_tokens = self._ocr_image(flat, page_number)
        return (flat_tokens, flat) if self._confident_words(flat_tokens) > good else (tokens, image)

    def _can_process_without_ocr(self, document_bytes: bytes) -> bool:
        if document_bytes.startswith(b"%PDF"):
            return True
        return extract_structured_pages_text(document_bytes) is not None

    async def classify_document(self, document_bytes: bytes, filename: str = "") -> ClassificationResult:
        """
        Classifies document strictly by examining scored specific textual markers from real OCR/text tokens.
        Never defaults everything to 'emirates_id' due to matching 'emirates'.
        Requires specific markers like:
        - 784-XXXX-XXXXXXX-X / 'identity card' -> emirates_id
        - 'license no' / 'رخصة' -> uae_trade_license
        - 'invoice' / 'TRN' / 'فاتورة' -> commercial_invoice
        Otherwise returns 'unknown'.
        """
        if not self.is_available() and not self._can_process_without_ocr(document_bytes):
            return ClassificationResult(document_type_code="unknown", confidence=0.0, language="none")

        tokens, _, full_text = self._get_document_tokens_and_pages(document_bytes)
        combined = full_text.lower()
        norm_combined = normalize_arabic_digits(combined)

        # Detect language
        has_arabic = bool(re.search(r"[\u0600-\u06FF]", full_text))
        has_english = bool(re.search(r"[a-zA-Z]", full_text))
        if has_arabic and has_english:
            lang = "mixed"
        elif has_arabic:
            lang = "ara"
        elif has_english:
            lang = "eng"
        else:
            lang = "mixed"

        scores = {"emirates_id": 0, "uae_trade_license": 0, "commercial_invoice": 0}

        # 1. Emirates ID Markers (Require specific markers, never match bare "emirates")
        if re.search(r"\b784[\-\s]?\d{4}[\-\s]?\d{7}[\-\s]?\d\b", norm_combined):
            scores["emirates_id"] += 12
        elif "784-" in norm_combined or "784 " in norm_combined:
            scores["emirates_id"] += 6

        if any(m in combined for m in ["identity card", "resident identity card", "بطاقة هوية", "الهوية الإماراتية", "بطاقة الهوية"]):
            scores["emirates_id"] += 8

        # 2. Trade License Markers
        if any(m in combined for m in ["license no", "trade license", "commercial license", "professional license"]):
            scores["uae_trade_license"] += 8
        if any(m in combined for m in ["رخصة تجارية", "رخصة مهنية", "رخصة", "تنمية اقتصادية", "دائرة التنمية", "economic development"]):
            scores["uae_trade_license"] += 8

        # 3. Commercial Invoice Markers
        if any(m in combined for m in ["tax invoice", "commercial invoice", "invoice no", "فاتورة ضريبية", "فاتورة"]):
            scores["commercial_invoice"] += 8
        if re.search(r"\btrn\b", combined) or any(m in combined for m in ["tax registration number", "رقم التسجيل الضريبي"]):
            scores["commercial_invoice"] += 8
        if any(m in combined for m in ["vat amount", "total amount", "المبلغ الإجمالي"]):
            scores["commercial_invoice"] += 4

        best_type, best_score = max(scores.items(), key=lambda item: item[1])

        if best_score >= 6:
            conf = min(0.98, round(0.70 + (best_score * 0.03), 2))
            return ClassificationResult(document_type_code=best_type, confidence=conf, language=lang)

        return ClassificationResult(document_type_code="unknown", confidence=0.30, language=lang)

    async def extract_fields(
        self,
        document_bytes: bytes,
        document_type_code: str,
        schema_definition: Dict[str, Any]
    ) -> ExtractionResult:
        """
        Extracts fields from document tokens.
        If OCR is required but not installed, returns empty fields with confidence 0.0.
        """
        specs = normalize_specs(schema_definition)
        if not specs:
            from app.schemas.document_type import DEFAULT_DOCUMENT_TYPES
            default = next((d for d in DEFAULT_DOCUMENT_TYPES if d["code"] == document_type_code), None)
            if default:
                specs = normalize_specs(default["schema"].model_dump())

        if not self.is_available() and not self._can_process_without_ocr(document_bytes):
            keys = [s["key"] for s in specs]
            if document_type_code == "emirates_id":
                keys = list(dict.fromkeys(["id_number"] + [s["key"] for s in EMIRATES_ID_FIELDS] + keys))
            return ExtractionResult(
                document_type_code=document_type_code,
                overall_confidence=0.0,
                fields=[empty_field(k) for k in keys],
                pages=[DocumentPageLayout(page_number=1, width=1000, height=600, blocks=[])],
                backend_used="local_no_ocr"
            )

        tokens, pages, _ = self._get_document_tokens_and_pages(document_bytes)
        if document_type_code == "emirates_id":
            fields = extract_emirates_id(specs, tokens)
        else:
            fields = extract_by_labels(specs, tokens)
        fields = self._fill_from_english_pass(document_type_code, specs, fields)
        fields = self._rescue_pass(document_type_code, specs, fields)
        if document_type_code == "emirates_id":
            fields = self._recheck_arabic_name(specs, fields)
        fields = [self._distrust_mixed_script(f) for f in fields]

        found = [f for f in fields if f.value is not None]
        overall = sum(f.confidence for f in found) / len(found) if found else 0.0
        return ExtractionResult(
            document_type_code=document_type_code,
            overall_confidence=round(overall, 2),
            fields=fields,
            pages=pages,
            backend_used=self.backend_name
        )

    def _fill_from_english_pass(self, document_type_code, specs, fields):
        """
        The combined Arabic+English model often drops digits and Latin text that follow Arabic words.
        Re-reads the first pages in English only, to fill fields the first pass missed.
        """
        def needs_retry(f) -> bool:
            if f.field_name.endswith("_ar"):
                return False
            if self._is_mixed_script(f):
                return True
            if f.field_name == "id_number" and f.value:
                return not validate_emirates_id_number(f.value)[0]
            if f.field_name == "trn" and f.value:
                return re.fullmatch(r"100\d{12}", f.value) is None
            return f.value is None

        if not self._ocr_images or not any(needs_retry(f) for f in fields):
            return fields
        by_key = self._reread(document_type_code, specs, lambda image: image, "eng")

        merged = []
        for f in fields:
            alt = by_key.get(f.field_name)
            if alt and alt.value and needs_retry(f):
                typed = f.field_name in ("id_number", "trn", "sex") or any(
                    s["key"] == f.field_name and s.get("data_type") in ("date", "number", "currency") for s in specs
                )
                # Free text next to unread Arabic is unreliable: require solid confidence
                if self._is_mixed_script(f):
                    # Only as a correction of what the first pass read, never as new text
                    run = self._latin_tail(f.value)
                    if alt.confidence >= 0.8 and run and alt.value.endswith(run):
                        f = alt
                elif (typed or alt.confidence >= 0.8) and (f.value is None or not needs_retry(alt)):
                    f = alt
            merged.append(f)
        return merged

    def _reread(self, document_type_code, specs, transform, lang: str) -> Dict[str, Any]:
        """Fields read from the first scanned pages after an image transform."""
        tokens = []
        for page_number, image in self._ocr_images.items():
            tokens.extend(self._ocr_image(transform(image), page_number, lang=lang))
        if document_type_code == "emirates_id":
            found = extract_emirates_id(specs, tokens)
        else:
            found = extract_by_labels(specs, tokens)
        return {f.field_name: f for f in found}

    @staticmethod
    def _is_mixed_script(f) -> bool:
        return bool(
            f.value and not f.field_name.endswith("_ar")
            and re.search(r"[\u0621-\u064a]", f.value) and re.search(r"[A-Za-z]{2}", f.value)
        )

    @staticmethod
    def _latin_tail(value: str) -> str:
        """The text after the last Arabic word."""
        return re.split(r"[\u0621-\u064a]\S*\s*", value)[-1].strip()

    def _distrust_mixed_script(self, f):
        """A stray Arabic word inside an English value is a misread label or letter: always for a reviewer."""
        if self._is_mixed_script(f):
            tail = self._latin_tail(f.value)
            # Label remains in front of the value
            if len(tail.split()) >= 4:
                f.value = tail
            f.confidence = min(f.confidence, 0.6)
        return f

    def _rescue_pass(self, document_type_code, specs, fields):
        """Fills fields that are still missing, or fail their own check digits, from a shadow-free, smoothed copy."""
        def broken(f) -> bool:
            if f.field_name == "id_number":
                return not f.value or not validate_emirates_id_number(f.value)[0]
            if f.field_name == "trn":
                return not f.value or re.fullmatch(r"100\d{12}", f.value) is None
            return f.value is None

        required = {"id_number", "full_name_en", "full_name_ar", "date_of_birth", "expiry_date", "sex", "nationality_en"}
        keys = required if document_type_code == "emirates_id" else {s["key"] for s in specs}
        # Custom types often have optional fields: only a mostly unread document is worth another pass
        standard = document_type_code in ("emirates_id", "uae_trade_license", "commercial_invoice")
        missing = [f for f in fields if f.field_name in keys and broken(f)]
        if not self._ocr_images or not missing or (not standard and len(missing) <= len(keys) / 2):
            return fields
        from app.pipeline.preprocessor import ImagePreprocessor
        by_key = self._reread(document_type_code, specs, ImagePreprocessor.smooth, "ara+eng")
        for i, f in enumerate(fields):
            alt = by_key.get(f.field_name)
            if f.field_name in keys and broken(f) and alt and not broken(alt) and alt.confidence >= 0.5:
                fields[i] = alt
        return fields

    def _recheck_arabic_name(self, specs, fields):
        """If the Arabic name is missing or does not agree with the Latin one, reads it again on its own."""
        by_key = {f.field_name: f for f in fields}
        latin, arabic = by_key.get("full_name_en"), by_key.get("full_name_ar")
        if not self._ocr_images or not latin or not arabic or not latin.value:
            return fields
        if arabic.value and names_agree(latin.value, arabic.value):
            return fields
        from app.pipeline.preprocessor import ImagePreprocessor
        attempts = (
            (lambda image: image, "ara"),
            (ImagePreprocessor.smooth, "ara"),
            # Both scripts again, so the Latin name can locate the Arabic one when its label is unreadable
            (ImagePreprocessor.flatten_lighting, "ara+eng"),
        )
        for transform, lang in attempts:
            alt = self._reread("emirates_id", specs, transform, lang).get("full_name_ar")
            if alt and names_agree(latin.value, alt.value):
                return [alt if f.field_name == "full_name_ar" else f for f in fields]
        return fields

    def _ocr_image(self, img: Image.Image, page_number: int, lang: str = "ara+eng") -> List[Dict[str, Any]]:
        """OCR word tokens with boxes via Tesseract."""
        tess_cmd = self.get_tesseract_cmd()
        if not tess_cmd:
            return []
        import pytesseract
        pytesseract.pytesseract.tesseract_cmd = tess_cmd
        data = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT, timeout=120)
        img_w, img_h = img.size
        tokens = []
        for i, raw in enumerate(data.get("text", [])):
            text = BIDI_MARKS.sub("", str(raw)).strip()
            conf = float(data["conf"][i]) if str(data["conf"][i]).strip() else -1.0
            if not text or conf < 0:
                continue
            tokens.append(self._token(
                text,
                float(data["left"][i]) / img_w,
                float(data["top"][i]) / img_h,
                float(data["width"][i]) / img_w,
                float(data["height"][i]) / img_h,
                max(0.0, min(1.0, round(conf / 100.0, 4))),
                page_number,
                True,
                ocr=True,
                line_num=data["line_num"][i],
                par_num=data["par_num"][i],
                block_num=data["block_num"][i],
            ))
        return tokens
