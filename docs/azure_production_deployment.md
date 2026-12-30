# Azure Production Deployment Guide — RAG Intelligence

This guide covers end-to-end production deployment of the **RAG Intelligence** platform (React frontend + FastAPI backend + optional Streamlit UI) to **Microsoft Azure Container Apps** with **zero hardcoded secrets**, **GitHub OIDC federation**, **Key Vault RBAC**, **immutable SHA image tags**, **Azure Monitor / Application Insights**, and **cost-aware defaults**.

> **Safety Notice:** No Azure resources have been created automatically. Execute the commands below manually once your Azure subscription and GitHub repository are configured.

---

## 1. Azure Architecture

```
Browser (HTTPS)
   │
   ▼
rag-frontend (External HTTPS, 0.25 vCPU / 0.5 GiB, Nginx + React SPA)
   │   • Serves static SPA on /
   │   • Container health probe on /healthz
   │   • Reverse-proxies /api/*, /health, /ready, /metrics, /docs, /openapi.json
   │     to internal rag-api FQDN (zero browser CORS friction, zero frontend secrets)
   ▼
rag-api (Internal Ingress ONLY, 0.5 vCPU / 1 GiB, port 8000)
   ├── User-Assigned Managed Identity (AcrPull + Key Vault Secrets User)
   ├── Azure Key Vault (RBAC mode): google-api-key, rag-api-key
   ├── Azure Files (Standard_LRS): chroma-data (ChromaDB), observability-data (SQLite)
   └── Application Insights ──► Log Analytics Workspace (30-day retention)

rag-ui (Optional Streamlit UI, External HTTPS, 0.5 vCPU / 1 GiB, port 8501)
   └── Calls internal rag-api FQDN

Azure Container Registry (Basic SKU, admin user disabled, immutable SHA tags)
Optional: Azure Database for PostgreSQL Flexible Server (Burstable B1ms, private/firewall-restricted)
```

---

## 2. Local Prerequisites (Install Missing CLIs)

| Tool | Status Check | Install Command (Windows PowerShell) |
| --- | --- | --- |
| Azure CLI (`az`) | `az version` | `winget install -e --id Microsoft.AzureCLI` |
| Bicep CLI | `az bicep version` | `az bicep install` |
| Docker Desktop | `docker --version` | Already installed (`29.10.2`) |
| Git | `git --version` | Already installed (`2.52.0`) |

After installing Azure CLI & Bicep, validate both templates locally:

```powershell
az bicep build --file infra/azure/main.bicep
az bicep build --file infra/azure/monitoring.bicep
```

---

## 3. Infrastructure Deployment Commands (Manual)

```powershell
# 1. Authenticate to Azure
az login
az account set --subscription "<YOUR_SUBSCRIPTION_ID>"

# 2. Variables
$RG = "rg-rag-intelligence-prod"
$LOCATION = "eastus"
$SHA = (git rev-parse --short=12 HEAD)

# 3. Create Resource Group
az group create --name $RG --location $LOCATION

# 4. Validate deployment (what-if preview before creating resources)
az deployment group what-if `
  --resource-group $RG `
  --template-file infra/azure/main.bicep `
  --parameters infra/azure/parameters.prod.json `
  --parameters imageTag=$SHA `
  --parameters alertEmailReceivers='["oncall@your-company.com"]'

# 5. Deploy infrastructure
az deployment group create `
  --resource-group $RG `
  --template-file infra/azure/main.bicep `
  --parameters infra/azure/parameters.prod.json `
  --parameters imageTag=$SHA `
  --parameters alertEmailReceivers='["oncall@your-company.com"]'
```

> **First-time Key Vault ordering note:** Populate the Key Vault secrets (`google-api-key` and `rag-api-key`) immediately after creating the Key Vault (or before starting container revisions that reference them).

---

## 4. Key Vault Configuration

Generate a strong `RAG_API_KEY`:

```powershell
.\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

Store secrets in Azure Key Vault (never in `.env`, Docker images, Git, or Bicep):

```powershell
$KV = "<keyVaultName-from-bicep-output>"

