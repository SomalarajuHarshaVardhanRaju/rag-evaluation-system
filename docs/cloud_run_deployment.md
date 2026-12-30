# Google Cloud Run Free-Tier Deployment Guide (`rag-api`)

Deploy the FastAPI backend using `Dockerfile.cloudrun` with scale-to-zero (`min-instances=0`), preloaded demo ChromaDB index (~1.8 MB), ephemeral `/tmp` SQLite telemetry, and GCP Secret Manager.

## Prerequisites & Local CLI Install
- Google Cloud account with billing enabled (required even for Always Free tier; set a `$1` budget alert immediately).
- Install `gcloud` CLI: `winget install -e --id Google.CloudSDK`

## Architecture & Persistence Strategy
- **Startup:** `exec uvicorn src.api:app --host 0.0.0.0 --port ${PORT:-8080}` (honors Cloud Run's dynamic `PORT`).
- **ChromaDB (ephemeral disk caveat):** `Dockerfile.cloudrun` bundles the deduplicated ~1.8 MB `data/chroma_db/` index (`employee_handbook`, 10 unique chunks) so `/ready` succeeds immediately with zero re-embedding cost on cold starts. Runtime document uploads work inside the active container instance but **reset on scale-to-zero or redeploy**. For persistent multi-instance uploads later, consider a free-tier managed vector DB (e.g., Qdrant Cloud Free Tier 1 GB) or Cloud SQL/GCS-backed ingestion.
- **SQLite Telemetry:** Writes to `/tmp/observability.db` (writable ephemeral storage per instance).
- **Zero paid add-ons by default:** `AZURE_MONITOR_ENABLED=false`, `OTEL_ENABLED=false`, no Redis, no Cloud SQL, no GPU.

## One-Time Setup & Deploy Commands (Manual)

```powershell
# 1. Authenticate & create project (replace placeholder ID)
gcloud auth login
$PROJECT_ID = "<your-gcp-project-id>"
$REGION = "us-central1"  # Always Free tier eligible region
gcloud config set project $PROJECT_ID

# 2. Enable required APIs
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com

# 3. Create Artifact Registry Docker repository
gcloud artifacts repositories create rag-intelligence --repository-format=docker --location=$REGION

# 4. Store secrets in Secret Manager (NEVER pass raw keys on command history if avoidable)
# Generate RAG_API_KEY: .\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
"YOUR_GEMINI_KEY" | gcloud secrets create google-api-key --data-file=-
"YOUR_RAG_KEY"    | gcloud secrets create rag-api-key    --data-file=-

# 5. Build, push & deploy (conservative free-tier settings)
$IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/rag-intelligence/rag-api:v1"
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
docker build -f Dockerfile.cloudrun -t $IMAGE .
docker push $IMAGE

gcloud run deploy rag-api `
  --image $IMAGE `
  --region $REGION `
  --platform managed `
  --allow-unauthenticated `
  --min-instances 0 `
  --max-instances 1 `
  --cpu 1 `
  --memory 1Gi `
  --timeout 60 `
  --concurrency 20 `
  --set-env-vars "GEMINI_MODEL=gemini-3.5-flash-lite,GEMINI_EMBEDDING_MODEL=gemini-embedding-001,CORS_ALLOW_ORIGINS=https://<your-project>.vercel.app,OBSERVABILITY_DB_PATH=/tmp/observability.db,AZURE_MONITOR_ENABLED=false,OTEL_ENABLED=false,ENABLE_API_DOCS=true,RATE_LIMIT_REQUESTS=30,RATE_LIMIT_WINDOW_SECONDS=60" `
  --set-secrets "GOOGLE_API_KEY=google-api-key:latest,RAG_API_KEY=rag-api-key:latest"
```

## Disable / Shut Down
```powershell
gcloud run services delete rag-api --region us-central1
gcloud artifacts repositories delete rag-intelligence --location us-central1
```
