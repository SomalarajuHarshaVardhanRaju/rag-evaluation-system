# Free-Tier Deployment Guide — RAG Intelligence (Vercel + Cloud Run + Gemini)

Target monthly cost: **$0** (subject to provider free-tier quotas and fair-use policies — **not guaranteed** if traffic, storage, or LLM calls exceed free limits).

Existing Azure deployment files (`infra/azure/`, `.github/workflows/deploy-azure.yml`) remain preserved as an optional enterprise deployment target.

---

## 1. Vercel Account Setup
1. Sign up at `https://vercel.com` with GitHub (Hobby plan is free for personal, non-commercial use).
2. Review current Hobby bandwidth, build minute, and serverless usage caps.

## 2. Google Cloud Account Setup
1. Sign up at `https://cloud.google.com/free` and activate a project.
2. Choose a Tier-1 Always Free eligible region such as `us-central1`, `us-east1`, or `us-west1`.

## 3. Free-Tier Requirements
- **Vercel Hobby:** Static React/Vite SPA (`frontend/dist`).
- **Google Cloud Run (Always Free monthly allowance):** Includes free request count, vCPU-seconds, and GiB-seconds per month in Tier-1 regions when scaled to zero (`min-instances=0`).
- **Gemini API Free Tier (Google AI Studio):** Use `gemini-3.5-flash-lite` and `gemini-embedding-001` within daily/minute rate caps.

## 4. Billing Account Caveats
- Google Cloud **requires a linked billing account** to enable Cloud Run and Secret Manager, even when usage stays inside the Always Free tier.
- Immediately create a **$1/month budget alert** in **Billing → Budgets & alerts** (50%, 90%, 100%).
- **Artifact Registry** and **Secret Manager** have small free tiers — avoid storing dozens of old large container images! Delete unused tags periodically.

## 5. Google Cloud Project Setup
```powershell
gcloud auth login
$PROJECT_ID = "<your-gcp-project-id>"
$REGION = "us-central1"
gcloud config set project $PROJECT_ID
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
gcloud artifacts repositories create rag-intelligence --repository-format=docker --location=$REGION
```

## 6. Cloud Run Deployment
```powershell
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

> **Note on `--allow-unauthenticated`:** Required so browsers on Vercel can reach `/health`, `/ready`, and `/api/*`. All `/api/v1/*` and `/api/v2/*` routes remain protected by FastAPI's constant-time `X-API-Key` / `Bearer` check (`src/api_auth.py`).

## 7. Gemini Secret Configuration
Generate a strong random `RAG_API_KEY`:
```powershell
.\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```
Create secrets in GCP Secret Manager (never commit to Git or pass to Vercel):
```powershell
"YOUR_GEMINI_API_KEY" | gcloud secrets create google-api-key --data-file=-
"YOUR_RAG_API_KEY"    | gcloud secrets create rag-api-key    --data-file=-
```
Grant the Cloud Run runtime service account `roles/secretmanager.secretAccessor` on both secrets.

## 8. Vercel Environment Variables
In Vercel Project Settings → Environment Variables:
- `VITE_API_BASE_URL` = `https://<your-cloud-run-service>.a.run.app`
- Root Directory = `frontend`, Framework = `Vite`
- **Never** add `GOOGLE_API_KEY` or `RAG_API_KEY` to Vercel!

## 9. GitHub CI/CD
Two dedicated workflows are provided:
- `.github/workflows/vercel-ci.yml` — Frontend `build`, `lint`, `test` on PR/push.
- `.github/workflows/cloudrun-ci.yml` — Backend `py_compile`, offline `pytest`, `regression_gate`, `Dockerfile.cloudrun` build, plus **manual-only** `workflow_dispatch` deploy via GCP Workload Identity Federation (OIDC — zero service account JSON keys).

Required GitHub Environment variables (`free-tier-prod`) if using manual CI deploy:
`GCP_PROJECT_ID`, `GCP_REGION`, `GCP_WIF_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `CLOUD_RUN_SERVICE`, `VERCEL_FRONTEND_ORIGIN`.

## 10. Frontend / Backend Integration
- After deploying Vercel, update `CORS_ALLOW_ORIGINS` on Cloud Run to the exact `https://<your-project>.vercel.app` domain (never `*`).
- In the React UI, click **Connect API** and enter `RAG_API_KEY` (stored strictly in React tab memory, never `localStorage`).
- **ChromaDB Persistence Caveat:** `Dockerfile.cloudrun` preloads the deduplicated ~1.8 MB `employee_handbook` index (`10` unique chunks). Runtime uploads work per active instance but are ephemeral across scale-to-zero/redeploy.

## 11. Smoke Tests
```powershell
.\venv\Scripts\python.exe scripts/smoke_test_deployment.py `
  --frontend-url "https://<your-project>.vercel.app" `
  --api-url "https://<your-cloud-run-service>.a.run.app"
```
Set `$env:RAG_API_KEY` to also test authenticated `/api/v1/evaluation/latest` and `/api/v2/documents`; pass `--run-llm-checks` only when intentionally testing live Gemini quota.

## 12. Rollback
```powershell
gcloud run revisions list --service rag-api --region us-central1
gcloud run services update-traffic rag-api --region us-central1 --to-revisions "<previous-revision>=100"
```
On Vercel, open **Deployments → Previous Deployment → Promote to Production**.

## 13. Cost Monitoring
- GCP Billing → Budgets & alerts (`$1` threshold + email alerts).
- Google AI Studio → Rate limits / Usage dashboard.
- Vercel Dashboard → Usage tab.
- Set `ENABLE_API_DOCS=false` if you want to disable public `/docs` in production.

## 14. Troubleshooting
- **503 / timeout on first request:** Normal Cloud Run cold start (`min-instances=0`); wait 10–30s and retry (Axios client timeout is 60s).
- **CORS error in browser:** Verify `CORS_ALLOW_ORIGINS` matches your Vercel URL exactly (HTTPS, no trailing slash).
- **503 `API authentication is not configured`:** Confirm `rag-api-key` secret is mounted via `--set-secrets`.
- **Uploads disappear after idle period:** Expected with Cloud Run ephemeral disk; use local Docker Compose or a managed vector DB for persistent uploads.

## 15. Service Shutdown Instructions (Stop All Potential Charges)
```powershell
# Remove Cloud Run service
gcloud run services delete rag-api --region us-central1 --quiet
# Remove Artifact Registry repository
gcloud artifacts repositories delete rag-intelligence --location us-central1 --quiet
# Remove secrets
gcloud secrets delete google-api-key --quiet
gcloud secrets delete rag-api-key --quiet
```
In Vercel, delete or pause the project under **Settings → General → Delete Project**.
