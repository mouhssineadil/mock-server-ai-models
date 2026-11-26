# Mock Provider API Server

High-performance mock server simulating Lingopal and Camb.AI APIs for testing Azure Durable Functions.

## Features

- **Full API Simulation**: Complete implementation of Lingopal and Camb.AI endpoints
- **API Key Authentication**: Per-user, per-provider keys with each provider's own rejection contract
- **Async Operations**: Built with FastAPI and async/await for maximum performance
- **Azure Blob Integration**: Handles file storage with Azure Blob Storage
- **Job Processing Simulation**: Realistic job lifecycle with status transitions
- **Configurable Processing Times**: Customize processing duration per job type
- **Docker Support**: Ready for containerized deployment

## Supported APIs

### Lingopal API
- **Dubbing**: Upload → Create Job → Poll Status → Download Result
- **Transcription**: Upload → Create Job → Poll Status → Download Result
- **Translation**: Upload → Create Job → Poll Status → Download Result

### Camb.AI API
- **Dubbing**: Create Job → Poll Status → Get Result
- **Translation**: Create Job → Poll Status → Get Transcript
- **Transcription**: Create Job → Poll Status → Get Result

## Project Structure

```
.
├── src/                     # Application source (import root)
│   ├── main.py             # FastAPI app with all endpoints
│   ├── auth.py             # API key provisioning + per-provider enforcement
│   ├── config.py           # Pydantic settings
│   └── storage/            # Blob storage package
│       ├── blob_utils.py       # High-level copy/upload + dynamic SAS
│       ├── blob_async.py       # Async Azure server-side copy/transfer
│       └── credentials_reader.py  # Resolves credentials from asset URL
├── data/                    # Static data / credentials
│   ├── credentials.json    # Storage credentials (Azure SAS / AWS / GCP)
│   ├── api_keys.json       # Provisioned users + keys (created at runtime, gitignored)
│   ├── lingopal_OpenApi.json
│   └── cambai.txt
├── build/                   # Container build files
│   ├── Dockerfile
│   ├── docker-compose.yml
│   └── docker-compose.dev.yml
├── scripts/                 # Helper scripts (start.sh, test_*.sh)
├── tests/                   # Test suite
├── logging.yaml             # Logging configuration
├── requirements.txt
├── pyproject.toml
├── .dockerignore            # Excludes .venv/logs/.env from the build context
└── Makefile
```

## Quick Start

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure Environment
```bash
cp .env.example .env
# Edit .env with your Azure Blob Storage settings
```

### 3. Run Server

The application code lives under `src/`, so the import root is added via
`--app-dir src` (or `PYTHONPATH=src`).

```bash
# Using the startup script (handles venv + deps, runs from project root)
chmod +x scripts/start.sh
./scripts/start.sh

# Or directly with uvicorn
uvicorn main:app --app-dir src --reload --host 0.0.0.0 --port 8000 --log-config logging.yaml
```

### 4. Test the Server
```bash
# In-process suite, no server needed
make test          # or: uv run pytest

# Live integration scripts (starts a server, then runs them)
make test-live     # or, against a server already on :8000: uv run pytest -m live
```

## Authentication

Provider endpoints require an API key, exactly as the real providers do. Keys are
issued **per user and per provider**: one call provisions a user and mints a
Lingopal key and a Camb.AI key. A key is only valid for the provider that issued
it, so a Camb.AI key on `/v1/*` is rejected.

### Get a key

```bash
curl -X POST http://localhost:8000/auth/users \
  -H 'Content-Type: application/json' \
  -d '{"name": "adil"}'
```

```json
{
  "user_id": "usr_a1b2c3d4",
  "name": "adil",
  "created_at": "2026-09-22T10:00:00Z",
  "keys": {
    "lingopal": "lp_kQ8vN2x...",
    "cambai": "cb_7mZrT4y..."
  }
}
```

Keys are stored in `data/api_keys.json` and survive a restart. On first startup
with an empty store the server provisions a `default` user and logs both of its
keys, so it is usable immediately.

### Use a key

```bash
curl http://localhost:8000/v1/videos/ -H "X-API-Key: lp_kQ8vN2x..."
curl http://localhost:8000/apis/dub/task_123 -H "x-api-key: cb_7mZrT4y..."
```

Swagger UI at `/docs` has an **Authorize** button that sends the header for you.

