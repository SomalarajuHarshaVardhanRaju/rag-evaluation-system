# Module 23: Azure Cloud Deployment & Continuous Delivery

This guide describes the prepared Azure Container Apps architecture, Infrastructure as Code (Bicep), Key Vault secret management, persistent Azure Files storage, GitHub OIDC continuous delivery, cost considerations, validation, and revision rollback.

> **Important:** No Azure resources are provisioned automatically by this module. Review costs and run the provisioning commands manually only when you are ready to deploy.

---

## 1. Architecture

```mermaid
flowchart LR
    User["End User (HTTPS)"] --> UI["Container App: rag-ui (External HTTPS :8501)"]
    UI -->|"Internal HTTPS FQDN"| API["Container App: rag-api (Internal Only :8000)"]
    API --> Gemini["Google Gemini API"]
    API --> KV["Azure Key Vault (RBAC + Managed Identity)"]
    UI --> KV
    API --> ACR["Azure Container Registry (AcrPull, immutable SHA tags)"]
    UI --> ACR
    API --> Files["Azure Files (chroma-data & observability-data)"]
    UI --> Files
    API --> LAW["Log Analytics Workspace"]
    UI --> LAW
```

Key security choices:
- **`rag-api` ingress is internal only** (`external: false`, `allowInsecure: false`) — not exposed directly to the public internet.
- **`rag-ui` exposes HTTPS only** (`external: true`, `allowInsecure: false`) and calls `rag-api` via its internal Container Apps FQDN.
- **No ACR admin credentials** — both Container Apps use a shared User-Assigned Managed Identity with `AcrPull`.
- **No hardcoded secrets** — `GOOGLE_API_KEY` and `RAG_API_KEY` are stored in Azure Key Vault (RBAC mode) and resolved via Managed Identity (`Key Vault Secrets User`).
- **Immutable image tags** — images are tagged and deployed by Git commit SHA (`rag-evaluation-api:<short-sha>`), never `latest`.

---

## 2. Persistent Storage & SQLite Multi-Replica Limitation

`infra/azure/main.bicep` provisions two `Standard_LRS` Azure Files shares mounted across container restarts:
- **`chroma-data`** → `/app/data/chroma_db` (persistent ChromaDB vector index)
- **`observability-data`** → `/app/data/observability` (persistent SQLite `observability.db` + WAL files)

> **Critical SQLite Limitation:** SQLite in WAL mode does **not** safely support concurrent multi-writer access over SMB / Azure Files across multiple container replicas. Therefore, `rag-api` is intentionally constrained to **`apiMinReplicas: 1`, `apiMaxReplicas: 1`** in both `parameters.dev.json` and `parameters.prod.json`.
>
> **Upgrade path for horizontal API scaling:** Migrate observability storage from SQLite to **Azure Database for PostgreSQL Flexible Server** and move rate limiting / circuit breaker state to **Azure Cache for Redis** before raising `apiMaxReplicas > 1`.

---

## 3. Prerequisites

- Azure CLI (`az`) with the Bicep extension (`az bicep install`)
- Docker Desktop (for local image builds)
- An Azure subscription with permissions to create resource groups, RBAC role assignments, Key Vault, ACR, Storage, and Container Apps
- A GitHub repository with Module 22 CI pushed to `main`

---

## 4. Manual Azure Provisioning (Not Run Automatically)

```powershell
# 1. Authenticate and select subscription
az login
az account set --subscription "<SUBSCRIPTION_ID>"

# 2. Create resource group
$RG = "rg-rag-eval-prod"
$LOC = "eastus"
az group create --name $RG --location $LOC

# 3. Validate Bicep template locally BEFORE deploying
az bicep build --file infra/azure/main.bicep

# 4. Provision infrastructure using an immutable Git commit SHA
$SHA = (git rev-parse --short=12 HEAD)
az deployment group create `
  --resource-group $RG `
  --template-file infra/azure/main.bicep `
  --parameters infra/azure/parameters.prod.json `
  --parameters imageTag=$SHA
```

*(Bootstrap note: On the very first deployment before images exist in ACR, build and push the initial SHA-tagged images first or create ACR/Key Vault in step 4, seed secrets in step 5, then deploy Container Apps.)*

---

## 5. Seed Azure Key Vault Secrets

Never put secret values in Bicep files, parameter JSON files, or GitHub commits. Seed them directly:

