"""Unit tests for Code on Paper (img2txt)."""

from __future__ import annotations

import base64
import json
import os
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from img2txt.ocr import (
    ImageValidationError,
    OCRConfigurationError,
    OCRResult,
    extract_text_from_bytes,
    validate_image_bytes,
)

# Minimal valid 1x1 PNG image (67 bytes)
VALID_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class ImageValidationTests(SimpleTestCase):
    def test_valid_png_passes(self):
        fmt = validate_image_bytes(
            VALID_PNG_BYTES, filename="code.png", content_type="image/png"
        )
        self.assertEqual(fmt, "PNG")

    def test_empty_file_rejected(self):
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(b"", filename="empty.png", content_type="image/png")

    def test_oversized_file_rejected(self):
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(
                VALID_PNG_BYTES,
                filename="code.png",
                content_type="image/png",
                max_size_bytes=10,
            )

    def test_disallowed_extension_rejected(self):
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(
                VALID_PNG_BYTES, filename="script.exe", content_type="image/png"
            )

    def test_disallowed_content_type_rejected(self):
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(
                VALID_PNG_BYTES, filename="code.png", content_type="text/plain"
            )

    def test_corrupt_image_bytes_rejected(self):
        with self.assertRaises(ImageValidationError):
            validate_image_bytes(
                b"not actually a png", filename="fake.png", content_type="image/png"
            )


class OCRDispatchTests(SimpleTestCase):
    def test_graceful_error_when_no_backend_available(self):
        with mock.patch("img2txt.ocr.is_google_vision_configured", return_value=False), \
             mock.patch("img2txt.ocr.is_tesseract_available", return_value=False):
            with self.assertRaises(OCRConfigurationError) as ctx:
                extract_text_from_bytes(
                    VALID_PNG_BYTES, filename="code.png", content_type="image/png"
                )
            self.assertIn("GOOGLE_APPLICATION_CREDENTIALS", str(ctx.exception))

    def test_falls_back_to_tesseract_when_gcp_unconfigured(self):
        fake_result = OCRResult(
            text="print('hello world')",
            backend="tesseract",
            language_hints=["en-t-i0-handwrit"],
            image_format="PNG",
        )
        with mock.patch("img2txt.ocr.is_google_vision_configured", return_value=False), \
             mock.patch("img2txt.ocr.is_tesseract_available", return_value=True), \
             mock.patch("img2txt.ocr._ocr_with_tesseract", return_value=fake_result) as mocked:
            result = extract_text_from_bytes(
                VALID_PNG_BYTES, filename="code.png", content_type="image/png"
            )
            mocked.assert_called_once()
            self.assertEqual(result.backend, "tesseract")
            self.assertEqual(result.text, "print('hello world')")

    def test_prefers_google_vision_when_configured(self):
        fake_result = OCRResult(
            text="def add(a, b):\n    return a + b",
            backend="google_cloud_vision",
            language_hints=["en-t-i0-handwrit"],
            image_format="PNG",
        )
        with mock.patch("img2txt.ocr.is_google_vision_configured", return_value=True), \
             mock.patch("img2txt.ocr._ocr_with_google_vision", return_value=fake_result) as mocked:
            result = extract_text_from_bytes(
                VALID_PNG_BYTES, filename="code.png", content_type="image/png"
            )
            mocked.assert_called_once()
            self.assertEqual(result.backend, "google_cloud_vision")
            self.assertIn("def add", result.text)


class ViewTests(SimpleTestCase):
    def test_health_endpoint(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("ocr_backends", data)

    def test_index_renders(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Code on Paper")

    def test_api_ocr_missing_file_returns_400(self):
        response = self.client.post("/api/ocr/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_api_ocr_invalid_file_returns_400(self):
        bad_file = SimpleUploadedFile(
            "notes.txt", b"hello", content_type="text/plain"
        )
        response = self.client.post("/api/ocr/", {"image": bad_file})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_api_ocr_unconfigured_returns_503(self):
        good_file = SimpleUploadedFile(
            "handwritten.png", VALID_PNG_BYTES, content_type="image/png"
        )
        with mock.patch("img2txt.ocr.is_google_vision_configured", return_value=False), \
             mock.patch("img2txt.ocr.is_tesseract_available", return_value=False):
            response = self.client.post("/api/ocr/", {"image": good_file})
        self.assertEqual(response.status_code, 503)
        self.assertIn("error", response.json())

    def test_api_ocr_success(self):
        good_file = SimpleUploadedFile(
            "handwritten.png", VALID_PNG_BYTES, content_type="image/png"
        )
        fake_result = OCRResult(
            text="for i in range(5):\n    print(i)",
            backend="google_cloud_vision",
            language_hints=["en-t-i0-handwrit"],
            blocks=[],
            image_format="PNG",
        )
        with mock.patch("img2txt.views.extract_text_from_bytes", return_value=fake_result):
            response = self.client.post("/api/ocr/", {"image": good_file})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["backend"], "google_cloud_vision")
        self.assertEqual(data["text"], "for i in range(5):\n    print(i)")

    @override_settings(GCS_BUCKET_NAME="")
    def test_start_get_without_gcs_returns_503_json_instead_of_none(self):
        response = self.client.get("/start/")
        self.assertEqual(response.status_code, 503)
        payload = json.loads(response.content.decode("utf-8"))
        self.assertIn("error", payload)

    def test_settings_do_not_default_debug_true(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            from img2txt.settings import _env_bool

            self.assertFalse(_env_bool("DJANGO_DEBUG_UNSET_TEST_VAR", default=False))
            self.assertTrue(_env_bool("DJANGO_DEBUG_UNSET_TEST_VAR", default=True))