### Key management

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/auth/users` | Provision a user, mint one key per provider (`409` if the name is taken) |
| `GET` | `/auth/users` | List every user with its keys |
| `GET` | `/auth/users/{user_id}` | Retrieve one user's keys |
| `DELETE` | `/auth/users/{user_id}` | Revoke a user and both of its keys |

### What is enforced

Enforced: `/v1/*` and `/apis/*`, except the presigned-upload endpoints
(`PUT`/`HEAD /v1/uploads/{upload_id}` and `GET /v1/uploads/{upload_id}/source`),
where the unguessable upload id in the returned URL is itself the credential.

Open: `/auth/*`, `/health`, `/admin/*`, `/docs`, `/openapi.json`.

Rejections follow each provider's own contract:

| Case | Lingopal `/v1/*` | Camb.AI `/apis/*` |
|---|---|---|
| No `X-API-Key` header | `403 {"detail": "Not authenticated"}` | `422` with a `detail` list |
| Unknown, revoked, or wrong-provider key | `401 {"detail": "Invalid API key"}` | `422` with a `detail` list |

Camb.AI returns `422` for everything (`data/cambai.txt`: *"For all requests error
is just 422"*):

```json
{"detail": [{"loc": ["header", "x-api-key"], "msg": "invalid api key", "type": "value_error.invalid"}]}
```

Set `AUTH_ENABLED=false` to accept unauthenticated requests (testing only).

## Docker Deployment

The Dockerfile and compose files live under `build/`. The build context is the
**project root** (so `src/`, `data/`, `requirements.txt`, and `logging.yaml`
are all available). A `.dockerignore` at the project root keeps local artifacts
(`.venv/`, `logs/`, `.env`, `__pycache__/`, `.git/`) out of the image — `.env.example`
is intentionally kept.

### Build and Run with Docker
```bash
# Run from the project root
docker build -f build/Dockerfile -t mock-provider-server .
docker run -p 8000:8000 mock-provider-server
```

### Using Docker Compose
```bash
docker compose -f build/docker-compose.yml up -d

# Development (hot reload)
docker compose -f build/docker-compose.yml -f build/docker-compose.dev.yml up
```

## Deploy to Azure Container Registry (ACR)

The container listens on port `8000` (see `build/Dockerfile`). All commands below
are run from the **project root** (the Docker build context).

> **Note on credentials:** `data/credentials.json` is copied into the image by
> `COPY . .`. It contains storage secrets, so treat the image as sensitive (use
> a private ACR). For production, prefer mounting the file at runtime or
> injecting it from a secret store rather than baking it in.

### 1. Prerequisites
```bash
# Log in to Azure and select the subscription
az login
az account set --subscription "<SUBSCRIPTION_ID>"

# Set variables (adjust to your environment)
ACR_NAME=myregistry            # without .azurecr.io
RESOURCE_GROUP=my-rg
IMAGE=mock-provider-server
TAG=latest
```

### 2. Create the registry (skip if it already exists)
```bash
az acr create \
  --resource-group "$RESOURCE_GROUP" \
  --name "$ACR_NAME" \
  --sku Basic
```

### 3. Build and push the image

**Option A — build in the cloud with ACR Tasks (no local Docker needed):**
```bash
az acr build \
  --registry "$ACR_NAME" \
  --image "$IMAGE:$TAG" \
  --file build/Dockerfile \
  .
```

**Option B — build locally, then push:**
```bash
az acr login --name "$ACR_NAME"

docker build -f build/Dockerfile -t "$ACR_NAME.azurecr.io/$IMAGE:$TAG" .
docker push "$ACR_NAME.azurecr.io/$IMAGE:$TAG"
```

Verify the pushed image:
```bash
az acr repository show-tags --name "$ACR_NAME" --repository "$IMAGE" --output table
```

### 4. Run the image from ACR

**Azure Container Instances (quickest):**
```bash
# Allow ACI to pull from ACR (enables the admin user for simplicity)
az acr update --name "$ACR_NAME" --admin-enabled true
ACR_PASSWORD=$(az acr credential show --name "$ACR_NAME" --query "passwords[0].value" -o tsv)

az container create \
  --resource-group "$RESOURCE_GROUP" \
  --name "$IMAGE" \
  --image "$ACR_NAME.azurecr.io/$IMAGE:$TAG" \
  --registry-login-server "$ACR_NAME.azurecr.io" \
  --registry-username "$ACR_NAME" \
  --registry-password "$ACR_PASSWORD" \
  --ports 8000 \
  --dns-name-label "$IMAGE-demo" \
  --environment-variables BLOB_ACCOUNT_NAME=stmkiouk BLOB_CONTAINER=mkbrain-upload-folder

# Resulting URL: http://<dns-name-label>.<region>.azurecontainer.io:8000/docs
```

**Azure App Service (Web App for Containers):**
```bash
az webapp create \
  --resource-group "$RESOURCE_GROUP" \
  --plan <APP_SERVICE_PLAN> \
  --name "$IMAGE" \
  --deployment-container-image-name "$ACR_NAME.azurecr.io/$IMAGE:$TAG"

# Point App Service at port 8000
az webapp config appsettings set \
  --resource-group "$RESOURCE_GROUP" \
  --name "$IMAGE" \
  --settings WEBSITES_PORT=8000
```

## API Documentation

Once running, access interactive API documentation at:
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## Endpoints

### Health Check
```bash
GET /health
```

### Lingopal Endpoints

Lingopal uses a two-step upload process:

```bash
# Step 1: Create upload URL
POST /v1/uploads/                              # Returns upload_url and source_url

# Step 2: Upload file
PUT  /v1/uploads/{upload_id}                  # Upload file using upload_url from step 1

# Step 3: Create job with source_url
POST /v1/videos/                               # Create dubbing job (uses source_url)
POST /v1/subtitles/                           # Create subtitle job (uses source_url)

# Step 4: Monitor and download
GET  /v1/videos/{video_id}/                   # Get job status
GET  /v1/videos/{video_id}/download/{format}  # Download result
GET  /v1/subtitles/{id}/                      # Get job status
GET  /v1/subtitles/{id}/download/{format}     # Download result
GET  /v1/uploads/{upload_id}/source           # Get source file details
```

Example upload workflows:

**Option 1: Direct upload (files < 1GB)**
```bash
curl -X POST http://localhost:8000/v1/videos/ \
  -F "name=my_video" \
  -F "languages=es-US,fr-FR,de-DE" \
  -F "file=@/path/to/video.mp4" \
  -F "burn_subtitles=false" \
  -F "enhance=true"
```

**Option 2: Large files (> 1GB) using upload API**
```bash
# 1. Get upload URLs
RESPONSE=$(curl -X POST http://localhost:8000/v1/uploads/)
UPLOAD_URL=$(echo $RESPONSE | jq -r '.upload_url')
SOURCE_URL=$(echo $RESPONSE | jq -r '.source_url')

# 2. Upload file
curl -X PUT "$UPLOAD_URL" \
  --header "Content-Type: video/mp4" \
  --data-binary "@/path/to/video.mp4"

# 3. Create job with source_url
curl -X POST http://localhost:8000/v1/videos/ \
  -F "name=my_video" \
  -F "languages=es-US,fr-FR,de-DE" \
  -F "source_url=$SOURCE_URL" \
  -F "burn_subtitles=false" \
  -F "enhance=true"
```

### Camb.AI Endpoints
```bash
POST /apis/dub                                # Create dubbing job
GET  /apis/dub/{task_id}                     # Get job status
GET  /apis/dub-result/{run_id}               # Get dubbing result
GET  /apis/transcript/{run_id}/{language}     # Get transcript

POST /apis/transcribe                         # Create transcription job
GET  /apis/transcribe/{task_id}              # Get job status
GET  /apis/transcription-result/{run_id}      # Get transcription result
```

### Admin Endpoints (Testing)
```bash
GET    /admin/jobs              # List all jobs
DELETE /admin/jobs/{job_id}     # Delete specific job
DELETE /admin/jobs               # Clear all jobs
PUT    /admin/scenarios/{id}/files/{kind}/{lang}  # Upload an expected result file
GET    /admin/scenarios/{id}    # List a scenario's files
DELETE /admin/scenarios/{id}    # Delete a scenario and its files
```

## Expected results per test (scenarios)

Upload the files a test expects, then pass the id as the pipeline extra
`mock_scenario_id`. The Azure Function forwards it as the `X-Mock-Scenario`
header when it creates the provider job; downloads for that job return your
files instead of the default samples.

```bash
# 1. Upload expected files (kind: vtt|mp4|mp3|wav, lang: provider code or "source")
curl -X PUT --data-binary @expected_fr.vtt \
  https://<mock>/admin/scenarios/roi-smoke/files/vtt/fr-FR
curl -X PUT --data-binary @expected.vtt \
  https://<mock>/admin/scenarios/roi-smoke/files/vtt/source

# 2. Run the pipeline with the extra argument:  mock_scenario_id = roi-smoke

# 3. Inspect / clean up
curl https://<mock>/admin/scenarios/roi-smoke
curl -X DELETE https://<mock>/admin/scenarios/roi-smoke
```

- Lookup order: exact language → `source` → default sample (a warning is logged
  when a scenario file is missing).
- Lingopal languages are locales (`fr-FR`); Camb.AI languages are numeric ids (`76`).
- Camb.AI JSON transcripts are built from the scenario VTT, so compare cues
  (timings + text), not raw bytes.
- Files are stored in blob storage under `mock-scenarios/{id}/...` and are not
  expired automatically. Max upload size: `SCENARIO_MAX_BYTES` (default 200 MB).

## Configuration

Edit `.env` file to customize:

```env
# Server Settings
HOST=0.0.0.0
PORT=8000
LOG_LEVEL=info

# Azure Blob Storage
# SAS tokens are resolved dynamically from the asset URL (see Credentials
# below), not from a static token here.
BLOB_ACCOUNT_NAME=stmkiouk
BLOB_CONTAINER=mkbrain-upload-folder
# Optional: override the path to the credentials file (default: data/credentials.json)
# CREDENTIALS_FILE=data/credentials.json

# Sample Files
SAMPLE_VIDEO_FILENAME=pesi_duration_1_minute.mp4
SAMPLE_VTT_FILENAME=Portal-2025-06-23-Sport-DarioAcc_320x180_400k.vtt

# Processing Times (seconds)
DUBBING_PROCESSING_TIME=10
TRANSCRIPTION_PROCESSING_TIME=5
TRANSLATION_PROCESSING_TIME=7
```

### Credentials (dynamic SAS resolution)

The server does **not** read a single static SAS token from the environment.
Instead, storage credentials are stored in `data/credentials.json` (path
configurable via `CREDENTIALS_FILE`) and resolved per-request from the **asset URL**.

`data/credentials.json` is a JSON array; each entry maps a base URL to a credential.
The reader (`src/storage/credentials_reader.py`) picks the credential whose URL is
the **longest matching path prefix** of the requested asset URL:

```json
[
  {
    "type": "azureSasToken",
    "url": "https://stmkiouk.blob.core.windows.net/",
    "sasToken": "?sv=2022-11-02&ss=bfqt&..."
  },
  {
    "type": "s3",
    "url": "https://my-bucket.s3.eu-west-3.amazonaws.com",
    "accessKeyId": "AKIA...",
    "secretAccessKey": "..."
  }
]
```

Supported credential types: `azureSasToken`, `s3` (AWS), `gcpServiceAccount` (GCP).
Blob transfers use a server-side copy (`blob_async.AzureBlobStorageManager`) — the
file bytes never transit the mock server.

### File Naming Convention

When files are copied to blob storage, they automatically get renamed with prefixes:

```
{prefix}_{language}_{timestamp}_{hash}.{extension}
```

Examples:
- `dubbed_es_20250306_141523_a3f2c891.mp4` - Dubbed video in Spanish
- `transcript_en_20250306_141523_b7d4e2f3.vtt` - English transcript
- `translation_fr_20250306_141523_c9e5f1a2.srt` - French translation

## Architecture

```
┌─────────────────────────────────────────────────┐
│                   FastAPI App                    │
├─────────────────────────────────────────────────┤
│                                                   │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────┐│
│  │  Lingopal   │  │   Camb.AI   │  │  Admin   ││
│  │  Endpoints  │  │  Endpoints  │  │Endpoints ││
│  └─────────────┘  └─────────────┘  └──────────┘│
│                                                   │
│  ┌───────────────────────────────────────────┐  │
│  │          Job Processing Engine             │  │
│  │   - State Management                       │  │
│  │   - Background Tasks                       │  │
│  │   - Progress Tracking                      │  │
│  └───────────────────────────────────────────┘  │
│                                                   │
│  ┌───────────────────────────────────────────┐  │
│  │         Azure Blob Integration             │  │
│  │   - Dynamic SAS resolution (per URL)       │  │
│  │   - Server-side copy (no byte transit)     │  │
│  │   - Renamed result blobs                   │  │
│  └───────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

## Testing

Start the server, then run a test from the `tests/` directory:
```bash
python tests/test_mock_server.py
```

This tests:
- All Lingopal endpoints (dubbing, transcription, translation)
- All Camb.AI endpoints (dubbing, transcription, translation)
- Job lifecycle (create → process → complete)
- File operations
- Admin functions

## Performance

- **Async I/O**: All network operations are async
- **Connection Pooling**: Reuses HTTP connections
- **Streaming**: Large file handling with streaming
- **Background Tasks**: Non-blocking job processing
- **Configurable Concurrency**: Adjust worker processes

## Logging

Logs are written to:
- Console: INFO level and above
- `logs/app.log`: DEBUG level with rotation
- `logs/error.log`: ERROR level only

Configure in `logging.yaml`

## Development

### Adding New Endpoints
1. Define models in `src/main.py`
2. Create endpoint function with @app decorator
3. Update job processing if needed
4. Add tests under `tests/`

### Modifying Job Processing
Edit `simulate_job_processing()` function to change:
- Status transitions
- Processing duration
- Progress updates

## Troubleshooting

### Port Already in Use
```bash
# Find process using port 8000
lsof -i :8000
# Kill process
kill -9 <PID>
```

### Azure Blob Connection Issues
- Verify the matching SAS token in `credentials.json` is not expired
- Confirm a `credentials.json` entry covers the asset hostname/path prefix
- Check container name is correct
- Ensure network access to Azure

### Job Not Completing
- Check processing time settings in .env
- Verify background tasks are running
- Check logs for errors

## License

Internal use only