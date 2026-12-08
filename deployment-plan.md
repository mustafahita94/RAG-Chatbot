# Deployment Plan — Vercel (Frontend) + Render (Backend)

Facts-only Mutual Fund FAQ Assistant deployed on two free tiers:

| Layer | Platform | Plan | Role |
| --- | --- | --- | --- |
| Frontend | **Vercel** | Hobby (free) | Static UI (`app/ui/index.html`) |
| Backend | **Render** | Free web service | FastAPI + Chroma + local `bge-small` embeddings |

Today the app is a **monolith**: FastAPI serves both `/` (HTML) and `POST /api/ask`. The browser calls a relative `/api/ask`. Splitting hosts requires a few code/config changes before go-live (listed below). This document is the plan only — it does not implement those changes.

---

## 1. Target topology

```text
Browser
  │
  ├─ GET  https://<app>.vercel.app/          → Vercel static HTML/CSS/JS
  │
  └─ POST https://<service>.onrender.com/api/ask
                                              → Render FastAPI
                                                   ├─ policy / templates
                                                   ├─ Chroma (baked or disk) mf_facts
                                                   ├─ local BAAI/bge-small-en-v1.5
                                                   └─ Groq chat (optional; passage-trim fallback if no key)
```

| Concern | Choice |
| --- | --- |
| Source of truth | One GitHub repo (recreate/push after the accidental repo delete) |
| Frontend API URL | Build-time inject `API_BASE_URL` into static JS (Vercel env → build) |
| Backend CORS | Allow only the Vercel production (and preview) origins |
| Vector index (Free) | **Bake** committed `deploy/chroma` into the Docker image (sync from local `data/chroma`) |
| Vector index (paid) | Optional Render persistent disk at `/data/chroma` (Starter+) |
| Corpus refresh | Keep GitHub Actions daily ingest; refresh Free index by rebuilding/redeploying with a new snapshot |
| Secrets | Render dashboard only (`OPENAI_API_KEY`). Never commit `.env` |

Local `uvicorn` + served HTML remains valid for development. Production UI lives on Vercel; Render may keep `/` as a health/debug page or stop serving the full UI (`SERVE_UI=false`).

---

## 2. Free-tier constraints (read before deploying)

### Vercel Hobby (frontend)

- Plenty for a single static page + Tailwind CDN.
- Env vars are **build-time** for static HTML — changing `API_BASE_URL` needs a redeploy.
- Custom domain optional later; default `*.vercel.app` is fine for v1.

### Render Free (backend) — critical

| Limit | Free plan | Impact on this app |
| --- | --- | --- |
| RAM | **512 MB** | Local `sentence-transformers` + Chroma + FastAPI is tight. Expect OOM risk on cold start with default `bge-small` + full PyTorch stack. |
| CPU | 0.1 CPU | Acceptable for low FAQ traffic; cold start feels slower than paid. |
| Spin-down | Idle **15 min** → sleep | First ask after sleep pays cold start (~1 min platform wake + model load). |
| Hours | **750 Free instance hours / month** | Spun-down time does not count; heavy always-awake demos can exhaust the quota. |
| Filesystem | **Ephemeral**; **no persistent disk on Free** | Runtime writes are lost on spin-down / redeploy / restart. Do **not** rely on writing Chroma at runtime on Free. |
| Custom domain | Supported on Free | Optional; default `*.onrender.com` is fine for v1. |
| Cron / SSH / one-off jobs | Not on Free | Keep ingest on **GitHub Actions**; no shell access to poke the filesystem. |
| Health / deploy | Dashboard health check | Use `GET /health`. |

**Chroma strategy on Free (recommended)**

1. Locally run ingest + `verify_embeddings` + `run_eval` until green.
2. **Sync a known-good index into `deploy/chroma/` and bake that folder into the Docker image** (`python scripts/sync_chroma_deploy.py`).
3. Set `CHROMA_PATH=/app/data/chroma`. Treat the index as **read-only** in production.
4. To refresh corpus: re-sync `deploy/chroma`, commit, rebuild/redeploy — not an in-place volume update on Free.

**Paid upgrade path (only if needed)**

