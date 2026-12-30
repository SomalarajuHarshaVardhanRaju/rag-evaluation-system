# Vercel Hobby Deployment Guide (`RAG Intelligence` Frontend)

Deploy the React + TypeScript + Vite frontend (`frontend/`) on Vercel Hobby ($0 personal/hobby tier) connected to your HTTPS Google Cloud Run backend.

## Configuration Files
- [frontend/vercel.json](file:///../frontend/vercel.json) — SPA fallback rewrite (`/(.*)` → `/index.html`), security headers, immutable caching for `/assets/*`.
- [frontend/.env.example](file:///../frontend/.env.example) — Documents `VITE_API_BASE_URL` (no secrets!).

## Step-by-Step Setup

1. Create a free account at `https://vercel.com` and connect your GitHub repository.
2. Import the repository and configure:
   - **Root Directory:** `frontend`
   - **Framework Preset:** `Vite`
   - **Build Command:** `npm run build`
   - **Output Directory:** `dist`
3. Add **Environment Variable** (Vercel Project → Settings → Environment Variables):
   - Name: `VITE_API_BASE_URL`
   - Value: `https://<your-cloud-run-service>-<hash>.a.run.app` (no trailing slash)
   - Never add `GOOGLE_API_KEY`, `RAG_API_KEY`, or any backend secret to Vercel env vars!
4. Click **Deploy**.
5. Copy the resulting `https://<your-project>.vercel.app` URL and set it as `CORS_ALLOW_ORIGINS` on Cloud Run.

## Local Verification
```powershell
cd frontend
npm run build
npm run lint
npm run test
```

## Notes
- **Cold starts:** Cloud Run scales to zero (`min-instances=0`). The Axios client waits up to `60s` and shows a clear cold-start retry hint on timeout.
- **API authentication:** Operators enter `RAG_API_KEY` in the **Connect API** modal; it stays strictly in React memory (never `localStorage`).
- **Vercel Hobby limits:** Personal/non-commercial projects only; check Vercel's current Fair Usage limits for bandwidth and build minutes.