az keyvault secret set --vault-name $KV --name "google-api-key" --value "<YOUR_GEMINI_API_KEY>"
az keyvault secret set --vault-name $KV --name "rag-api-key"    --value "<GENERATED_RAG_API_KEY>"
```

Ensure your operator account has `Key Vault Secrets Officer` to write secrets; the Container Apps Managed Identity only receives least-privilege `Key Vault Secrets User`.

---

## 5. ACR Image Build & Push (Immutable SHA Tags)

Never deploy `:latest` in production.

```powershell
$ACR = "<acrName-from-bicep-output>"
$LOGIN_SERVER = "$ACR.azurecr.io"
$SHA = (git rev-parse --short=12 HEAD)

az acr login --name $ACR

docker build -f Dockerfile -t "$LOGIN_SERVER/rag-evaluation-api:$SHA" .
docker push "$LOGIN_SERVER/rag-evaluation-api:$SHA"

docker build -f frontend/Dockerfile --build-arg VITE_API_BASE_URL="" -t "$LOGIN_SERVER/rag-evaluation-frontend:$SHA" frontend
docker push "$LOGIN_SERVER/rag-evaluation-frontend:$SHA"

docker build -f Dockerfile.streamlit -t "$LOGIN_SERVER/rag-evaluation-ui:$SHA" .
docker push "$LOGIN_SERVER/rag-evaluation-ui:$SHA"
```

---

## 6. Container Apps Deployment

```powershell
az containerapp update --name rag-api      --resource-group $RG --image "$LOGIN_SERVER/rag-evaluation-api:$SHA"      --revision-suffix "sha-$SHA"
az containerapp update --name rag-frontend --resource-group $RG --image "$LOGIN_SERVER/rag-evaluation-frontend:$SHA" --revision-suffix "sha-$SHA"
az containerapp update --name rag-ui       --resource-group $RG --image "$LOGIN_SERVER/rag-evaluation-ui:$SHA"       --revision-suffix "sha-$SHA"
```

**PostgreSQL Option (Module 49):**
By default, `main.bicep` keeps `rag-api` at `minReplicas=1, maxReplicas=1` because SQLite on Azure Files (SMB) is single-writer. Before scaling `rag-api` above 1 replica, provision Azure Database for PostgreSQL Flexible Server (private VNet integration or strict firewall rules — **never** `0.0.0.0` public open access), store `TELEMETRY_DATABASE_URL` in Key Vault, and run `migrations/001_telemetry_schema.sql`.

---

## 7. GitHub OIDC Setup (No Stored Azure Client Secrets)

1. Create an Azure App Registration & Service Principal:
   ```powershell
   az ad app create --display-name "gh-oidc-rag-intelligence"
   $APP_ID = az ad app list --display-name "gh-oidc-rag-intelligence" --query "[0].appId" -o tsv
   az ad sp create --id $APP_ID
   ```
2. Add a Federated Credential for your GitHub repo (`main` branch and `production` environment):
   - Issuer: `https://token.actions.githubusercontent.com`
   - Subject: `repo:<OWNER>/<REPO>:environment:production`
   - Audience: `api://AzureADTokenExchange`
3. Grant minimal RBAC roles on the Resource Group (and ACR Push):
   - `Contributor` scoped to `$RG` (or narrower Container Apps + AcrPush roles).
4. Configure **GitHub Repository/Environment Variables** (Settings → Environments → `production`):
   - `AZURE_CLIENT_ID`
   - `AZURE_TENANT_ID`
   - `AZURE_SUBSCRIPTION_ID`
   - `AZURE_RESOURCE_GROUP`
   - `AZURE_CONTAINER_REGISTRY` (ACR name without `.azurecr.io`)
   - Optional: `AZURE_ACR_LOGIN_SERVER`, `AZURE_API_APP_NAME`, `AZURE_FRONTEND_APP_NAME`, `AZURE_UI_APP_NAME`

`.github/workflows/deploy-azure.yml` triggers **only** after `RAG Evaluation System CI` succeeds on `main`, or via manual `workflow_dispatch`. It never deploys from `pull_request` events.

---

## 8. Environment & Security Configuration

