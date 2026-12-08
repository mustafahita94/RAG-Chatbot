# Deployment Plan — Vercel (Frontend) + Railway (Backend)

Facts-only Mutual Fund FAQ Assistant deployed on two free tiers:

| Layer | Platform | Plan | Role |
| --- | --- | --- | --- |
| Frontend | **Vercel** | Hobby (free) | Static UI (`app/ui/index.html`) |
| Backend | **Railway** | Free ($5/mo usage credit) | FastAPI + Chroma + local `bge-small` embeddings |

Today the app is a **monolith**: FastAPI serves both `/` (HTML) and `POST /api/ask`. The browser calls a relative `/api/ask`. Splitting hosts requires a few code/config changes before go-live (listed below). This document is the plan only — it does not implement those changes.

---

## 1. Target topology

```text
Browser
  │
  ├─ GET  https://<app>.vercel.app/          → Vercel static HTML/CSS/JS
  │
  └─ POST https://<service>.up.railway.app/api/ask
                                              → Railway FastAPI
                                                   ├─ policy / templates
                                                   ├─ Chroma (volume) mf_facts
                                                   ├─ local BAAI/bge-small-en-v1.5
                                                   └─ Groq chat (optional; passage-trim fallback if no key)
```

| Concern | Choice |
| --- | --- |
| Source of truth | One GitHub repo (recreate/push after the accidental repo delete) |
| Frontend API URL | Build-time inject `API_BASE_URL` into static JS (Vercel env → build) |
| Backend CORS | Allow only the Vercel production (and preview) origins |
| Vector index | Persistent Railway volume at `/data/chroma` |
| Corpus refresh | Keep GitHub Actions daily ingest; sync artifact → Railway volume (manual or scripted) |
| Secrets | Railway dashboard only (`OPENAI_API_KEY`). Never commit `.env` |

Local `uvicorn` + served HTML remains valid for development. Production UI lives on Vercel; Railway may keep `/` as a health/debug page or stop serving the full UI.

---

## 2. Free-tier constraints (read before deploying)

### Vercel Hobby (frontend)

- Plenty for a single static page + Tailwind CDN.
- Env vars are **build-time** for static HTML — changing `API_BASE_URL` needs a redeploy.
- Custom domain optional later; default `*.vercel.app` is fine for v1.

### Railway Free (backend) — critical

| Limit | Free plan | Impact on this app |
| --- | --- | --- |
| RAM | **0.5 GB / service** | Local `sentence-transformers` + Chroma + FastAPI is tight. Expect OOM risk on cold start with default `bge-small` + full PyTorch stack. |
| CPU | 1 vCPU | Acceptable for low FAQ traffic. |
| Credit | $5 / month usage | Sleeping services cost little; awake compute + egress draw from $5. |
| Sleep | Idle ~5–10 min → sleep | First ask after sleep pays cold start (wake + model load). |
| Volume | **1 × 0.5 GB** | Chroma index today ≈ **2 MB** — fine. Do **not** also store huge model caches on the volume if avoidable. |
| Custom domain / cron | Not on Free | Use `*.up.railway.app`; keep ingest on **GitHub Actions**, not Railway cron. |
| Services | Up to 3 in 1 project | Use **one** service for the API. |

**Go / no-go for Free RAM**

1. **Preferred free path:** slim Docker image (CPU torch or ONNX), bake or download `bge-small` once, mount only Chroma on the 0.5 GB volume, confirm RSS stays under ~450 MB after warmup.
2. If Free OOMs: use Railway **Trial** (1 GB RAM, 30 days) to validate, then either optimize further or move backend to **Hobby** ($5/mo, always-on, higher limits).
3. Do **not** “fix” wrong citations by switching to `bge-large` on Railway — out of scope and worse for memory.

Optional fallback already noted in config: `EMBEDDING_MODEL` MiniLM — only if eval still passes; prefer keeping `BAAI/bge-small-en-v1.5` if memory allows.

---

## 3. Prerequisites (before platform setup)

### 3.1 Accounts and repo

1. Recreate / push a private or public GitHub repo for this project (needed for Vercel + Railway Git deploy and for daily ingest Actions).
2. Vercel account (Hobby).
3. Railway account (Free; Trial helps first deploy).
4. Groq (or OpenAI-compatible) API key for generation — optional; without it, factual answers still work via passage-trim.

### 3.2 Code changes required (implementation checklist)

Do these in the repo before connecting platforms:

| # | Change | Why |
| --- | --- | --- |
| 1 | Add FastAPI **CORS** middleware; allow `https://*.vercel.app` and eventual custom domain via `CORS_ORIGINS` env | Browser on Vercel ≠ API host |
| 2 | Make UI call `${API_BASE_URL}/api/ask` instead of relative `/api/ask` | Split hosts |
| 3 | Add a tiny **frontend build** (or `scripts/build_frontend.py`) that copies `app/ui/index.html` → `frontend/dist/index.html` and injects `API_BASE_URL` | Static hosting + Vercel env |
| 4 | Add `vercel.json` pointing at `frontend/dist` (or root static output) | Correct Vercel project root |
| 5 | Add `Dockerfile` + `railway.toml` (or Nixpacks start command) for API | Reproducible Railway deploy |
| 6 | Respect `PORT` (Railway injects it); start with `uvicorn app.main:app --host 0.0.0.0 --port $PORT` | Platform networking |
| 7 | Set `CHROMA_PATH=/data/chroma` in Railway; mount volume at `/data/chroma` | Persist index across deploys |
| 8 | Add `GET /health` healthcheck in Railway (already exists) | Deploy readiness |
| 9 | Ensure `.dockerignore` excludes `.venv`, `.git`, `corpus/raw`, local caches | Smaller / faster builds |
| 10 | Decide: keep FastAPI `/` as optional fallback UI or return a short “API only” message in production (`SERVE_UI=false`) | Avoid two UIs drifting |

**Do not** put `OPENAI_API_KEY` or a populated `.env` in the image or repo.

### 3.3 Index bootstrap strategy

`data/chroma/` is gitignored. Production needs a seeded index.

**Recommended v1 approach**

1. Locally run `python -m app.ingest all` (or `index --force` if chunks exist).
2. Confirm `python eval/verify_embeddings.py` and `python eval/run_eval.py` pass.
3. On first Railway deploy, copy the local `data/chroma/` contents onto the mounted volume (Railway CLI, one-off job, or temporary `curl`/S3-style download in an entrypoint **only if** the artifact is private and not committed).
4. Subsequent deploys **reuse the volume** — do not wipe `/data/chroma` on every restart.

**Daily freshness**

- Keep `.github/workflows/daily-ingest.yml` (10:30 AM IST).
- After a green run, download the `chroma-mf-facts-*` artifact and update the Railway volume (manual for Free; optional later: CI job that SSHs/API-uploads into the volume or rebuilds a release artifact the entrypoint pulls).

Free Railway has **no cron** — do not move daily ingest onto Railway Free.

---

## 4. Backend on Railway

### 4.1 Service shape

- **One** service: `rag-api` (or similar).
- Builder: Docker (preferred for control over torch / chromadb) or Nixpacks + start command.
- Public HTTP: Railway-provided `*.up.railway.app`.
- Healthcheck path: `/health`.
- Restart policy: default.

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
# Optional: pre-download embedding model at build time to avoid race on first ask
ENV CHROMA_PATH=/data/chroma
ENV HF_HOME=/app/.cache/huggingface
EXPOSE 8000
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

Notes:

- Prefer **CPU** wheels; do not pull CUDA.
- Pre-download `BAAI/bge-small-en-v1.5` in the image **or** on first boot into ephemeral disk — not into the 0.5 GB Chroma volume if space is tight.
- Ephemeral disk on Free is limited (~1 GB); keep image lean.

### 4.3 Volume

| Setting | Value |
| --- | --- |
| Mount path | `/data/chroma` |
| Size | 0.5 GB (Free max) |
| Contents | Chroma persistent client files for `mf_facts` + `index_manifest.json` |

Only one replica can mount a volume — Free already allows one replica. Redeploys with a volume briefly interrupt the service (documented Railway caveat).

### 4.4 Environment variables (Railway)

| Variable | Required | Example / notes |
| --- | --- | --- |
| `OPENAI_API_KEY` | Recommended | Groq key; empty → passage-trim factual path |
| `OPENAI_BASE_URL` | Optional | `https://api.groq.com/openai/v1` |
| `CHAT_MODEL` | Optional | `openai/gpt-oss-120b` |
| `CHAT_TEMPERATURE` | Optional | `0` |
| `CHAT_MAX_TOKENS` | Optional | `80` |
| `CHROMA_PATH` | **Yes** | `/data/chroma` |
| `CHROMA_COLLECTION` | Optional | `mf_facts` |
| `EMBEDDING_MODEL` | Optional | `BAAI/bge-small-en-v1.5` |
| `CORS_ORIGINS` | **Yes** | Comma-separated Vercel URLs |
| `SERVE_UI` | Optional | `false` in production |
| `PORT` | Set by Railway | Do not hardcode |

Mirror non-secret defaults from `.env.example`. Keep retrieval thresholds the same as local eval.

### 4.5 Deploy steps (Railway)

1. Create project → New service from GitHub repo.
2. Set root / Dockerfile path; configure start if not using Docker CMD.
3. Attach volume at `/data/chroma`.
4. Set env vars above.
5. Seed the volume with a known-good `data/chroma` snapshot.
6. Deploy; wait for healthy `/health`.
7. Smoke: `POST /api/ask` with one golden question per AMC (HDFC expense, ICICI Aggressive Hybrid exit load, Kotak Contra min SIP).
8. Confirm CORS preflight from the browser origin (after Vercel is up).

### 4.6 Cold start expectations

On Free, after sleep:

1. Platform wakes the container.
2. Process imports torch / sentence-transformers / chromadb.
3. Embedding model loads into RAM.
4. First `/api/ask` may take **tens of seconds**.