| Need | Plan | Notes |
| --- | --- | --- |
| Persistent disk + no spin-down | **Starter** (`0.5c-512mb`, ~$7/mo) + disk (~$0.25/GB/mo) | Same 512 MB RAM — helps durability/ops, **not** OOM. Mount disk at `/data/chroma`. |
| More RAM for embedder | **Standard** (`1c-2g`, ~$25/mo) | Use if Free/Starter OOMs after slim Docker. |

**Go / no-go for Free RAM**

1. **Preferred free path:** slim Docker image (CPU torch), bake `bge-small` + committed `deploy/chroma` into the image, confirm RSS stays under ~450 MB after warmup.
2. If Free OOMs: slim further (or MiniLM **only if** eval still passes); otherwise move to **Standard** for 2 GB RAM. Do **not** switch to `bge-large`.
3. Do **not** “fix” wrong citations by upgrading the embedder on Render — out of scope and worse for memory.

---

## 3. Prerequisites (before platform setup)

### 3.1 Accounts and repo

1. Recreate / push a private or public GitHub repo for this project (needed for Vercel + Render Git deploy and for daily ingest Actions).
2. Vercel account (Hobby).
3. Render account (Free web service; card may be required later for bandwidth overages — keep demos light).
4. Groq (or OpenAI-compatible) API key for generation — optional; without it, factual answers still work via passage-trim.

### 3.2 Code changes required (implementation checklist)

Do these in the repo before connecting platforms:

| # | Change | Why |
| --- | --- | --- |
| 1 | Add FastAPI **CORS** middleware; allow `https://*.vercel.app` and eventual custom domain via `CORS_ORIGINS` env | Browser on Vercel ≠ API host |
| 2 | Make UI call `${API_BASE_URL}/api/ask` instead of relative `/api/ask` | Split hosts |
| 3 | Add a tiny **frontend build** (or `scripts/build_frontend.py`) that copies `app/ui/index.html` → `frontend/dist/index.html` and injects `API_BASE_URL` | Static hosting + Vercel env |
| 4 | Add `vercel.json` pointing at `frontend/dist` (or root static output) | Correct Vercel project root |
| 5 | Add `Dockerfile` + optional `render.yaml` for API | Reproducible Render deploy |
| 6 | Respect `PORT` (Render injects it); start with `uvicorn app.main:app --host 0.0.0.0 --port $PORT` | Platform networking |
| 7 | Free: sync `data/chroma` → `deploy/chroma`, bake that folder into the image, set `CHROMA_PATH=/app/data/chroma`. Paid: mount disk at `/data/chroma` | Persist / ship index correctly |
| 8 | Point Render health check at `GET /health` (already exists) | Deploy readiness |
| 9 | Ensure `.dockerignore` excludes `.venv`, `.git`, `corpus/raw`, local `data/chroma`, caches — but **allows** `deploy/chroma` (including Chroma `*.bin` HNSW files) | Smaller builds without dropping the index |
| 10 | Decide: keep FastAPI `/` as optional fallback UI or return a short “API only” message in production (`SERVE_UI=false`) | Avoid two UIs drifting |

**Do not** put `OPENAI_API_KEY` or a populated `.env` in the image or repo.

Deploy config is Render-oriented (`render.yaml` + `Dockerfile` baking `deploy/chroma`). Do not reintroduce Railway-specific files.

### 3.3 Index bootstrap strategy

`data/chroma/` stays gitignored for local work. Production Free deploys bake the **committed** snapshot at `deploy/chroma/`.

**Recommended v1 approach (Render Free — bake into image)**

1. Locally run `python -m app.ingest all` (or `index --force` if chunks exist).
2. Confirm `python eval/verify_embeddings.py` and `python eval/run_eval.py` pass.
3. Run `python scripts/sync_chroma_deploy.py` to copy `data/chroma` → `deploy/chroma`.
4. Commit `deploy/chroma/` and push; Dockerfile `COPY deploy/chroma ./data/chroma` with `CHROMA_PATH=/app/data/chroma`.
5. Redeploys ship a fresh image; spin-down does **not** wipe baked image layers — only runtime writes are lost (acceptable if the API never writes the index).

**Alternative (Render Starter+ with disk)**

1. Deploy with empty or seed disk at `/data/chroma`.
2. Seed once via a controlled copy mechanism (build artifact download on first boot, or rebuild with bake then migrate). Prefer baking or a one-shot seed script over ad-hoc SSH (Free has no shell).
3. Subsequent deploys **reuse the disk** — do not wipe `/data/chroma` on every restart.