| Setting | Location | Notes |
| --- | --- | --- |
| `GOOGLE_API_KEY` | Azure Key Vault (`google-api-key`) | Never committed or passed to frontend |
| `RAG_API_KEY` | Azure Key Vault (`rag-api-key`) | Constant-time `hmac.compare_digest` check |
| `JWT_SECRET_KEY` | Azure Key Vault (when enabling JWT) | Required if minting HS256 JWTs (`src/enterprise_auth.py`) |
| `API_UPSTREAM_URL` | `rag-frontend` env (auto-wired by Bicep) | `https://<rag-api-internal-fqdn>` for Nginx reverse proxy |
| `VITE_API_BASE_URL` | Build arg (`""` in Docker/Azure) | Empty string uses same-origin Nginx proxy (no `localhost`) |
| `CORS_ALLOW_ORIGINS` | `rag-api` env (Bicep param) | Empty by default when proxied; set approved HTTPS origins if calling API cross-origin |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | `rag-api` env (auto-wired by Bicep) | Connected to Log Analytics Workspace |

---

## 9. Post-Deployment Smoke Tests

Run against the deployed HTTPS URLs (set `$env:RAG_API_KEY` locally for authenticated checks):

```powershell
# Basic checks (public probes + 401 auth enforcement + frontend SPA)
.\venv\Scripts\python.exe scripts/smoke_test_deployment.py `
  --frontend-url "https://<rag-frontend-fqdn>" `
  --ui-url "https://<rag-ui-fqdn>"

# Full checks including live LLM chat + Agentic RAG (consumes Gemini quota)
$env:RAG_API_KEY = "<YOUR_RAG_API_KEY>"
.\venv\Scripts\python.exe scripts/smoke_test_deployment.py `
  --frontend-url "https://<rag-frontend-fqdn>" `
  --run-llm-checks
```

Checks covered:
- Frontend `/` and `/healthz`
- Streamlit `/_stcore/health` (when `--ui-url` provided)
- Backend `/health`, `/ready`, `/docs`, `/metrics`
- Auth enforcement (`GET /api/v1/evaluation/latest` without key returns `401`)
- Authenticated `GET /api/v1/evaluation/latest` and `GET /api/v2/documents`
- Optional live LLM `POST /api/v1/chat` and `POST /api/v2/agentic/query`

---

## 10. Rollback Procedure

```powershell
# List recent revisions
az containerapp revision list --name rag-api --resource-group $RG -o table

# Use project rollback helper (requires explicit target revision + confirmation)
.\venv\Scripts\python.exe scripts/rollback_azure.py `
  --app-name rag-api `
  --resource-group $RG `
  --revision "<previous-revision-name>"
```

---

## 11. Estimated Cost Categories (Conservative Defaults)

Exact costs vary by region and traffic; check the Azure Pricing Calculator before provisioning:
- **Azure Container Registry (`Basic`):** Low fixed monthly fee (includes 10 GiB storage).
- **Azure Container Apps (`Consumption` plan):** Per vCPU-sec / GiB-sec + HTTP requests. `dev` uses `minReplicas: 0` for `rag-ui` and `rag-frontend` to scale to zero when idle; `prod` keeps 1 warm replica each for low cold-start latency.
- **Azure Storage (`Standard_LRS`, 2 × 5 GiB Azure Files SMB):** Very low monthly cost for ChromaDB + SQLite.
- **Azure Key Vault (`Standard`):** Per 10,000 secret operations (negligible at low-to-moderate volume).
- **Log Analytics & Application Insights:** Free monthly ingestion tier up to 5 GiB/month; 30-day retention cap prevents runaway growth.
- **Google Gemini API (`gemini-3.5-flash-lite` + embeddings):** Usage-based outside Azure billing.
- **Optional PostgreSQL Flexible Server (`Burstable B1ms`):** Additional fixed monthly fee only if provisioned.

---

## 12. Troubleshooting

- **Frontend returns `502 Bad Gateway` on `/api/*`:** Verify `API_UPSTREAM_URL` includes `https://` and matches `rag-api`'s internal FQDN; confirm `proxy_ssl_server_name on;` is present in `nginx.conf.template`.
- **Container App fails startup on Key Vault secret:** Ensure the User-Assigned Managed Identity holds `Key Vault Secrets User` and both `google-api-key` and `rag-api-key` secrets exist before revision activation.
- **`/ready` returns `not_ready`:** Check ChromaDB volume mount (`/app/data/chroma_db`) and confirm `GOOGLE_API_KEY` is present in `rag-api`.
- **CORS errors when calling API from a custom domain:** Pass `corsAllowOrigins="https://your-custom-domain.com"` to Bicep (never use `*`).
- **GitHub OIDC login fails:** Verify federated credential subject matches `repo:<OWNER>/<REPO>:environment:production` exactly (case-sensitive).
