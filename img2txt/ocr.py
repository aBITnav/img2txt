"""OCR and optional Google Cloud Storage helpers for Code on Paper (img2txt).

Supports:
1. Google Cloud Vision API (v3+) when ``GOOGLE_APPLICATION_CREDENTIALS`` points
   to a valid service-account JSON file.
2. Local offline OCR fallback via Tesseract (``pytesseract`` + ``tesseract`` binary)
   when installed.
3. Strict validation of uploaded image files (non-empty, size limit, extension,
   MIME type, and decoded image integrity).
"""

from __future__ import annotations

import io
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ALLOWED_IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
)
ALLOWED_IMAGE_CONTENT_TYPES = frozenset(
    {
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
        "image/bmp",
        "image/tiff",
        "image/gif",
    }
)
ALLOWED_PIL_FORMATS = frozenset({"JPEG", "PNG", "WEBP", "BMP", "TIFF", "GIF"})
DEFAULT_LANGUAGE_HINTS = ("en-t-i0-handwrit",)
DEFAULT_MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB


class ImageValidationError(ValueError):
    """Raised when an uploaded or local image fails validation."""


class OCRConfigurationError(RuntimeError):
    """Raised when no usable OCR backend is configured or available."""


class OCRProcessingError(RuntimeError):
    """Raised when an OCR backend fails while processing a valid image."""


@dataclass(frozen=True)
class OCRResult:
    """Structured OCR output returned by any configured backend."""

    text: str
    backend: str
    language_hints: List[str] = field(default_factory=list)
    blocks: List[Dict[str, Any]] = field(default_factory=list)
    image_format: Optional[str] = None


def _detect_magic_format(data: bytes) -> Optional[str]:
    """Minimal magic-byte check used only when Pillow is unavailable."""
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if data.startswith(b"BM"):
        return "BMP"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "TIFF"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def validate_image_bytes(
    image_bytes: bytes,
    *,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    max_size_bytes: int = DEFAULT_MAX_UPLOAD_SIZE_BYTES,
) -> str:
    """Validate raw image bytes for size, file type, and integrity.

    Returns the detected canonical image format (e.g. ``"JPEG"``, ``"PNG"``).
    Raises :class:`ImageValidationError` if validation fails.
    """
    if not image_bytes:
        raise ImageValidationError("Image file is empty.")

    if len(image_bytes) > max_size_bytes:
        max_mb = max_size_bytes / (1024 * 1024)
        raise ImageValidationError(
            f"Image exceeds the maximum allowed size of {max_mb:.1f} MB."
        )

    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_IMAGE_EXTENSIONS:
            allowed = ", ".join(sorted(ALLOWED_IMAGE_EXTENSIONS))
            raise ImageValidationError(
                f"Unsupported file extension '{suffix or '(none)'}'. Allowed: {allowed}."
            )

    if content_type:
        normalized_ct = content_type.split(";", 1)[0].strip().lower()
        if normalized_ct not in ALLOWED_IMAGE_CONTENT_TYPES:
            raise ImageValidationError(
                f"Unsupported content type '{normalized_ct}'. Please upload a valid image."
            )

    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        detected = _detect_magic_format(image_bytes)
        if detected is None:
            raise ImageValidationError(
                "Uploaded file does not appear to be a valid supported image."
            )
        return detected

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            detected_format = (img.format or "").upper()
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageValidationError(
            "Uploaded file is not a valid or readable image."
        ) from exc

    if detected_format not in ALLOWED_PIL_FORMATS:
        raise ImageValidationError(
            f"Unsupported image format '{detected_format or 'unknown'}'."
        )

    return detected_format


def is_google_vision_configured() -> bool:
    """Return True when GCP credentials exist on disk and the Vision SDK is installed."""
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if not creds_path:
        return False
    if not Path(creds_path).expanduser().is_file():
        return False
    try:
        import google.cloud.vision  # noqa: F401
    except ImportError:
        return False
    return True


def is_tesseract_available() -> bool:
    """Return True when pytesseract, Pillow, and the tesseract binary are available."""
    if shutil.which("tesseract") is None:
        return False
    try:
        import PIL.Image  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


def get_backend_status() -> Dict[str, Any]:
    """Return availability metadata for OCR backends (safe for health checks/UI)."""
    return {
        "configured_mode": os.environ.get("OCR_BACKEND", "auto").strip().lower() or "auto",
        "google_cloud_vision": is_google_vision_configured(),
        "tesseract": is_tesseract_available(),
    }


def _ocr_with_google_vision(
    image_bytes: bytes,
    language_hints: Sequence[str],
    image_format: Optional[str],
) -> OCRResult:
    if not is_google_vision_configured():
        raise OCRConfigurationError(
            "Google Cloud Vision is not configured. Set GOOGLE_APPLICATION_CREDENTIALS "
            "to the path of a valid GCP service account JSON file and install "
            "`google-cloud-vision`."
        )

    from google.cloud import vision

    try:
        client = vision.ImageAnnotatorClient()
        image = vision.Image(content=image_bytes)
        image_context = vision.ImageContext(language_hints=list(language_hints))
        response = client.document_text_detection(
            image=image, image_context=image_context
        )
    except Exception as exc:
        raise OCRProcessingError(
            f"Google Cloud Vision request failed: {exc}"
        ) from exc

    if getattr(response, "error", None) and response.error.message:
        raise OCRProcessingError(
            f"Google Cloud Vision API error: {response.error.message}"
        )

    annotation = response.full_text_annotation
    full_text = annotation.text if annotation and annotation.text else ""

    blocks: List[Dict[str, Any]] = []
    if annotation and getattr(annotation, "pages", None):
        for page in annotation.pages:
            for block in page.blocks:
                words: List[Dict[str, Any]] = []
                for paragraph in block.paragraphs:
                    for word in paragraph.words:
                        word_text = "".join(symbol.text for symbol in word.symbols)
                        words.append(
                            {
                                "text": word_text,
                                "confidence": round(float(word.confidence), 4),
                            }
                        )
                blocks.append(
                    {
                        "confidence": round(float(block.confidence), 4),
                        "words": words,
                    }
                )

    return OCRResult(
        text=full_text,
        backend="google_cloud_vision",
        language_hints=list(language_hints),
        blocks=blocks,
        image_format=image_format,
    )


