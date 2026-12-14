"""HTTP views for Code on Paper (img2txt)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from img2txt.ocr import (
    ImageValidationError,
    OCRConfigurationError,
    OCRProcessingError,
    download_blob,
    extract_text_from_bytes,
    extract_text_from_file,
    get_backend_status,
    upload_blob,
)


def _run_gcs_pipeline() -> dict:
    """Download an image from configured GCS bucket, run OCR, and upload text."""
    bucket_name = getattr(settings, "GCS_BUCKET_NAME", "")
    source_blob = getattr(settings, "GCS_SOURCE_BLOB", "images/a.jpg")
    output_blob = getattr(settings, "GCS_OUTPUT_BLOB", "text.txt")

    if not bucket_name:
        raise OCRConfigurationError(
            "GCS pipeline is not configured. Set GCS_BUCKET_NAME and "
            "GOOGLE_APPLICATION_CREDENTIALS, or POST an image file directly to /api/ocr/."
        )

    with tempfile.TemporaryDirectory(prefix="img2txt_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        image_name = Path(source_blob).name or "input.jpg"
        local_image = tmp_path / image_name
        local_text = tmp_path / "output.txt"

        download_blob(bucket_name, source_blob, local_image)
        result = extract_text_from_file(
            local_image,
            max_size_bytes=getattr(settings, "MAX_UPLOAD_SIZE_BYTES", 10 * 1024 * 1024),
        )
        local_text.write_text(result.text, encoding="utf-8")
        upload_blob(bucket_name, local_text, output_blob)

    return {
        "text": result.text,
        "backend": result.backend,
        "format": result.image_format,
        "source_blob": source_blob,
        "output_blob": output_blob,
        "blocks": result.blocks,
    }


def _extract_from_uploaded_file(uploaded_file) -> dict:
    """Validate and transcribe a Django UploadedFile."""
    max_bytes = getattr(settings, "MAX_UPLOAD_SIZE_BYTES", 10 * 1024 * 1024)
    if uploaded_file.size is not None and uploaded_file.size > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise ImageValidationError(
            f"Image exceeds the maximum allowed size of {max_mb:.1f} MB."
        )

    image_bytes = uploaded_file.read()
    result = extract_text_from_bytes(
        image_bytes,
        filename=uploaded_file.name,
        content_type=getattr(uploaded_file, "content_type", None),
        max_size_bytes=max_bytes,
    )
    return {
        "text": result.text,
        "backend": result.backend,
        "format": result.image_format,
        "blocks": result.blocks,
    }


@require_http_methods(["GET", "POST"])
def index(request: HttpRequest) -> HttpResponse:
    """Render the Code on Paper upload UI and handle form submissions."""
    context = {
        "backend_status": get_backend_status(),
        "max_upload_mb": getattr(settings, "MAX_UPLOAD_SIZE_MB", 10),
        "extracted_text": None,
        "used_backend": None,
        "error_message": None,
    }

    if request.method == "POST":
        uploaded = request.FILES.get("image")
        if uploaded is None:
            context["error_message"] = "Please select an image file to upload."
            return render(request, "img2txt/index.html", context, status=400)

        try:
            payload = _extract_from_uploaded_file(uploaded)
        except ImageValidationError as exc:
            context["error_message"] = str(exc)
            return render(request, "img2txt/index.html", context, status=400)
        except OCRConfigurationError as exc:
            context["error_message"] = str(exc)
            return render(request, "img2txt/index.html", context, status=503)
        except OCRProcessingError as exc:
            context["error_message"] = str(exc)
            return render(request, "img2txt/index.html", context, status=502)

        context["extracted_text"] = payload["text"]
        context["used_backend"] = payload["backend"]

    return render(request, "img2txt/index.html", context)


@csrf_exempt
@require_http_methods(["POST"])
def ocr_api(request: HttpRequest) -> JsonResponse:
    """JSON OCR endpoint: POST multipart/form-data with an `image` file."""
    uploaded = request.FILES.get("image")
    if uploaded is None:
        return JsonResponse(
            {"error": "Missing required 'image' file in multipart form data."},
            status=400,
        )

    try:
        payload = _extract_from_uploaded_file(uploaded)
    except ImageValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except OCRConfigurationError as exc:
        return JsonResponse(
            {"error": str(exc), "ocr_backends": get_backend_status()},
            status=503,
        )
    except OCRProcessingError as exc:
        return JsonResponse({"error": str(exc)}, status=502)

    return JsonResponse(payload, status=200)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def home(request: HttpRequest) -> JsonResponse:
    """Legacy `/start/` route supporting direct image upload (POST) or GCS sync (GET)."""
    if request.method == "POST":
        return ocr_api(request)

    try:
        payload = _run_gcs_pipeline()
    except ImageValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except OCRConfigurationError as exc:
        return JsonResponse(
            {"error": str(exc), "ocr_backends": get_backend_status()},
            status=503,
        )
    except OCRProcessingError as exc:
        return JsonResponse({"error": str(exc)}, status=502)

    return JsonResponse(payload, status=200)


@require_GET
def health(request: HttpRequest) -> JsonResponse:
    """Health check endpoint reporting service status and available OCR backends."""
    return JsonResponse(
        {
            "status": "ok",
            "service": "code-on-paper",
            "ocr_backends": get_backend_status(),
        },
        status=200,
    )
