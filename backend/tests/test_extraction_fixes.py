"""Extraction fixes found by uploading the repository's own sample documents."""
import os

import pytest

from app.pipeline.preprocessor import ImagePreprocessor
from app.services.model_engine.field_extraction import (
    VALID_ID_CONFIDENCE,
    extract_by_labels,
    extract_emirates_id,
)
from app.services.model_engine.local_ocr_adapter import LocalOCRAdapter

SAMPLES = os.path.join(os.path.dirname(__file__), "..", "..", "sample_documents")
needs_ocr = pytest.mark.skipif(not LocalOCRAdapter.is_available(), reason="Tesseract is not installed")


def tok(text, x, y, w=0.08, h=0.03, conf=0.95):
    """An OCR word at page position (x, y), as Tesseract would report it."""
    return LocalOCRAdapter._token(text, x, y, w, h, conf, 1, True, ocr=True, line_num=0, par_num=0, block_num=0)


def sample(name: str) -> bytes:
    with open(os.path.join(SAMPLES, name), "rb") as f:
        return f.read()


def test_noise_check_is_reported_for_choosing_a_read():
    """The noise test fires on the sample card's small crisp text; prepare_image then compares both reads."""
    _, meta = ImagePreprocessor.preprocess_image(sample("synthetic_emirates_id_front.png"), detect_orientation=False)
    assert meta["upscaled"] and meta["noisy"] and meta["denoised"]
    _, plain = ImagePreprocessor.preprocess_image(sample("synthetic_emirates_id_front.png"), detect_orientation=False, denoise=False)
    assert plain["noisy"] and not plain["denoised"]


def test_id_number_with_valid_check_digit_is_trusted():
    # Red print: Tesseract is unsure, but the check digit confirms every digit
    tokens = [tok("784-1988-1234567-0", 0.3, 0.4, w=0.4, conf=0.37)]
    field = extract_emirates_id([], tokens)[0]
    assert field.value == "784-1988-1234567-0" and field.confidence == VALID_ID_CONFIDENCE


def test_language_marker_after_label_is_not_part_of_value():
    tokens = [tok("Company", 0.05, 0.2), tok("Name", 0.14, 0.2), tok("(EN):", 0.2, 0.2),
              tok("GULF", 0.45, 0.2), tok("HORIZON", 0.52, 0.2), tok("L.L.c.", 0.62, 0.2)]
    field = extract_by_labels([{"key": "company_name_en"}], tokens)[0]
    assert field.value == "GULF HORIZON L.L.C."


def test_arabic_value_under_right_aligned_label():
    """An Arabic label alone at the right edge, with the name on the line below, extending leftwards."""
    tokens = [
        tok(":الاسم", 0.88, 0.50, w=0.06),
        tok("الشامسي", 0.62, 0.56), tok("سيف", 0.71, 0.56), tok("راشد", 0.79, 0.56), tok("سالم", 0.87, 0.56),
    ]
    field = extract_by_labels([{"key": "full_name_ar"}], tokens)[0]
    assert field.value == "سالم راشد سيف الشامسي"


def test_arabic_name_found_beside_latin_name_when_its_label_is_unreadable():
    tokens = [
        tok("au", 0.88, 0.50, conf=0.2), tok("I:", 0.92, 0.50, conf=0.2),
        tok("الشامسي", 0.62, 0.56), tok("سيف", 0.71, 0.56), tok("راشد", 0.79, 0.56), tok("سالم", 0.87, 0.56),
        tok("Name:", 0.30, 0.66),
        tok("SALEM", 0.30, 0.72), tok("RASHED", 0.39, 0.72), tok("SAIF", 0.48, 0.72),
        tok("AL", 0.55, 0.72), tok("SHAMSI", 0.60, 0.72),
    ]
    values = {f.field_name: f.value for f in extract_emirates_id([], tokens)}
    assert values["full_name_en"] == "SALEM RASHED SAIF AL SHAMSI"
    assert values["full_name_ar"] == "سالم راشد سيف الشامسي"


@needs_ocr
@pytest.mark.asyncio
async def test_sample_emirates_id_reads_completely():
    adapter = LocalOCRAdapter()
    image, _ = adapter.prepare_image(sample("synthetic_emirates_id_front.png"))
    result = await adapter.extract_fields(image, "emirates_id", {})
    values = {f.field_name: f.value for f in result.fields}
    assert values["id_number"] == "784-1988-1234567-0"
    assert values["full_name_en"] == "SALEM RASHED SAIF AL SHAMSI"
    assert values["full_name_ar"] == "سالم راشد سيف الشامسي"
    assert values["nationality_en"] == "United Arab Emirates"
    assert values["date_of_birth"] == "1988-04-15"
    assert values["expiry_date"] == "2028-04-14"