```powershell
$KV = "<keyVaultName output from Bicep>"
$RAG_KEY = python -c "import secrets; print(secrets.token_urlsafe(32))"

az keyvault secret set --vault-name $KV --name "google-api-key" --value "<YOUR_GOOGLE_API_KEY>"
az keyvault secret set --vault-name $KV --name "rag-api-key" --value "$RAG_KEY"
```

---

## 6. Configure GitHub OIDC Federation (Zero Client Secrets)

1. Create an Entra ID app registration / managed identity for GitHub Actions.
2. Add a **Federated Credential** trusting your GitHub repository:
   - Issuer: `https://token.actions.githubusercontent.com`
   - Subject (for protected `production` environment): `repo:<OWNER>/<REPO>:environment:production`
   - Audience: `api://AzureADTokenExchange`
3. Grant the identity **Contributor** on the resource group (`$RG`) and **AcrPush** on the ACR.
4. In GitHub (**Settings → Environments → `production`**), enable **Required reviewers** protection rules.
5. Configure **Secrets** (non-secret identifiers for OIDC login — no client secret needed!):
   - `AZURE_CLIENT_ID`
   - `AZURE_TENANT_ID`
   - `AZURE_SUBSCRIPTION_ID`
6. Configure **Variables**:
   - `AZURE_ACR_NAME`
   - `AZURE_ACR_LOGIN_SERVER`
   - `AZURE_RESOURCE_GROUP`
   - `AZURE_API_APP_NAME` (`rag-api`)
   - `AZURE_UI_APP_NAME` (`rag-ui`)

---

## 7. Continuous Delivery Workflow

`.github/workflows/deploy-azure.yml` is strictly separate from `.github/workflows/ci.yml`:
- Runs **only** after `RAG Evaluation System CI` succeeds on `main`, or via manual `workflow_dispatch`.
- **Never** runs on `pull_request` events.
- Uses GitHub OIDC (`id-token: write` + `azure/login@v2`).
- Rejects `latest` tags; builds and pushes immutable `<short-sha>` images to ACR.
- Updates `rag-api` and `rag-ui` revisions (`--revision-suffix sha-<short-sha>`).
- Runs `scripts/smoke_test_deployment.py` against the deployed `rag-ui` HTTPS URL and fails the workflow if unhealthy.

---

## 8. Post-Deployment Validation

```powershell
# Run smoke test against external HTTPS UI URL
python scripts/smoke_test_deployment.py --ui-url "https://<ui-fqdn>"

# Optional: inspect revision health in Azure
az containerapp revision list --name rag-api --resource-group $RG -o table
az containerapp revision list --name rag-ui --resource-group $RG -o table
```

---

## 9. Revision Rollback

Because every deployment creates an immutable SHA-tagged revision:

```powershell
# List recent revisions
az containerapp revision list --name rag-api --resource-group $RG -o table

# Activate a previous healthy revision
az containerapp revision activate `
  --name rag-api `
  --resource-group $RG `
  --revision "<previous-healthy-revision-name>"

# Deactivate the bad revision
az containerapp revision deactivate `
  --name rag-api `
  --resource-group $RG `
  --revision "<bad-revision-name>"
```

*(Repeat for `rag-ui` if needed.)*

---

## 10. Cost Considerations

These Azure resources can incur charges once provisioned (estimates depend on region and usage — check the Azure Pricing Calculator before deploying):

| Resource | Configured SKU / Tier | Cost Drivers |
|---|---|---|
| Azure Container Registry | `Basic` | Lowest fixed monthly tier + storage over quota |
| Azure Container Apps (`rag-api`, `rag-ui`) | `0.5 vCPU`, `1Gi` each (Consumption plan) | Active vCPU-seconds, memory-GiB-seconds, requests; `uiMinReplicas: 0` in `dev` reduces idle cost |
| Azure Storage + Azure Files | `Standard_LRS`, `5 GiB` × 2 shares | Provisioned/used SMB capacity and transactions |
| Azure Key Vault | `Standard` | Very low per-10,000 secret operations |
| Log Analytics Workspace | `PerGB2018`, 30-day retention | Ingested log GB (free monthly grant applies at low volume) |
| External Gemini API | `gemini-3.5-flash-lite` | Per-token usage (configured separately in `config/pricing.json`) |

To stop charges completely in dev/testing, delete the resource group:

```powershell
az group delete --name $RG --yes --no-wait
```