**Daily freshness**

- Keep `.github/workflows/daily-ingest.yml` (10:30 AM IST).
- After a green run, download the `chroma-mf-facts-*` artifact into local `data/chroma/`, then either:
  - **Free:** `python scripts/sync_chroma_deploy.py` → commit `deploy/chroma` → redeploy Render, or
  - **Paid disk:** replace files on the mounted volume and restart the service.

Do **not** move daily ingest onto a Render Free cron — Free web services are the wrong place for scheduled corpus jobs.

---

## 4. Backend on Render

### 4.1 Service shape

- **One** Web Service: `rag-api` (or similar).
- Runtime: **Docker** (preferred for control over torch / chromadb) or native Python + start command.
- Public HTTP: Render-provided `*.onrender.com` (custom domain optional).
- Health check path: `/health`.
- Instance type: **Free** for v1; upgrade only if OOM or disk persistence is required.
- Auto-deploy from the GitHub main branch.

### 4.2 Suggested Dockerfile outline

```dockerfile
# Outline only — implement during deploy work
FROM python:3.11-slim
WORKDIR /app
# Install CPU-only torch first if needed to control size/RAM, then requirements
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY corpus/scheme_catalog.yaml corpus/source_allowlist.yaml ./corpus/
# Free path: bake the committed deploy snapshot into the image
COPY deploy/chroma ./data/chroma
# Optional: pre-download embedding model at build time to avoid race on first ask
ENV CHROMA_PATH=/app/data/chroma
ENV HF_HOME=/app/.cache/huggingface
ENV SERVE_UI=false
EXPOSE 8000
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

Notes:

- Prefer **CPU** wheels; do not pull CUDA.
- Pre-download `BAAI/bge-small-en-v1.5` in the image so first ask after spin-up skips Hugging Face download.
- Image builds that include torch + model + Chroma will be large and slower on Free pipeline minutes — keep `.dockerignore` tight.
- For paid disk mode, omit baking Chroma (or bake as bootstrap only) and set `CHROMA_PATH=/data/chroma`.

### 4.3 Optional `render.yaml` (Blueprint)

```yaml
# Outline only — implement during deploy work
services:
  - type: web
    name: rag-api
    runtime: docker
    plan: free
    healthCheckPath: /health
    envVars:
      - key: CHROMA_PATH
        value: /app/data/chroma
      - key: SERVE_UI
        value: "false"
      - key: CORS_ORIGIN_REGEX
        value: https://.*\.vercel\.app
      - key: OPENAI_API_KEY
        sync: false
      - key: CORS_ORIGINS
        sync: false
```

Dashboard-created services are fine for v1; Blueprint is optional for reproducibility.

### 4.4 Persistent disk (paid only)

| Setting | Value |
| --- | --- |
| Availability | **Not on Free** — requires Starter+ |
| Mount path | `/data/chroma` |
| Size | Smallest offered (Chroma today ≈ **2 MB**) |
| Contents | Chroma persistent client files for `mf_facts` + `index_manifest.json` |

Disks disable zero-downtime deploys (brief swap). One instance only.

### 4.5 Environment variables (Render)

| Variable | Required | Example / notes |
| --- | --- | --- |
| `OPENAI_API_KEY` | Recommended | Groq key; empty → passage-trim factual path |
| `OPENAI_BASE_URL` | Optional | `https://api.groq.com/openai/v1` |
| `CHAT_MODEL` | Optional | `openai/gpt-oss-120b` |
| `CHAT_TEMPERATURE` | Optional | `0` |
| `CHAT_MAX_TOKENS` | Optional | `80` |
| `CHROMA_PATH` | **Yes** | Free bake: `/app/data/chroma`; paid disk: `/data/chroma` |
| `CHROMA_COLLECTION` | Optional | `mf_facts` |
| `EMBEDDING_MODEL` | Optional | `BAAI/bge-small-en-v1.5` |
| `CORS_ORIGINS` | **Yes** | Comma-separated Vercel URLs |
| `SERVE_UI` | Optional | `false` in production |
| `PORT` | Set by Render | Do not hardcode |

Mirror non-secret defaults from `.env.example`. Keep retrieval thresholds the same as local eval.