Mitigations: accept slow first hit for demo; document it in README; or upgrade to Hobby for always-on.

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
| `API_BASE_URL` | Production (+ Preview) | `https://<service>.up.railway.app` — **no trailing slash** |

Preview deployments: either point Preview at the same Railway API, or add a Railway PR environment later (out of Free scope). For v1, Production + Preview can share the Railway Free API URL.

### 5.4 Deploy steps (Vercel)

1. Import the same GitHub repo.
2. Set root / build / output as above.
3. Set `API_BASE_URL` to the Railway public URL.
4. Deploy Production.
5. Copy the `*.vercel.app` URL into Railway `CORS_ORIGINS` and redeploy API if needed.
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
| Logs | Railway logs: `kind`, latency, optional `scheme_id` — never raw questions |
| Secrets | Groq key only on Railway; rotate via dashboard |
| CORS | Deny `*` in production; allow known Vercel origins |
| Corpus | Public Groww pages only; do not upload personal data into the volume |
| HTTPS | Both platforms terminate TLS on their default domains |

---

## 7. End-to-end rollout order

```text
1. Implement code/config checklist (§3.2)
2. Push to GitHub
3. Local eval green (verify_embeddings + run_eval + edgecases)
4. Deploy Railway API + volume + seed Chroma
5. Smoke API with curl/httpx
6. Deploy Vercel with API_BASE_URL
7. Set CORS_ORIGINS to Vercel URL; redeploy API
8. Browser E2E on three example questions + one refusal + one PII template
9. Document production URLs in README (optional follow-up)
10. Re-enable / verify daily-ingest Actions; define volume refresh procedure
```

Do **not** point Vercel at localhost. Do **not** deploy until Chroma is seeded — empty index → widespread abstain.

---

## 8. Verification checklist

### Backend

- [ ] `GET /health` → `status=ok`, expected `chroma_path` and `chat_model`
- [ ] Chroma collection `mf_facts` non-empty on volume
- [ ] Factual ask (HDFC Mid Cap expense) → ≤3 sentences, one Groww citation, footer date
- [ ] Refusal ask → template, no retrieve dependency
- [ ] Missing/invalid Groq key → still cited factual via passage-trim
- [ ] Memory after warmup: process stays under Free 512 MB (or Trial/Hobby if not)

### Frontend

- [ ] Page loads disclaimer + three AMC examples
- [ ] Submit hits Railway host (Network tab), not Vercel `/api`
- [ ] CORS succeeds (no browser blocked-by-CORS)
- [ ] Reload clears answer

### Ops

- [ ] Redeploy API without wiping volume
- [ ] Document how to refresh Chroma after Actions ingest
- [ ] Sleep → wake path tested once (Free)

---

## 9. Operations runbook (short)

| Task | How |
| --- | --- |
| Redeploy API | Push to GitHub → Railway auto-deploy |
| Redeploy UI | Push → Vercel; or change `API_BASE_URL` → redeploy |
| Refresh corpus | Actions daily ingest → download artifact → replace volume files → restart service if needed |
| Rotate Groq key | Railway Variables → update → redeploy/restart |
| Incident: all abstain | Check volume mount + collection count; re-seed Chroma |
| Incident: OOM / 502 | Check Railway metrics; slim image or upgrade plan |
| Incident: CORS errors | Confirm `CORS_ORIGINS` matches exact Vercel origin (scheme + host) |

---

## 10. Cost summary (expected)

| Service | Cash cost | Soft limits |
| --- | --- | --- |
| Vercel Hobby | $0 | Static page well within Hobby |
| Railway Free | $0 (+ $5 usage credit) | Sleep + 0.5 GB RAM are the real constraints |
| Groq free tier | $0 | 30 RPM / tight TPM — prompts already short |
| GitHub Actions | Free minutes | Daily ingest workflow |

If Railway Free cannot hold the embedding process stably, the cheapest reliable upgrade is **Railway Hobby ($5/mo)** for the API only; keep Vercel on Hobby free.

---

## 11. Out of scope for this deployment

- Custom domains on Railway Free
- Always-on / no-sleep without Hobby
- Multi-region, replicas, or HA Chroma
- Moving embeddings to a paid hosted vector DB
- Putting the FastAPI app on Vercel serverless (local Chroma + sentence-transformers do not fit that model)
- Publicly committing `data/chroma` or Hugging Face caches

---

## 12. Success criteria

Deployment is done when:

1. Users open the **Vercel** URL and get contract-compliant answers from the **Railway** API.
2. Citations remain single allowlisted Groww links with footer dates from corpus metadata.
3. Secrets are not in git; Chroma survives redeploys on the Railway volume.
4. Free-tier (or documented Hobby fallback) stays within budget and memory after warmup.
5. Daily ingest path for index refresh is written down and operable without Railway cron.

---

## 13. Next action after this plan

§3.2 code changes are in the repo (`CORS_*` / `SERVE_UI`, UI `API_BASE_URL` + `scripts/build_frontend.py`, `Dockerfile`, `railway.toml`, `vercel.json`, `.dockerignore`). Next: push to GitHub, then execute §7 in order (Railway → seed Chroma → Vercel → CORS origins → E2E).
