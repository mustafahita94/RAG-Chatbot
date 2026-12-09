# Facts-Only Mutual Fund FAQ Assistant

Lightweight RAG assistant that answers **factual** questions about a fixed set of **14 Direct Growth** mutual fund schemes across **HDFC, ICICI Prudential, and Kotak**.

Answers come only from the **14 Groww scheme pages** listed in the problem statement (allowlisted `groww.in` only). AMC, AMFI, and SEBI pages are **not** fetched or indexed.

> **Facts-only. No investment advice.**

## Scope

| AMC | Direct Growth schemes |
| --- | --- |
| **HDFC Mutual Fund** | Mid Cap, Small Cap, Large Cap, Silver ETF FoF, Multi Cap |
| **ICICI Prudential** | Equity Income, Liquid, Aggressive Hybrid, Retirement Pure Equity |
| **Kotak Mahindra** | Contra, Corporate Bond, Floater / Floating Interest, Multi Cap, Pioneer |

Each scheme’s Groww URL is the sole evidence document for that scheme.

### In-scope FAQ types

Expense ratio, exit load, minimum SIP, riskometer, benchmark, and published NAV **when stated on the Groww page**.

### Always refused, redirected, or abstained

- Investment advice, suitability, or “which fund is better”
- Cross-scheme / cross-AMC comparisons (including ambiguous bare aliases like “multi cap”)
- Return calculations — performance questions get a Groww page link only
- Personal identifiers (PAN, Aadhaar, folio, OTP, email, phone)
- ELSS lock-in and statement / capital-gains download (not in the Groww-only corpus) → **abstain**

## Architecture (short)

**Offline ingest → Chroma `mf_facts` → scheme-filtered bge-small retrieve + attribute/Direct rerank → grounded answer**

1. Curate Groww URLs in `corpus/scheme_catalog.yaml` (hosts must appear in `corpus/source_allowlist.yaml`).
2. Fetch → parse → chunk → embed into local Chroma collection `mf_facts`.
3. At ask time: PII screen → intent router → hard `scheme_id` (+ `performance=false`) filter → dense retrieve with `candidate_k≥8` → attribute / Direct Growth rerank → generate or template → validate (≤3 sentences, one application-attached citation, footer date).

Embeddings: local **`BAAI/bge-small-en-v1.5`**. **bge-large is out of scope** for v1 — do not “fix” wrong-fund citations by upgrading the embedder; fix filters / rerank / citation selection instead.

## Setup

### 1. Environment