### 4.6 Deploy steps (Render)

1. Create a **Web Service** from the GitHub repo.
2. Choose **Docker** deploy; confirm Dockerfile path at repo root.
3. Select **Free** instance (or Starter+ if attaching a disk).
4. Set env vars above (`CHROMA_PATH` matches bake vs disk).
5. Ensure the image includes a seeded Chroma snapshot (Free) or seed the disk (paid).
6. Set health check to `/health`; deploy; wait until healthy.
7. Smoke: `POST /api/ask` with one golden question per AMC (HDFC expense, ICICI Aggressive Hybrid exit load, Kotak Contra min SIP).
8. Confirm CORS preflight from the browser origin (after Vercel is up).

### 4.7 Cold start expectations

On Free, after 15 minutes idle:

1. Platform spins the service down.
2. Next request triggers ~**1 minute** platform wake (Render may show a loading page).
3. Process imports torch / sentence-transformers / chromadb.
4. Embedding model loads into RAM (faster if baked into the image).
5. First `/api/ask` may still take **tens of seconds** after wake.

Mitigations: accept slow first hit for demo; document it in README; or upgrade to a paid always-on plan.

---

## 5. Frontend on Vercel

### 5.1 Project shape

| Setting | Value |
| --- | --- |
| Framework preset | Other / static |
| Build command | e.g. `python scripts/build_frontend.py` or `npm run build` if a tiny Node injector is preferred |
| Output directory | `frontend/dist` |
| Install command | Only if the build needs deps; pure copy+inject can be zero-install |

### 5.2 `vercel.json` (illustrative)

```json
{
  "buildCommand": "python scripts/build_frontend.py",
  "outputDirectory": "frontend/dist",
  "framework": null
}
```

Exact keys depend on Vercel project settings vs file; keep one source of truth.

### 5.3 Environment variables (Vercel)

| Variable | Scope | Notes |
| --- | --- | --- |
| `API_BASE_URL` | Production (+ Preview) | `https://<service>.onrender.com` — **no trailing slash** |

Preview deployments: either point Preview at the same Render API, or add a Render preview environment later (out of Free scope). For v1, Production + Preview can share the Render Free API URL.

### 5.4 Deploy steps (Vercel)

1. Import the same GitHub repo.
2. Set root / build / output as above.
3. Set `API_BASE_URL` to the Render public URL.
4. Deploy Production.
5. Copy the `*.vercel.app` URL into Render `CORS_ORIGINS` and redeploy API if needed.
6. Open the Vercel URL → run the three example questions → confirm Source link + footer date.

### 5.5 UI behavior to preserve

- Disclaimer visible: **Facts-only. No investment advice.**
- No chat history, accounts, or analytics.
- Reload clears the in-memory answer.
- Payload remains `{ "question": "..." }` only.

---

## 6. Security and privacy

| Rule | Deployment implication |
| --- | --- |
| No PII collection | Do not add auth, cookies, or analytics on Vercel |
| Logs | Render logs: `kind`, latency, optional `scheme_id` — never raw questions |
| Secrets | Groq key only on Render; rotate via dashboard |
| CORS | Deny `*` in production; allow known Vercel origins |
| Corpus | Public Groww pages only; do not upload personal data into the image or disk |
| HTTPS | Both platforms terminate TLS on their default domains |

---

## 7. End-to-end rollout order

```text
1. Implement code/config checklist (§3.2) — done in repo
2. Local eval green (verify_embeddings + run_eval + edgecases)
3. python scripts/sync_chroma_deploy.py  (Free bake snapshot)
4. Push to GitHub including deploy/chroma/
5. Deploy Render API (Blueprint or Web Service); wait for healthy /health
6. Smoke API with curl/httpx
7. Deploy Vercel with API_BASE_URL → Render URL
8. Set CORS_ORIGINS to Vercel URL; redeploy API
9. Browser E2E on three example questions + one refusal + one PII template
10. Document production URLs in README (optional follow-up)
11. Re-enable / verify daily-ingest Actions; refresh = sync_chroma_deploy + redeploy (Free)
```

Do **not** point Vercel at localhost. Do **not** deploy until Chroma is seeded — empty index → widespread abstain.

---

## 8. Verification checklist

### Backend

