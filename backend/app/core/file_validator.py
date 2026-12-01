import json
import os
from typing import Optional
from fastapi import HTTPException, status
import filetype
from app.core.config import settings
from app.services.document_text_extractor import (
    OOXML_EXCEL_MIME,
    OOXML_PPT_MIME,
    OOXML_WORD_MIME,
    detect_ooxml_mime,
    is_safe_utf8_text,
)

# Allowed verified MIME types: PDF, raster images, OOXML Office docs, and safe UTF-8 text formats.
# SVG and executables are strictly prohibited.
ALLOWED_MIME_TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tiff",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/gif": ".gif",
    OOXML_WORD_MIME: ".docx",
    OOXML_EXCEL_MIME: ".xlsx",
    OOXML_PPT_MIME: ".pptx",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "text/markdown": ".md",
    "application/json": ".json",
}

MIME_TO_EXTENSIONS = {
    "application/pdf": [".pdf"],
    "image/jpeg": [".jpg", ".jpeg"],
    "image/png": [".png"],
    "image/tiff": [".tif", ".tiff"],
    "image/webp": [".webp"],
    "image/bmp": [".bmp"],
    "image/gif": [".gif"],
    OOXML_WORD_MIME: [".docx"],
    OOXML_EXCEL_MIME: [".xlsx"],
    OOXML_PPT_MIME: [".pptx"],
    "text/plain": [".txt", ".log"],
    "text/csv": [".csv", ".tsv"],
    "text/markdown": [".md", ".markdown"],
    "application/json": [".json"],
}

TEXT_EXTENSION_TO_MIME = {
    ".txt": "text/plain",
    ".log": "text/plain",
    ".csv": "text/csv",
    ".tsv": "text/csv",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".json": "application/json",
}

BLOCKED_EXTENSIONS = {".svg", ".svgz", ".html", ".htm", ".exe", ".dll", ".bat", ".cmd", ".ps1", ".sh", ".js"}


def validate_magic_bytes(content: bytes, filename: Optional[str] = None) -> str:
    """
    Validates document content using magic bytes, OOXML container manifests, and safe UTF-8 checks.
    Prevents file extension spoofing attacks (e.g., executable disguised as PDF/PNG/DOCX).
    SVG and script/executable formats are strictly prohibited.
    Returns verified MIME type or raises HTTPException.
    """
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty file uploaded. Content cannot be zero bytes."
        )

    ext = os.path.splitext(filename)[1].lower() if filename else ""
    head_lower = content[:4096].lower()

    # 1. Prohibit SVG & dangerous active-content payloads explicitly
    if ext in BLOCKED_EXTENSIONS or b"<svg" in head_lower or b"<script" in head_lower:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Unsupported or prohibited file format for security reasons. "
                "Allowed formats: PDF, PNG, JPG, TIFF, WEBP, BMP, GIF, DOCX, XLSX, PPTX, TXT, CSV, MD, JSON."
            )
        )

    # 2. Check binary magic signatures with filetype library
    kind = filetype.guess(content[:2048])
    mime = kind.mime if kind else None

    # 3. Fallback check for raw signatures (PDF/images/OOXML/UTF-8 text)
    if not mime or mime == "application/zip":
        ooxml_mime = detect_ooxml_mime(content)
        if ooxml_mime:
            mime = ooxml_mime

    if not mime:
        if content.startswith(b"%PDF"):
            mime = "application/pdf"
        elif content.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        elif content.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif content.startswith(b"II*\x00") or content.startswith(b"MM\x00*"):
            mime = "image/tiff"
        elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
            mime = "image/webp"
        elif content.startswith(b"BM"):
            mime = "image/bmp"
        elif content.startswith(b"GIF87a") or content.startswith(b"GIF89a"):
            mime = "image/gif"
        elif is_safe_utf8_text(content):
            if ext in TEXT_EXTENSION_TO_MIME:
                mime = TEXT_EXTENSION_TO_MIME[ext]
            elif not ext:
                mime = "text/plain"

    # Reject BMP masquerading or broken header ambiguity when BMP is small binary noise unless BMP header valid
    if mime == "image/bmp":
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(content)) as img:
                img.verify()
        except Exception:
            mime = None

    if mime == "application/json":
        try:
            json.loads(content.decode("utf-8-sig"))
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Malformed JSON document."
            )

    if not mime or mime not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported or invalid file format (detected: {mime or 'unknown'}). "
                f"Supported formats: PDF, JPG, PNG, TIFF, WEBP, BMP, GIF, DOCX, XLSX, PPTX, TXT, CSV, MD, JSON."
            )
        )

    # 4. Check extension match to prevent extension spoofing
    if filename:
        allowed_exts = MIME_TO_EXTENSIONS.get(mime, [])
        if ext and ext not in allowed_exts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File extension '{ext}' does not match detected content type '{mime}'."
            )

    # 5. For PDFs, verify integrity and reject encrypted or malformed files
    if mime == "application/pdf":
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(content)
            # Check for encrypted PDF
            if hasattr(pdf, "is_encrypted") and pdf.is_encrypted():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Encrypted or password-protected PDF files cannot be processed. Please provide an unencrypted document."
                )
            if len(pdf) == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Malformed or empty PDF file. No pages found."
                )
        except HTTPException:
            raise
        except Exception as e:
            err_msg = str(e).lower()
            if "password" in err_msg or "encrypt" in err_msg:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Encrypted or password-protected PDF files cannot be processed. Please provide an unencrypted document."
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Malformed or unreadable PDF document: {e}"
            )

    return mime

def validate_file_size(content_length: int) -> None:
    """Validates that file content does not exceed configured size ceiling."""
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if content_length > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum permissible size of {settings.MAX_UPLOAD_SIZE_MB}MB."
        )