```powershell
cd "d:\Projects_Next_Leap\RAG Chatbot"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Edit `.env` and set `OPENAI_API_KEY` if you want Groq/OpenAI-compatible generation. Without a key, the factual path still returns a cited answer via **passage-trim** of the selected Direct `key_fact`.

### 2. Ingest / index

If `data/chroma` is already populated you can skip fetch. To rebuild the index from existing chunks:

```powershell
python -m app.ingest index --force
```

Full offline pipeline (fetch → parse → chunk → index):

```powershell
python -m app.ingest all
```

### 3. Verify retrieval (before changing the LLM)

```powershell
python eval/verify_embeddings.py
```

If factual answers cite the **wrong fund**, re-run `verify_embeddings` and fix scheme filters / rerank **before** touching prompts or the chat model.

### 4. Golden ask suite + edge cases

```powershell
python eval/run_eval.py
python eval/run_edgecases.py
```

### 5. Run the UI

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/).

- `GET /health` — liveness
- `POST /api/ask` — body `{ "question": "..." }` only; response `{ kind, sentences, citation, last_updated, disclaimer }`

Questions and answers are **not stored**. No accounts, analytics, or chat history.

### Optional one-shot check

```powershell
.\scripts\check.ps1
```

Runs `verify_embeddings` → `run_eval` (does not start the server). Pass `-Serve` to also launch uvicorn after checks pass.

### Daily scheduler (GitHub Actions)

Workflow [`.github/workflows/daily-ingest.yml`](.github/workflows/daily-ingest.yml) refreshes the offline corpus every day at **10:30 AM IST** (`cron: "30 10 * * *"` + `timezone: "Asia/Kolkata"`):

1. `bash scripts/scheduled_ingest.sh` → `python -m app.ingest all` (fetch → parse → chunk → index)
2. Upload ingest reports + refreshed `data/chroma` as Actions artifacts
3. `python eval/verify_embeddings.py` (quality gate; needle drift warns, does not fail the job)
4. `python scripts/sync_chroma_deploy.py` → commit + push `deploy/chroma/` so **Render Free auto-redeploys** with the fresh baked index

**Enable it:** push the repo to GitHub on the **default branch**, turn on Actions, then use **Actions → Daily corpus ingest → Run workflow** for a dry run. Optional manual flags: skip fetch / force index / skip verify / skip deploy push.

Local Windows equivalent (does not push to Render):

```powershell
.\scripts\scheduled_ingest.ps1
.\scripts\scheduled_ingest.ps1 -Verify
python scripts/sync_chroma_deploy.py
```

See [deployment-plan.md](deployment-plan.md) for Vercel + Render rollout.

Local Windows equivalent:

```powershell
.\scripts\scheduled_ingest.ps1
.\scripts\scheduled_ingest.ps1 -Verify
```

## Response contract

| Rule | Requirement |
| --- | --- |
| Length | At most 3 sentences |
| Citation | Exactly one allowlisted Groww source link (app-attached) |
| Footer | `Last updated from sources: <date>` |
| Advice / compare / returns | Refuse or performance template — never invent rankings or % returns |
| PII | Never collect; PII template + Groww education citation |
| Sources | `groww.in` hosts only |

## Known limitations

- Only the **14 Direct Growth** Groww pages above. Other schemes, Regular / IDCW plans as answer targets, and other AMCs are out of scope.
- Figures match **Groww** (often expense ratio exclusive of GST), not AMC “TER incl. GST” pages.
- ELSS lock-in and statement download are **not** in corpus → abstain.
- Schemes without successfully fetched/indexed Groww content **abstain**.
- Short aliases can collide across AMCs (especially “multi cap”). Ambiguous matches **refuse**; name the AMC.
- Figures are only as current as the last ingestion; the footer date is the document freshness signal from the cited Groww scrape.
- Published **NAV** comes from the indexed Groww page when present — not a live query-time ticker. Re-run `python -m app.ingest all` to refresh.
- One citation cannot support an answer split across multiple documents — the assistant uses the higher-precedence passage or abstains.
- The intent router is lexical; unusual phrasing can be misrouted. The golden set is the regression check.
- Local bge-small can miss facts when page wording differs sharply from the question — **abstain** is the safe outcome. Cross-scheme TERs stay close in embedding space, so the hard `scheme_id` filter remains mandatory.
- This system does not provide investment advice; refusal behavior is part of the product.
- Keep **one** process using `data/chroma` at a time (avoid concurrent CLI ask + uvicorn).

## Project layout

```text
app/                 # FastAPI, ask pipeline, policy, RAG, ingest
app/ui/index.html    # Single-page UI (local / same-origin)
corpus/              # Catalog, allowlist, raw snapshots (gitignored content)
data/chroma/         # Local working vector index (gitignored)
deploy/chroma/       # Committed Chroma snapshot baked into Render image
eval/
  golden.yaml
  run_eval.py
  verify_embeddings.py
.github/workflows/
  daily-ingest.yml       # 10:30 AM IST corpus refresh
scripts/
  build_frontend.py      # Vercel static build (injects API_BASE_URL)
  sync_chroma_deploy.py  # data/chroma → deploy/chroma
  scheduled_ingest.sh    # CI / Linux daily ingest
  scheduled_ingest.ps1   # Windows local daily ingest
render.yaml              # Render Blueprint (API)
vercel.json              # Vercel static UI
```

## Disclaimer

**Facts-only. No investment advice.**
