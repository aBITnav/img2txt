# Code on Paper (`img2txt`)

**Write code on paper. Snap a photo. Turn it into real, runnable code.**

Millions of students learning computer science around the world do not have regular access to a personal laptop or desktop computer — yet they have notebooks, pens, and curiosity. **Code on Paper** bridges that gap by turning photos of handwritten code into clean, editable digital text using handwriting-aware Vision OCR, so students and classrooms can capture, inspect, and execute handwritten programs with minimal hardware.

---

## Architecture Overview

```mermaid
flowchart LR
    A["Handwritten Code<br/>(Notebook Photo)"] --> B["Upload Surface<br/>Web UI (/), JSON API (/api/ocr/),<br/>Legacy GCS Sync (/start/), or CLI (vision)"]
    B --> C["Input Validation<br/>Size, Extension, MIME &<br/>Pillow Image Verification"]
    C --> D{"OCR Backend Router<br/>(OCR_BACKEND=auto)"}
    D -->|"GOOGLE_APPLICATION_CREDENTIALS set"| E["Google Cloud Vision API v3<br/>(en-t-i0-handwrit)"]
    D -->|"Fallback / Offline Mode"| F["Local Tesseract OCR<br/>(pytesseract + tesseract-ocr)"]
    E --> G["Digitized Code Output<br/>(Web UI, JSON, File, or GCS)"]
    F --> G
```

### Key Components

| Path | Role |
| --- | --- |
| `img2txt/ocr.py` | Image validation (`validate_image_bytes`), Google Cloud Vision v3 handwriting OCR, local Tesseract OCR fallback, and optional GCS blob helpers. |
| `img2txt/views.py` | Django web UI (`/`), JSON upload API (`/api/ocr/`), legacy cloud-storage sync route (`/start/`), and health check (`/health/`). |
| `img2txt/settings.py` | Environment-driven Django 5 configuration (zero hardcoded secrets or `DEBUG = True`). |
| `img2txt/templates/img2txt/index.html` | Lightweight web interface for uploading handwritten code photos and copying digitized output. |
| `vision` | Standalone CLI wrapper around `img2txt.ocr` for local files or optional GCS buckets. |
| `img2txt/tests.py` | Automated unit tests covering image validation, backend fallback logic, and HTTP views. |

---

## Endpoints

| Route | Method | Description |
| --- | --- | --- |
| `/` | `GET`, `POST` | Interactive **Code on Paper** upload UI with backend status badges. |
| `/api/ocr/` | `POST` | Multipart form upload (`image` field) returning JSON `{ text, backend, format, blocks }`. |
| `/start/` | `GET`, `POST` | `POST`: accepts an uploaded `image` file; `GET`: runs optional GCS download -> OCR -> upload pipeline when `GCS_BUCKET_NAME` is configured. |
| `/health/` | `GET` | Service and OCR backend readiness check. |

---

## Quick Start (Local Development)

### Prerequisites
- Python **3.10+** (Python **3.12** recommended for Django 5.1+)
- Either:
  - A **Google Cloud Vision** service account key JSON file (for best handwritten code accuracy), **or**
  - Local **Tesseract OCR** (`brew install tesseract` on macOS, `sudo apt install tesseract-ocr` on Debian/Ubuntu) for offline OCR.

### 1. Create a virtual environment and install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 2. Configure environment variables

Copy the example environment file and populate your values:

```bash
cp .env.example .env
```

Generate a fresh Django secret key:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Set `DJANGO_SECRET_KEY` (and optionally `GOOGLE_APPLICATION_CREDENTIALS`) in `.env`. Never commit `.env` or any GCP key file to git.

### 3. Run the Django server

```bash
python manage.py check
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/) in your browser, or test via `curl`:

```bash
curl -X POST http://127.0.0.1:8000/api/ocr/ \
  -F "image=@a.jpg"
```

### 4. CLI Usage

You can also transcribe handwritten images directly from the terminal:

```bash
python vision a.jpg
python vision a.jpg --output digitized.txt --backend auto
```

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | dev-only insecure fallback | Django cryptographic signing key (**required in production**). |
| `DJANGO_DEBUG` | `false` | Enables Django debug mode (`true`/`false`). Always `false` in production. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated list of allowed hostnames. |
| `OCR_BACKEND` | `auto` | OCR engine selection: `auto`, `google_vision`, or `tesseract`. |
| `GOOGLE_APPLICATION_CREDENTIALS` | *(unset)* | Absolute path to a GCP service account JSON key kept outside the repository. |
| `GCS_BUCKET_NAME` | *(unset)* | Optional Google Cloud Storage bucket used by `GET /start/` and `vision --gcs-bucket`. |
| `GCS_SOURCE_BLOB` | `images/a.jpg` | Source blob path inside `GCS_BUCKET_NAME`. |
| `GCS_OUTPUT_BLOB` | `text.txt` | Output text blob path inside `GCS_BUCKET_NAME`. |
| `MAX_UPLOAD_SIZE_MB` | `10` | Maximum permitted image upload size in megabytes. |

---

## Docker

The included `Dockerfile` bundles `tesseract-ocr` so it works out of the box even without GCP credentials, and seamlessly upgrades to Google Cloud Vision when you mount your service account JSON at runtime.

### Build the image

```bash
docker build -t code-on-paper .
```

### Run (offline local Tesseract OCR)

```bash
docker run --rm -p 8000:8000 \
  -e DJANGO_SECRET_KEY="replace-with-a-strong-random-key" \
  -e DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1" \
  code-on-paper
```

### Run with Google Cloud Vision API

```bash
docker run --rm -p 8000:8000 \
  -e DJANGO_SECRET_KEY="replace-with-a-strong-random-key" \
  -e DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1" \
  -e GOOGLE_APPLICATION_CREDENTIALS="/run/secrets/gcp-key.json" \
  -v /absolute/path/to/your-gcp-key.json:/run/secrets/gcp-key.json:ro \
  code-on-paper
```

---

## Running Tests

```bash
python manage.py check
python manage.py test --verbosity=2
```

---

## Security Advisory (Action Required for Repository Owner)

> **Important:** An earlier commit in this repository included a Google Cloud service account key file (`key.json`) for project **`scic-8bdc2`** (key ID prefix **`0ba1934f4d4c...`**, service account `hack-335@scic-8bdc2.iam.gserviceaccount.com`). Although `key.json` has been removed from the working tree and added to `.gitignore`, its historical contents remain reachable in older git commits.
>
> **Recommended remediation steps:**
> 1. **Revoke/delete** key `0ba1934f4d4c...` immediately in Google Cloud Console (**IAM & Admin -> Service Accounts -> `hack-335@scic-8bdc2.iam.gserviceaccount.com` -> Keys**) or via CLI:
>    ```bash
>    gcloud iam service-accounts keys delete 0ba1934f4d4c1ff326de20bfa630332d29bdadde \
>      --iam-account=hack-335@scic-8bdc2.iam.gserviceaccount.com \
>      --project=scic-8bdc2
>    ```
> 2. **Purge `key.json` from git history** (if desired) using [`git-filter-repo`](https://github.com/newren/git-filter-repo) or BFG Repo-Cleaner, then force-push the cleaned history and rotate any other credentials associated with `scic-8bdc2`.
> 3. Going forward, supply credentials strictly via the `GOOGLE_APPLICATION_CREDENTIALS` environment variable or workload identity federation.

---

## License

This project is licensed under the [MIT License](LICENSE).
