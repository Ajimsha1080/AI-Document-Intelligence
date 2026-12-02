import io
import math
import re
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image, ImageFilter, ImageOps

TARGET_LONG_SIDE = 2000
MAX_DESKEW_DEGREES = 10.0
MIN_DESKEW_DEGREES = 0.4


class ImagePreprocessor:
    """
    Prepares document images for OCR without any network access:
    EXIF and OSD orientation, deskew, upscaling and light noise reduction.
    Geometric steps are recorded so boxes can be mapped back onto the original image.
    """

    @classmethod
    def preprocess_image(cls, content: bytes, detect_orientation: bool = True, denoise: bool = True) -> Tuple[bytes, Dict[str, Any]]:
        """Returns (processed_png_bytes, metadata). Non-images are returned unchanged."""
        meta: Dict[str, Any] = {
            "rotated_degrees": 0,
            "deskew_angle": 0.0,
            "denoised": False,
            "noisy": False,
            "upscaled": False,
            "original_width": 0,
            "original_height": 0,
            "processed_width": 0,
            "processed_height": 0,
            "resolution_adequate": True,
            # (angle, size_before, size_after) in the order applied
            "transforms": [],
        }

        try:
            img = Image.open(io.BytesIO(content))
            img.load()
        except Exception:
            # Not an image (text/Office): leave untouched
            return content, meta

        meta["original_width"], meta["original_height"] = img.size

        # 1. Camera orientation. The preview applies the same step, so it is not recorded.
        try:
            img = ImageOps.exif_transpose(img) or img
        except Exception:
            pass
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")

        # 2. Quarter turns, only when Tesseract OSD is explicit about it
        quarter = cls._osd_rotation(img) if detect_orientation else 0
        if quarter:
            img = cls._rotate(img, 360 - quarter, meta)
            meta["rotated_degrees"] = quarter

        w, h = img.size
        meta["resolution_adequate"] = max(w, h) >= 600

        # 3. Remove speckles at native resolution, only when present: smoothing clean text hurts OCR.
        # The test cannot tell speckles from the edges of small, crisp text, so callers that can
        # run OCR also try denoise=False and keep whichever reads better.
        meta["noisy"] = cls._is_noisy(img)
        if meta["noisy"] and denoise:
            img = img.filter(ImageFilter.MedianFilter(3))
            meta["denoised"] = True

        # 4. Upscale small scans for OCR
        if max(w, h) < TARGET_LONG_SIDE:
            factor = min(3.0, TARGET_LONG_SIDE / max(w, h))
            img = img.resize((int(w * factor), int(h * factor)), Image.Resampling.LANCZOS)
            meta["upscaled"] = True

        # 5. Deskew
        angle = cls.estimate_skew(img)
        if abs(angle) >= MIN_DESKEW_DEGREES:
            img = cls._rotate(img, angle, meta)
            meta["deskew_angle"] = angle

        meta["processed_width"], meta["processed_height"] = img.size
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue(), meta

    @staticmethod
    def _osd_rotation(img: Image.Image) -> int:
        try:
            from app.services.model_engine.local_ocr_adapter import LocalOCRAdapter
            tess_cmd = LocalOCRAdapter.get_tesseract_cmd()
            if not tess_cmd:
                return 0
            import pytesseract
            pytesseract.pytesseract.tesseract_cmd = tess_cmd
            osd = pytesseract.image_to_osd(img, timeout=30)
            rotate = re.search(r"Rotate:\s*(\d+)", osd)
            confidence = re.search(r"Orientation confidence:\s*([\d.]+)", osd)
            degrees = int(rotate.group(1)) if rotate else 0
            if degrees in (90, 180, 270) and confidence and float(confidence.group(1)) >= 2.0:
                return degrees
        except Exception:
            pass
        return 0

    @staticmethod
    def _rotate(img: Image.Image, angle: float, meta: Dict[str, Any]) -> Image.Image:
        before = img.size
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255))
        meta["transforms"].append((float(angle), before, img.size))
        return img

    @staticmethod
    def flatten_lighting(img: Image.Image) -> Image.Image:
        """Divides the page by its own background (local maximum, smoothed). Returns grayscale as RGB."""
        gray = img.convert("L")
        small = gray.resize((max(1, gray.width // 4), max(1, gray.height // 4)), Image.Resampling.BILINEAR)
        background = small.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.BoxBlur(12))
        background = background.resize(gray.size, Image.Resampling.BILINEAR)
        # Dark areas (photos, reversed headings) are left alone instead of being stretched to noise
        base = np.maximum(np.asarray(background, dtype=np.float32), 90)
        flat = np.clip(np.asarray(gray, dtype=np.float32) / base * 255, 0, 255).astype(np.uint8)
        return Image.fromarray(flat).convert("RGB")

    @classmethod
    def smooth(cls, img: Image.Image) -> Image.Image:
        """A shadow-free copy with specks and compression noise removed."""
        return cls.flatten_lighting(img.filter(ImageFilter.MedianFilter(5)))

    @staticmethod
    def _is_noisy(img: Image.Image) -> bool:
        gray = img.convert("L")
        a = np.asarray(gray, dtype=np.int16)
        b = np.asarray(gray.filter(ImageFilter.MedianFilter(3)), dtype=np.int16)
        c = np.asarray(gray.filter(ImageFilter.MedianFilter(5)), dtype=np.int16)
        # Single stray pixels on an otherwise even background, not text edges
        return float(np.mean((np.abs(a - b) > 40) & (np.abs(b - c) < 15))) > 0.006

    @staticmethod
    def estimate_skew(img: Image.Image) -> float:
        """Rotation (degrees, counter-clockwise) that makes text rows sharpest; 0.0 when unclear."""
        gray = img.convert("L")
        scale = 800 / max(gray.size)
        if scale < 1:
            gray = gray.resize((max(1, int(gray.width * scale)), max(1, int(gray.height * scale))), Image.Resampling.BILINEAR)
        arr = np.asarray(gray, dtype=np.float32)
        # Local contrast: robust to shadows and coloured bands
        local = np.asarray(gray.filter(ImageFilter.BoxBlur(12)), dtype=np.float32)
        ink = Image.fromarray(((local - arr) > 18).astype(np.uint8) * 255)

        def score(angle: float) -> float:
            rows = np.asarray(ink.rotate(angle, resample=Image.Resampling.NEAREST), dtype=np.float32).sum(axis=1)
            return float(np.sum(np.diff(rows) ** 2))

        base = score(0.0)
        if base <= 0:
            return 0.0
        coarse = max(np.arange(-MAX_DESKEW_DEGREES, MAX_DESKEW_DEGREES + 0.1, 1.0), key=lambda a: score(float(a)))
        best = max(np.arange(coarse - 1.0, coarse + 1.01, 0.2), key=lambda a: score(float(a)))
        return round(float(best), 2) if score(float(best)) > base * 1.15 else 0.0


def map_box_to_original(
    x: float, y: float, width: float, height: float, transforms: List[Tuple[float, Tuple[int, int], Tuple[int, int]]]
) -> Tuple[float, float, float, float]:
    """Maps a normalized box on the processed image back to the original image."""
    corners = [(x, y), (x + width, y), (x, y + height), (x + width, y + height)]
    for angle, (w_in, h_in), (w_out, h_out) in reversed(transforms):
        theta = math.radians(angle)
        cos, sin = math.cos(theta), math.sin(theta)
        mapped = []
        for cx, cy in corners:
            dx, dy = cx * w_out - w_out / 2, cy * h_out - h_out / 2
            mapped.append((
                (cos * dx - sin * dy + w_in / 2) / w_in,
                (sin * dx + cos * dy + h_in / 2) / h_in,
            ))
        corners = mapped
    xs = [min(1.0, max(0.0, c[0])) for c in corners]
    ys = [min(1.0, max(0.0, c[1])) for c in corners]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