def _ocr_with_tesseract(
    image_bytes: bytes,
    language_hints: Sequence[str],
    image_format: Optional[str],
) -> OCRResult:
    if not is_tesseract_available():
        raise OCRConfigurationError(
            "Local Tesseract OCR is not available. Install the `tesseract-ocr` "
            "system package alongside `pytesseract` and `pillow`."
        )

    from PIL import Image
    import pytesseract

    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            text = pytesseract.image_to_string(img)
    except Exception as exc:
        raise OCRProcessingError(f"Tesseract OCR failed: {exc}") from exc

    return OCRResult(
        text=text.strip(),
        backend="tesseract",
        language_hints=list(language_hints),
        blocks=[],
        image_format=image_format,
    )


def extract_text_from_bytes(
    image_bytes: bytes,
    *,
    filename: Optional[str] = None,
    content_type: Optional[str] = None,
    max_size_bytes: int = DEFAULT_MAX_UPLOAD_SIZE_BYTES,
    language_hints: Sequence[str] = DEFAULT_LANGUAGE_HINTS,
    backend: Optional[str] = None,
) -> OCRResult:
    """Validate an image payload and extract handwritten/printed text via OCR."""
    detected_format = validate_image_bytes(
        image_bytes,
        filename=filename,
        content_type=content_type,
        max_size_bytes=max_size_bytes,
    )

    selected_backend = (
        backend or os.environ.get("OCR_BACKEND", "auto")
    ).strip().lower() or "auto"

    if selected_backend in {"google_vision", "google_cloud_vision", "gcp"}:
        return _ocr_with_google_vision(image_bytes, language_hints, detected_format)

    if selected_backend == "tesseract":
        return _ocr_with_tesseract(image_bytes, language_hints, detected_format)

    if selected_backend != "auto":
        raise OCRConfigurationError(
            f"Unknown OCR_BACKEND '{selected_backend}'. "
            "Expected one of: auto, google_vision, tesseract."
        )

    if is_google_vision_configured():
        return _ocr_with_google_vision(image_bytes, language_hints, detected_format)

    if is_tesseract_available():
        return _ocr_with_tesseract(image_bytes, language_hints, detected_format)

    raise OCRConfigurationError(
        "No OCR backend is currently available. Configure GOOGLE_APPLICATION_CREDENTIALS "
        "for Google Cloud Vision API, or install `tesseract-ocr` and `pytesseract` for "
        "offline local OCR."
    )


def extract_text_from_file(
    image_path: str | Path,
    *,
    max_size_bytes: int = DEFAULT_MAX_UPLOAD_SIZE_BYTES,
    language_hints: Sequence[str] = DEFAULT_LANGUAGE_HINTS,
    backend: Optional[str] = None,
) -> OCRResult:
    """Read, validate, and run OCR on a local image file."""
    path = Path(image_path).expanduser().resolve()
    if not path.is_file():
        raise ImageValidationError(f"Image file not found: {path}")

    return extract_text_from_bytes(
        path.read_bytes(),
        filename=path.name,
        max_size_bytes=max_size_bytes,
        language_hints=language_hints,
        backend=backend,
    )


def download_blob(
    bucket_name: str, source_blob_name: str, destination_path: str | Path
) -> Path:
    """Download a file from Google Cloud Storage to ``destination_path``."""
    if not bucket_name:
        raise OCRConfigurationError(
            "GCS_BUCKET_NAME is not configured. Set GCS_BUCKET_NAME in your environment."
        )
    if not is_google_vision_configured():
        raise OCRConfigurationError(
            "GOOGLE_APPLICATION_CREDENTIALS must point to a valid GCP credentials file "
            "to use Google Cloud Storage."
        )

    from google.cloud import storage

    dest = Path(destination_path)
    storage_client = storage.Client()
    bucket = storage_client.bucket(bucket_name)
    blob = bucket.blob(source_blob_name)
    blob.download_to_filename(str(dest))
    return dest


def upload_blob(
    bucket_name: str, source_path: str | Path, destination_blob_name: str
) -> None:
    """Upload a local file to Google Cloud Storage."""
    if not bucket_name:
        raise OCRConfigurationError(
            "GCS_BUCKET_NAME is not configured. Set GCS_BUCKET_NAME in your environment."
        )
    if not is_google_vision_configured():
        raise OCRConfigurationError(
            "GOOGLE_APPLICATION_CREDENTIALS must point to a valid GCP credentials file "
            "to use Google Cloud Storage."
        )

    from google.cloud import storage

    storage_client = storage.Client()
    bucket = storage_client.bucket(bucket_name)
    blob = bucket.blob(destination_blob_name)
    blob.upload_from_filename(str(source_path))