- [ ] `GET /health` → `status=ok`, expected `chroma_path` and `chat_model`
- [ ] Chroma collection `mf_facts` non-empty at `CHROMA_PATH`
- [ ] Factual ask (HDFC Mid Cap expense) → ≤3 sentences, one Groww citation, footer date
- [ ] Refusal ask → template, no retrieve dependency
- [ ] Missing/invalid Groq key → still cited factual via passage-trim
- [ ] Memory after warmup: process stays under Free 512 MB (or Standard if not)
- [ ] After 15+ min idle → first request recovers (spin-up + answer)

### Frontend

- [ ] Page loads disclaimer + three AMC examples
- [ ] Submit hits Render host (Network tab), not Vercel `/api`
- [ ] CORS succeeds (no browser blocked-by-CORS)
- [ ] Reload clears answer

### Ops

- [ ] Redeploy API without losing the baked/disk index strategy documented above
- [ ] Document how to refresh Chroma after Actions ingest (rebuild image on Free)
- [ ] Sleep → wake path tested once (Free)

---

## 9. Operations runbook (short)

| Task | How |
| --- | --- |
| Redeploy API | Push to GitHub → Render auto-deploy |
| Redeploy UI | Push → Vercel; or change `API_BASE_URL` → redeploy |
| Refresh corpus (Free) | Actions ingest → `sync_chroma_deploy.py` → commit `deploy/chroma` → redeploy Render |
| Refresh corpus (paid disk) | Replace `/data/chroma` files → restart service |
| Rotate Groq key | Render Environment → update → redeploy/restart |
| Incident: all abstain | Check `CHROMA_PATH` + collection count; re-bake / re-seed Chroma |
| Incident: OOM / 502 | Check Render metrics; slim image or upgrade to Standard (2 GB) |
| Incident: CORS errors | Confirm `CORS_ORIGINS` matches exact Vercel origin (scheme + host) |
| Incident: suspended Free service | Check 750-hour quota / bandwidth; wait for month reset or move to paid |

---

## 10. Cost summary (expected)

| Service | Cash cost | Soft limits |
| --- | --- | --- |
| Vercel Hobby | $0 | Static page well within Hobby |
| Render Free | $0 | Spin-down + 512 MB RAM + 750 hrs + no disk are the real constraints |
| Render Starter + tiny disk | ~$7/mo + ~$0.25/GB | Always-on + disk; **still 512 MB RAM** |
| Render Standard | ~$25/mo | 2 GB RAM if embedder OOMs |
| Groq free tier | $0 | 30 RPM / tight TPM — prompts already short |
| GitHub Actions | Free minutes | Daily ingest workflow |

If Render Free cannot hold the embedding process stably, the cheapest **memory** upgrade is **Standard (~$25/mo)** for the API only; keep Vercel on Hobby free. Starter alone does not buy more RAM.

---

## 11. Out of scope for this deployment

- Relying on runtime Chroma writes on Render Free (ephemeral FS)
- Always-on / no spin-down without a paid compute plan
- Multi-region, replicas, or HA Chroma
- Moving embeddings to a paid hosted vector DB
- Putting the FastAPI app on Vercel serverless (local Chroma + sentence-transformers do not fit that model)
- Committing the local working tree `data/chroma/` or Hugging Face caches (use committed `deploy/chroma` bake snapshot instead)

---

## 12. Success criteria

Deployment is done when:

1. Users open the **Vercel** URL and get contract-compliant answers from the **Render** API.
2. Citations remain single allowlisted Groww links with footer dates from corpus metadata.
3. Secrets are not in git; Chroma is available after deploy via baked image (Free) or disk (paid).
4. Free-tier (or documented paid fallback) stays within budget and memory after warmup.
5. Daily ingest → index refresh path is written down and operable without Render Free cron/SSH.

---

## 13. Next action after this plan

§3.2 deploy wiring is in the repo (`CORS_*` / `SERVE_UI`, UI `API_BASE_URL` + `scripts/build_frontend.py`, `scripts/sync_chroma_deploy.py`, `deploy/chroma`, `Dockerfile`, `render.yaml`, `vercel.json`, `.dockerignore`). Next: push to GitHub (include `deploy/chroma`), then execute §7 in order (Render → verify Chroma → Vercel → CORS origins → E2E).
