# Implementation Plan — Facts-Only Mutual Fund FAQ Assistant

Phase-wise build plan derived from `architecture.md` (and `problemStatement.md`). Each phase has a clear outcome, work items, files, and an exit gate. Do not start a later phase until the previous gate passes.

## Guiding rules for every phase

- Groww is the **reference product context** only. Never fetch or index Groww URLs.
- Evidence hosts are official AMC + regulator hosts only: `hdfcfund.com` / `files.hdfcfund.com`, `icicipruamc.com` / `digitalfactsheet.icicipruamc.com`, `kotakmf.com`, `amfiindia.com`, `sebi.gov.in` (and `www.` variants).
- Product scope is **all 14 Direct Growth schemes** across **HDFC, ICICI Prudential, and Kotak** (architecture §3). Incomplete index state means abstain — not a reduced product scope.
- Cross-AMC and cross-scheme comparisons refuse. Ambiguous bare aliases that match multiple schemes (e.g. “multi cap”) refuse.
- The model never chooses the citation URL or the last-updated date.
- Questions and answers are not stored. No chat history, accounts, or analytics.
- Prefer abstaining when indexed documents do not support the fact.
- Response contract (architecture §1): ≤3 sentences, exactly one application-attached citation, footer `Last updated from sources: <date>`, no advice / comparisons / return calculations.

## Phase map

Maps to architecture §13 build order.

| Phase | Name | Outcome |
| --- | --- | --- |
| 0 | Project skeleton | Runnable empty app, deps, config, ignore rules |
| 1 | Catalog and allowlist | Curated official URLs for **all 14 schemes** (3 AMCs), host checks, catalog loader |
| 2 | Fetch, parse, chunk | Snapshots on disk for every catalogued scheme; Direct-plan table rows preserved |
| 3 | Index and retrieval | Chroma `mf_facts`; scheme-filtered bge-small + attribute/Direct rerank |
| 4 | Policy and templates | PII, intent, multi-AMC scheme detect; bind ask path to Phase 3 retrieve contract |
| 5 | Generation and validation | Grounded answers from filtered passages; Direct key_fact citation preference |
| 6 | API and UI | `POST /api/ask` plus disclaimer UI; one indexed example per AMC (not Liquid) |
| 7 | Evaluation and README | Golden suite + `verify_embeddings`; document bge-small / hard filters |

```mermaid
flowchart LR
    p0[0 Skeleton] --> p1[1 Catalog]
    p1 --> p2[2 Ingest parse]
    p2 --> p3[3 Index retrieve]
    p3 --> p4[4 Policy]
    p4 --> p5[5 Generate validate]
    p5 --> p6[6 API UI]
    p6 --> p7[7 Eval README]
```

RAG path to ship: **offline ingest → Chroma `mf_facts` → scheme-filtered bge-small retrieve + attribute/Direct rerank → grounded answer**.

---

## Phase 0 — Project skeleton

**Goal.** Create the repository layout and a FastAPI process that starts, with no RAG behavior yet.

### Work

1. Create the directory tree from architecture §5:
   - `app/`, `app/policy/`, `app/rag/`, `app/ingest/`, `app/ui/`
   - `corpus/`, `corpus/raw/`, `data/chroma/`, `eval/`
2. Add `requirements.txt` (or `pyproject.toml`) with at least:
   - `fastapi`, `uvicorn`
   - `pydantic`, `python-dotenv`, `pyyaml`
   - `httpx`, `beautifulsoup4`, `lxml`
   - `pypdf` (or equivalent PDF parser)
   - `chromadb`, `sentence-transformers`
   - `openai` (OpenAI-compatible chat client)
3. Add `.gitignore` for `.env`, `corpus/raw/`, `data/chroma/`, `__pycache__/`, virtualenvs.
4. Add `.env.example` with `CHAT_MODEL`, `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `CHROMA_PATH`, `MIN_RETRIEVAL_SCORE` (architecture §11).
5. Implement `app/config.py` to load those settings with safe defaults.
6. Implement a minimal `app/main.py` that serves `GET /health` and a placeholder `GET /`.
7. Add empty package `__init__.py` files where needed.

### Exit gate

- `uvicorn app.main:app` starts without errors.
- `GET /health` returns 200.
- `.env` is gitignored; `.env.example` is committed.

---

## Phase 1 — Catalog and allowlist

**Goal.** Lock the full 14-scheme / 3-AMC corpus boundary in data files before downloads (architecture §3, §6).

### Work

1. Write / extend `corpus/source_allowlist.yaml` with:
   - HDFC: `hdfcfund.com`, `www.hdfcfund.com`, `files.hdfcfund.com`
   - ICICI Prudential: `icicipruamc.com`, `www.icicipruamc.com`, `digitalfactsheet.icicipruamc.com`
   - Kotak: `kotakmf.com`, `www.kotakmf.com`
   - Regulators: `amfiindia.com`, `www.amfiindia.com`, `sebi.gov.in`, `www.sebi.gov.in`
2. Write / extend `corpus/scheme_catalog.yaml` for **all 14** schemes using architecture catalog ids:

   **HDFC (5):** `hdfc-mid-cap-direct-growth`, `hdfc-small-cap-direct-growth`, `hdfc-large-cap-direct-growth`, `hdfc-silver-etf-fof-direct-growth`, `hdfc-multi-cap-direct-growth`

   **ICICI Prudential (4):** `icici-equity-income-direct-growth` (Groww slug: `icici-prudential-equity-i-come-fund-direct-growth`), `icici-liquid-direct-growth`, `icici-aggressive-hybrid-direct-growth`, `icici-retirement-pure-equity-direct-growth`

   **Kotak (5):** `kotak-contra-direct-growth`, `kotak-corporate-bond-direct-growth`, `kotak-floater-short-term-direct-growth` (aliases for Floater / Floating Interest Rates Fund), `kotak-multi-cap-direct-growth`, `kotak-pioneer-direct-growth`
3. For each scheme, research and fill official URLs only:
   - Factsheet (`doc_type: factsheet`) and/or Direct scheme page (`doc_type: scheme_page`)
   - Groww `reference_url` for brief traceability; never fetchable
   - Set `amc: hdfc | icici | kotak` on every scheme
4. Add / extend `shared_documents`:
   - AMFI or SEBI ELSS lock-in page
   - **Per-AMC** investor-services pages for statements / capital-gains (HDFC, ICICI, Kotak)
   - AMFI investor-education URL (refusal citation)
   - SEBI investor-education URL (PII citation)
5. Add **AMC-safe aliases** per scheme (full names + `hdfc mid cap`, `icici liquid`, `kotak contra`, …). Do **not** rely on bare colliding tokens (`multi cap`) as the only alias — those must either be unique or intentionally multi-match → refusal.
6. Implement / extend `app/catalog.py`:
   - Load YAML; reject non-allowlisted and `groww.in` document URLs
   - Expose helpers: list schemes (optionally by `amc`), resolve aliases, get factsheet URL, get AMC statement URL, get shared education URLs
   - `detect_schemes` must return every matching `scheme_id` (cross-AMC collisions included)

### Exit gate

- Catalog loads without validation errors for **all 14 schemes**.
- Every `documents[].url` host is allowlisted.
- No Groww URL appears under fetchable documents.
- Unit check: unknown host and `groww.in` both raise/reject.
- Alias check: `HDFC Multi Cap` and `Kotak Multi Cap` resolve to different ids; bare `multi cap` hits both (or is omitted as a sole alias).

---

## Phase 2 — Fetch, parse, and chunk

**Goal.** Download allowlisted documents, parse HTML/PDF with Direct-plan table fidelity, and produce chunk objects with full metadata. Do not embed yet (architecture §7).

Ingest order: **HDFC, then ICICI, then Kotak**. Inspect one Direct page/factsheet per AMC before embedding everything.

### Work

1. Implement `app/ingest/fetch.py`:
   - Iterate catalog document URLs only
   - Save bytes under `corpus/raw/<doc_id>/`
   - Record `source_url`, `fetched_at`, `content_hash`, `http_status`
   - Skip and report non-200 responses; never write empty fact placeholders
2. Implement `app/ingest/parse.py`:
   - HTML → title, headings, paragraphs, tables
   - PDF → page text and tables where possible
   - Serialize table rows as `Expense ratio | Direct | 0.78%` style text
   - Extract document `as_of` when printed on the page/PDF
   - Strip navigation, cookie banners, repeated legal footers, share buttons
   - Mark return/CAGR/rank sections with `performance: true`
3. Implement / re-run `app/ingest/chunk.py` using the **data-informed strategy below** (refines architecture’s 400–800 / heading-only defaults for this full 3-AMC corpus).
4. Add a CLI entrypoint, e.g. `python -m app.ingest.fetch` and `python -m app.ingest.chunk`, or one `ingest` command with substeps.
5. Manually inspect **one scheme per AMC** end to end (recommended: HDFC Mid Cap **page**, ICICI Aggressive Hybrid **factsheet**, Kotak Contra **page**) and confirm:
   - Direct Growth expense ratio is an intact atomic `key_fact` with the correct scheme-name prefix
   - ICICI exit-load / min-investment / riskometer / benchmark prose facts are atomic (not buried in portfolio packs)
   - Regular plan figures remain distinguishable where present
   - Kotak Historical Returns / Return Calculator rows are in `performance_pack` only (even if parse left `performance: false`)
   - Thin ICICI digital-factsheet shells (`CHAT WITH US`) produce **no** chunks
   - Chunk text never uses another holding/scheme name as the scheme prefix

#### Parsed-corpus research notes (input to chunking)

Observed from all **29** `corpus/raw/*/parsed.json` after Phase 2 work 2 (HDFC + ICICI + Kotak + shared; `_parse_report.json`):

| Signal | Finding | Chunking implication |
| --- | --- | --- |
| Corpus shape | 14 scheme_pages, 8 factsheets, 4 investor_services, 3 shared education/category | Strategy must be **AMC-aware**, not one HTML shape |
| HDFC Direct pages | Clean FAQ coverage: expense / min SIP / riskometer / benchmark / exit load as `Attribute \| Direct \| Value`; median block ≈ **6 words** | Keep pipe rows as first-class atomic `key_fact`s |
| ICICI scheme pages | All 4 digital pages are **3-block shells** (title + “CHAT WITH US” + phone); **0** key-fact rows | **Skip** these docs; do not prefer empty `scheme_page` over factsheet |
| ICICI factsheets | Only reliable pipe rows are expense Direct/Regular; exit load, application amount, riskometer, benchmark live as **heading/paragraph prose**, often glued to holdings noise | Add **prose key-fact extractors**; do not rely on pipe-only rules |
| ICICI expense section names | Expense pipes sit under unrelated holding sections (e.g. “ICICI Lombard…”, “HDFC Bank Ltd.”) | Prefix from catalog `scheme_name` / `scheme_id`, **never** from `section` |
| Kotak Direct pages | Expense present on all 5; exit load / min SIP only on some; **no** riskometer/benchmark pipes | Emit available atomic facts; incomplete FAQ coverage → later abstain, not invented rows |
| Intra-doc duplicate pipes | Same attr+plan repeated (HDFC Mid Cap min SIP; Kotak Contra exit load ×2 with different wording) | Deduplicate by `(attribute, plan)`; keep the **longest** value text |
| Non-plan pipe rows | 80+ Kotak pipes are returns / portfolio / rolling stats (`Banks \| 25.73 %`, CAGR grids) | Never promote to `key_fact`; treat return grids as performance; holdings as low-value narrative or drop |
| Performance flags incomplete | Kotak `Historical Returns` / `Return Calculator` / rolling tables mostly `performance: false` despite return % | **Section-name rescue** into `performance_pack` before factual packing |
| Section sizes (excl. Silver PDF) | **n=395**; median **35 words**; ~52% &lt;40; only ~9% in 120–279; 14 ≥400 (SEBI/AMFI) | Architecture 400–800 is wrong; keep **120–280** pack + aggressive tiny-section merge |
| Silver Index PDF | `hdfc-silver-etf-fof-factsheet`: **3649** blocks / ~62k words / **118** Direct+Regular expense pipes from **many** schemes | Scheme-scope window or prefer Direct page; never flat-chunk |
| Catalog twins | HDFC large/multi/small: factsheet + page share **same** `source_url` | Deduplicate; prefer richer doc (usually page when equal) |
| Shared docs | AMFI ELSS sections median ~95 words; SEBI FAQ collapses to **3** pseudo-sections (max **5205** words) | ELSS: section pack. SEBI: **paragraph** pack by token budget |
| Coverage gap | ICICI Liquid has only the empty digital page (no PDF factsheet in catalog yet) | Chunk report must mark **no usable facts**; product abstains until a factsheet URL is added |
| Token reality | Key facts often **&lt;30 tokens** per row/snippet | Prefer small precise chunks over large blended ones |

#### Chunking strategy (work 3 implementation spec)

**Input:** each `corpus/raw/<doc_id>/parsed.json` (+ sibling `meta.json`).  
**Output:** `corpus/raw/<doc_id>/chunks.json` and a rollup `corpus/raw/_chunk_report.json` (include `skip_reason`, `scoped`, `key_fact_count`, `prose_key_fact_count`, `performance_count`).

**A. Pre-pass**

1. Skip docs with empty `blocks`.
2. Skip **thin shells**: docs with ≤5 blocks and zero `Attribute \| Direct\|Regular \| Value` rows and no recoverable prose attributes (covers all current ICICI digital pages). Record `skip_reason: thin_or_empty`.
3. **AMC-aware twin selection** (same `scheme_id`, optionally same or different URL):
   - If one twin is thin/empty and the other has usable blocks → chunk the usable doc only (ICICI: prefer **factsheet**).
   - If both share the same `source_url` and both are usable → chunk one; prefer `scheme_page` when block richness is comparable (HDFC large/multi/small).
   - Never emit two chunk sets for the same `(scheme_id, source_url)`.
4. For multi-scheme PDFs (`hdfc-silver-etf-fof-factsheet`): restrict blocks to a window around the target scheme heading (`Silver ETF Fund of Fund`). If the window is still noisy or lacks scheme-local FAQ rows, prefer the Direct scheme page for key facts and mark the PDF `scoped` (or skip after page succeeds).
5. **Performance rescue (before packing):** force `performance: true` on blocks whose `section` (or leading heading) matches return-like labels — at least: `Historical Returns`, `Return Calculator`, `Rolling Returns`, `Benchmark Performance`, `CAGR`, `SWP Calculator`, `SIP Calculator` (case-insensitive). Also force it on non-plan table rows that look like return grids (many `%` cells / tenor headers like `1Y|3Y|5Y`).

**B. Chunk types** (emit in this order per doc)

1. **`key_fact` (atomic) — pipe rows**  
   - Every `table_row` matching `Attribute | Direct | Value` or `Attribute | Regular | Value`.  
   - One attribute+plan → one chunk. Never merge different attributes.  
   - **Dedupe** identical `(attribute_family, plan)` within a doc; keep the longest value.  
   - Prefix with catalog scheme name when `scheme_id` is known, e.g.  
     `HDFC Mid Cap Fund — Expense ratio (TER) | Direct | 0.73%`  
     / `ICICI Prudential Aggressive Hybrid Fund — Expense ratio | Direct | 0.79%`  
     so bge-small sees the scheme token even when parse `section` is a holding name.  
   - Set `performance: false` on these chunks.  
   - Map attribute families: `expense_ratio`, `min_sip`, `exit_load`, `riskometer`, `benchmark`, else `other`.

2. **`key_fact` (atomic) — prose extractors (ICICI factsheets and similar)**  
   When pipe coverage for a scheme doc is missing FAQ attrs, extract additional atomic facts from heading+first paragraph (or a single dense paragraph), then normalize to the same prefixed pipe-like text when possible:
   - **exit_load:** section/heading starts with `Exit load` → one chunk from the exit-load prose only (stop before holdings/`Equity Shares` noise).  
   - **min_sip / min_investment:** `Application Amount for fresh Subscription` / `Min.Addl.Investment` / SIP minimum lines → one chunk per distinct attribute.  
   - **benchmark:** first benchmark index name near Riskometer / “Benchmark” labelling (e.g. parenthetical index before “This Product is suitable…”).  
   - **riskometer:** only if a discrete risk level is present; do not stuff the whole “suitable for investors…” blurb into the atomic chunk — put suitability prose in `section_pack`.  
   - Do **not** invent values. If the PDF parse mixed exit load with portfolio lines, truncate at the first holdings marker.

3. **`key_fact_bundle`**  
   - One per scheme doc that has ≥1 Direct (or prose) key fact.  
   - Concatenate only the **kept** Direct/prose FAQ attrs actually found (may be expense-only on some Kotak/ICICI docs).  
   - Never include return %, portfolio weights, or Regular-only rows in the Direct bundle.

4. **`section_pack` (narrative)**  
   - Group remaining non-performance blocks by `section`.  
   - Exclude: already-emitted key-fact rows; portfolio weight tables; chat/cookie/nav chrome.  
   - Target **120–280 tokens** per chunk (≈90–210 words). Soft max **320 tokens**.  
   - If a section is smaller than **40 tokens**, merge with the next same-performance narrative section; do not merge across the performance boundary.  
   - If a section exceeds **280 tokens**, split on paragraph boundaries with **40-token overlap** (required for SEBI FAQ pseudo-sections).  
   - Never split a `table_row` across chunks.  
   - Drop ultra-short orphan labels (&lt;3 tokens) unless they are part of a key_fact row.

5. **`performance_pack`**  
   - Pack blocks with `performance: true` after the rescue pass (plus section heading).  
   - Same size targets as section packs.  
   - Metadata `performance: true` required so Phase 3 retrieval can filter them out of factual generation.

**C. Metadata on every chunk**

`chunk_id`, `chunk_type` (`key_fact` \| `key_fact_bundle` \| `section_pack` \| `performance_pack`), `doc_id`, `doc_type`, `scheme_id`, `scheme_name`, `plan`, `option`, `amc`, `section`, `source_url`, `as_of`, `fetched_at`, `performance`, `attribute` (for key facts: `expense_ratio` / `min_sip` / `exit_load` / `riskometer` / `benchmark` / `other`), `token_estimate`.  
Optional but useful: `extraction` (`pipe` \| `prose`) on key facts for debugging ICICI recall.

**D. Defaults that refine architecture §7 for this corpus**

| Parameter | Architecture default | Updated from full parsed corpus |
| --- | --- | --- |
| Primary narrative target | 400–800 tokens | **120–280 tokens** (median section ≈35 words) |
| Overlap | 80 tokens | **40 tokens** |
| Heading-only split | Yes | Heading/section group **then** token pack; SEBI → paragraph pack |
| Table rows | Don’t split | Don’t split; promote **plan** pipes to atomic chunks; **ignore** holdings/return pipes as key facts |
| Key-fact sources | Tables only | Tables **+** ICICI prose extractors |
| Doc preference | Implicit / prefer page | **Skip thin pages**; prefer factsheet when page is empty (ICICI); prefer page on equal HDFC twins |
| Multi-scheme PDF | Implicit full index | **Scheme-scoped window** or page-preferred |
| Performance tagging | Trust parse flag | Parse flag **+** section-name / return-grid rescue (Kotak) |

**E. Per-AMC expected chunk shape (inspection anchors)**

| AMC | Primary doc | Must-have atomic facts | Performance isolation |
| --- | --- | --- | --- |
| HDFC | Mid Cap / Large Cap Direct **page** | expense, min SIP, riskometer, exit load (+ benchmark when present) | `Benchmark Performance` packs only |
| ICICI | Aggressive Hybrid / Equity Income **factsheet** | expense Direct (+ Regular distinguishable); prose exit load and/or application amount when parsed cleanly | `CAGR` / Scheme performance packs only |
| Kotak | Contra Direct **page** | expense; exit load and min SIP when present | Historical / Return Calculator / rolling grids in performance packs only |

**F. Inspection checklist**

- HDFC page `chunks.json`: atomic Direct key rows with scheme prefix; no twin factsheet double-emit.  
- ICICI factsheet: expense `key_fact` prefixed with the **scheme** name (not a holding section); thin digital pages skipped in `_chunk_report.json`.  
- Kotak page: expense `key_fact` present; duplicate exit-load pipes collapsed; return % grids not in `key_fact` / `section_pack`.  
- Bundle chunks list only real FAQ attrs (no return tables).  
- Performance packs countable via `performance: true`; key-fact chunks never marked performance.  
- Silver PDF either scoped to FoF or deferred to the Direct page.

### Exit gate

- Every catalogued scheme with a **usable** fetch has parsed + chunked output across all three AMCs; thin/empty shells are explicitly skipped in the chunk report (not silently empty `chunks.json`).
- At least one Direct expense `key_fact` exists per AMC after ingest (anchors: HDFC Mid Cap `0.73%`-class row, one ICICI factsheet Direct TER, Kotak Contra Direct TER).
- ICICI schemes that only have empty digital pages (e.g. Liquid until a PDF is catalogued) are reported as **no key facts** — not falsely green.
- Performance chunks are flagged and countable; key-fact chunks are not marked performance; Kotak return tables do not leak into factual packs.
- Near-duplicate factsheet/page pairs are not double-emitted; ICICI prefers factsheet over empty page.
- Failed URLs remain listed in the fetch report and produce no chunks.

---

## Phase 3 — Index and retrieval

**Goal.** Embed non-empty chunks into Chroma `mf_facts` and retrieve supporting passages for per-AMC example questions (architecture §7 step 7, §8.4).

### Chunk-corpus research (update drivers)

Observed from current `corpus/raw/*/chunks.json` + `_chunk_report.json` after Phase 2 work 3 (**21** docs, **210** chunks):

| Signal | Finding | Index / retrieval implication |
| --- | --- | --- |
| Scale | **210** vectors total (HDFC 59 / ICICI 47 / Kotak 42 / shared≈62) | Tiny index — **bge-large buys almost nothing**; filters + rerank dominate |
| Mix | `section_pack` **125**, `key_fact` **48**, `performance_pack` **24**, `key_fact_bundle` **13** | Most mass is narrative; FAQ answers live in the **48** short key facts |
| Key-fact length | Median **~13 tokens** (p90 ≈31); scheme-prefixed pipe/prose rows | High-precision targets; easy to lose under section packs (median **~281** tokens) |
| Cross-scheme near-duplicates | **13** Direct expense rows with near-identical templates (`… — Expense ratio … \| Direct \| x.xx%`) across 3 AMCs | Dense similarity alone cannot separate schemes → **hard `scheme_id` filter** (model size will not fix this) |
| ICICI prose facts | **9** `extraction=prose` key facts (exit load / min investment / benchmark) | Index them like pipe rows; keep `extraction` in metadata for debug, not as a hard filter |
| Incomplete schemes | **13/14** schemes have ≥1 Direct expense key fact; **`icici-liquid-direct-growth` missing** (thin page skipped) | Do not invent vectors; Liquid asks must abstain until a factsheet is catalogued/chunked |
| Bundles | 13 `key_fact_bundle`s sit next to atomics | Index them, but retrieval must prefer matching atomic `key_fact` when attribute is known |
| Performance | 24 packs (`performance: true`) | Index for completeness / factsheet pointer; **always exclude** from factual retrieve |
| Shared docs | ELSS / statements / education with null/`shared` scheme_id | Route ELSS/statement queries to `shared` only |
| Metadata | `amc` / `extraction` present on scheme key facts; section packs often omit `attribute` | Store `scheme_id`, `amc`, `performance`, `chunk_type`, `attribute`, `extraction`, `doc_type`, `source_url`, `as_of`, `fetched_at`, `doc_id` |

### Embedding model decision

**Verdict: use `BAAI/bge-small-en-v1.5`. Do not switch to bge-large for v1.**

| Option | Verdict for this corpus |
| --- | --- |
| `sentence-transformers/all-MiniLM-L6-v2` | Optional fallback only (config override). Weaker on short finance FAQs. |
| **`BAAI/bge-small-en-v1.5`** | **Default.** 384-d, retrieval-tuned, already wired in config/`.env`; enough for ~210 chunks when hard filters + attribute rerank are on. |
| `BAAI/bge-large-en-v1.5` | **Out of scope.** ~3× heavier (1024-d) for the same failure mode: cross-scheme TER paraphrases. Larger embedder does not replace `scheme_id` filtering. |

Why small is enough here:

1. Index is **~210** passages — not a recall-at-scale problem.
2. Winning passages are **short labeled key facts**, not long semantic essays.
3. The hard cases are **near-paraphrase TERs across schemes**; that is a metadata problem, not an embedding-capacity problem.
4. Local latency/RAM stay low for a laptop FAQ demo; re-index after chunk changes stays cheap.

### Work

1. Implement / keep `app/ingest/index.py` against the **current** `chunks.json` set:
   - Default embedder: **`BAAI/bge-small-en-v1.5`** via sentence-transformers (`EMBEDDING_MODEL`; bge-large not used)
   - For BGE, embed **documents as raw chunk text**; embed **queries** with the BGE query instruction prefix (`Represent this sentence for searching relevant passages: `)
   - Upsert into persistent Chroma collection **`mf_facts`** at `CHROMA_PATH`
   - Index **every** non-empty chunk in `chunks.json` (pipe + prose key facts, bundles, section packs, performance packs). Skip dirs with no / empty `chunks.json` (thin ICICI pages, duplicate twins, deferred Silver PDF already omitted in Phase 2)
   - Persist filter metadata: `scheme_id`, `amc`, `performance`, `chunk_type`, `attribute`, `extraction`, `doc_type`, `source_url`, `as_of`, `fetched_at`, `doc_id`
   - Write a manifest of doc ids, content fingerprints, embed model id, dates; note `bge_large_out_of_scope: true`
   - Re-ingest: replace only documents whose chunk fingerprint or embed model id changed; after Phase 2 re-chunk, force re-index once so ICICI/Kotak prose key facts enter Chroma
   - Do **not** special-case Liquid — absence of chunks is the correct indexed state (retrieve → abstain)
2. Implement / keep `app/rag/retrieve.py` as **scheme-filtered dense retrieval + attribute-aware (and Direct-plan) rerank**.

#### Embedding research notes (measured on live `mf_facts`, bge-small)

Re-checked after Phase 3 work 1 with `BAAI/bge-small-en-v1.5` (384-d, L2-normalized) on the indexed **210** chunks. Source of truth: `eval/verify_embeddings.py` + scheme-scoped dense ranks. Upgrading to bge-large does **not** remove these failure modes.

| Observation | Measured signal on `mf_facts` | Retrieval implication |
| --- | --- | --- |
| Short **pipe** FAQ rows rank well dense-only | Mid Cap expense → target `key_fact` **#1 sim 0.883**; Kotak Contra min SIP → **#1 sim 0.907**; ICICI Aggressive Hybrid expense Direct → **#1 sim 0.899** | Dense alone is enough for clean `Attribute \| Direct \| value` rows **inside** a scheme filter |
| Long / noisy **prose** key_facts lose dense | ICICI Aggressive Hybrid **exit load** (prose, CAGR digits glued on) ranks dense **#6 sim 0.812**, behind benchmark **0.857**, bundle **0.849**, Direct TER **0.836**, Regular TER **0.823**, a section pack **0.820** (`gap_vs_top ≈ +0.045`) | **Attribute-aware rerank is mandatory** for prose FAQ attrs; hybrid must promote matching `exit_load` / `min_sip` / `benchmark` over denser siblings |
| `candidate_k` must cover dense losers | Exit-load target only appears at dense rank **6** inside one scheme | Keep `candidate_k ≥ 8` (do not shrink to 3–4); otherwise rerank never sees the correct chunk |
| Cross-scheme TER near-duplicates | Mid Cap expense unfiltered Direct TER ranks: Mid Cap **0.883** → Multi Cap **0.867** (Δ0.016) → Small Cap **0.857** → Large Cap **0.854**; Kotak/ICICI TERs still **0.73–0.78** | **Hard `scheme_id` filter is mandatory**. Within-AMC paraphrases are the closest distractors; cross-AMC still clear `MIN_RETRIEVAL_SCORE` |
| Direct vs Regular almost tie | Same ICICI expense query: Direct TER **0.8988** vs Regular **0.8961** (Δ **0.0027**) | Prefer **Direct** plan rows when the question says Direct Growth / does not ask Regular; do not treat Regular as equal citation fodder |
| Bundles ride near atomics | Bundle often dense **#2** (Mid Cap 0.847; Kotak SIP 0.855; ICICI exit 0.849) | When attribute is known, matching atomic `key_fact` must beat `key_fact_bundle` after rerank |
| Absolute similarities are high | Sibling key_facts routinely **0.75–0.90**; even wrong attrs clear 0.80+ | `MIN_RETRIEVAL_SCORE` (0.35) is only a coarse floor; correctness = scheme filter + attribute (+ plan) match |
| Incomplete schemes | `icici-liquid-direct-growth` has **0** vectors | Filtered retrieve returns `[]` → upstream abstain; do not invent Liquid facts |
| Section packs still dense-competitive on prose FAQs | ICICI exit-load path: a style/section pack beat the exit-load key_fact on cosine | Soft `chunk_type` boost alone is weak; **attribute match boost** must dominate |

**What dense is good at vs what it is not:**

- **Good:** scheme-prefixed short pipe facts (`Expense ratio`, `Minimum SIP`) once `scheme_id` is locked.
- **Not enough:** choosing the right *attribute* among same-scheme key_facts when the winning text is long prose; separating near-clone TERs across schemes; preferring Direct over Regular when both are present.

#### Retrieval strategy (work 2 implementation spec)

**Pipeline order (do not reorder):**

1. **Resolve scope before any vector search**
   - Detect `scheme_id` from catalog aliases (AMC-qualified). `shared` for ELSS; statements require a resolvable AMC (via scheme or explicit AMC token) then that AMC’s shared statement doc.
   - 0 schemes → return `[]` (upstream abstain). Multiple schemes (including HDFC+Kotak “multi cap”) → return `[]` (upstream refusal). Never search the full collection for scheme FAQs.
   - Detect FAQ `attribute` with the same label set as indexing (`expense_ratio`, `exit_load`, `min_sip`, `riskometer`, `benchmark`, …).
2. **Hard metadata filters on Chroma**
   - Always: `scheme_id = <resolved>` and `performance = false`.
   - Do **not** hard-filter Chroma on `attribute` (prose rows / bundles would be dropped before rerank can save them). Attribute is a **rerank** signal only.
3. **Dense query**
   - Embed query with BGE query prefix (documents stay unprefixed).
   - Fetch `candidate_k = 8` (measured: ICICI prose exit-load only enters at dense rank ~6; smaller `k` fails closed).
4. **Attribute-aware + Direct-plan rerank (required)**
   - Start from cosine similarity (`1 - distance`).
   - **Largest boost:** `chunk_type == key_fact` **and** `attribute` matches detected attribute. Boost must be large enough to overcome ~**0.04–0.05** dense gaps (prose exit-load case).
   - Medium boost: matching `attribute` on a non-key_fact, or `key_fact` without attribute match.
   - Smaller boost: `key_fact_bundle` that *mentions* the attribute label (fallback only — must not beat a matching atomic `key_fact`).
   - **Plan preference:** when the question implies Direct Growth (default product scope) and does not ask for Regular, lightly boost `plan == direct` / Direct pipe rows and lightly demote Regular-only expense rows so Direct wins the 0.003-class ties.
   - Light keyword overlap on attribute labels as tie-break only.
5. **Selection / abstain**
   - Keep top **4** after rerank for generation context (architecture §8.4).
   - For known-attribute FAQ questions, if no candidate has matching `attribute` (or a bundle containing that label) above a practical similarity floor (~**0.70** inside scheme key_facts), treat as retrieval miss → abstain upstream. (Indexed pipe/prose hits observed ~0.81–0.91 when present.)
   - Keep config `MIN_RETRIEVAL_SCORE` as a coarse floor (default 0.35).
   - Empty scheme scope or zero indexed chunks for that `scheme_id` (Liquid today) → `[]`.
6. **Never** return `performance: true` on the factual path.

**Anti-patterns (avoid):**

- Global dense search then “hope” the right scheme wins (Mid Cap vs Multi/Small Cap TER Δ≈0.016–0.03).
- Shrinking `candidate_k` below 8 after seeing pipe FAQs look “easy” (breaks prose exit-load).
- Hard-filtering Chroma on `attribute` (drops the prose chunk that dense ranked #6).
- Relying on lexical overlap alone.
- Treating `key_fact_bundle` as equal to atomic `key_fact` when the attribute is known.
- Citing Regular TER when the user asked Direct Growth.
- Raising model size to bge-large to fix cross-scheme or prose-attribute mix-ups.

3. Keep `eval/verify_embeddings.py` (and/or `python -m app.rag.retrieve --examples`) as the regression check that prints dense-only vs hybrid ranks for **one example per AMC**, plus the unindexed-Liquid abstain case:
   - Expense ratio — HDFC Mid Cap → Mid Cap Direct expense `key_fact` (**dense #1** expected)
   - Exit load — ICICI Prudential **Aggressive Hybrid** → Aggressive Hybrid exit-load `key_fact` (**dense may lose; hybrid must win**)
   - Minimum SIP — Kotak Contra → Contra min-SIP `key_fact` (**dense #1** expected)
   - Negative: ICICI Liquid exit load → empty retrieve (no vectors)
   - Distractor note: unfiltered Mid Cap expense must show Multi/Small Cap TERs in top-3 — proves scheme filter stays on
4. Index all existing `chunks.json` files in one pass after Phase 2 is complete for all three AMCs (work 1 done: 21 docs / 210 vectors in `mf_facts`).

### Exit gate

- Collection `mf_facts` exists and loads after process restart with embed model id recorded in the manifest (**210** vectors / 21 docs after work 1).
- Example questions for **each AMC** return at least one on-topic passage with an allowlisted `source_url`, preferably a matching **`key_fact`** chunk (HDFC Mid Cap expense; ICICI Aggressive Hybrid exit load via **hybrid** if dense loses; Kotak Contra min SIP).
- ICICI Liquid factual asks return empty retrieve (abstain later) until a factsheet is indexed.
- Queries never return `performance: true` chunks.
- Cross-scheme distractor check: a Mid Cap expense query must not surface Multi Cap / Small Cap / other-AMC TER key_facts when `scheme_id` filter is applied.
- Direct Growth expense questions prefer the Direct TER row over a near-tied Regular row.
- Out-of-corpus scheme names yield empty/below-threshold results (abstain later).
- Config documents that **bge-small** is default and **bge-large is out of scope**.

---

## Ask-pipeline contract (applies to Phases 4–7)

These rules follow architecture §8 and the **Phase 3 retrieve contract** (scheme filter + attribute/Direct rerank on `mf_facts`). Later phases must not reintroduce global search, hard-filter Chroma on `attribute`, shrink `candidate_k` below 8, or treat empty retrieval as “ask the model anyway.”

| Step | Behavior |
| --- | --- |
| PII / refusal / performance | Resolve **before** any Chroma call. No embeddings on these paths. |
| Scheme scope | **Reuse** `detect_retrieval_scheme_ids` / `detect_retrieval_amc` / `detect_attribute` from `app.rag.retrieve` — do not reimplement. 1 scheme → that id; ELSS → `shared`; statements → `shared` **only if AMC resolvable** else abstain (`[]`); 0 → abstain; 2+ → **refusal** (not abstain). |
| Attribute | Same labels as indexing/retrieval (`expense_ratio`, `exit_load`, `min_sip`, `riskometer`, `benchmark`, …). Pass into `retrieve(...)` as a **rerank** signal only — never as a Chroma `where` filter (prose key_facts that lose dense would be dropped). |
| Factual retrieve | Always hard-filtered: `scheme_id` + `performance=false` (+ `amc` for statement docs). Never search the full collection for scheme FAQs. Direct-plan preference stays inside retrieve rerank. |
| Incomplete index | e.g. `icici-liquid-direct-growth` has **0** vectors → retrieve `[]` → **abstain**. Incomplete ≠ reduced product scope. |
| Empty retrieve `[]` | Map to **`kind=abstain`** (template). Do **not** generate / call the chat model. |
| Citation passage | Prefer matching atomic **`key_fact`** with detected `attribute` (and **Direct** plan when the question is Direct Growth); else covering `key_fact_bundle`; else top passage. Citation URL/date come from that chosen chunk only — model never chooses them. |
| Performance questions | Template + official factsheet URL only. Do **not** retrieve (performance packs stay indexed but filtered off the factual path). |

---

## Phase 4 — Policy router and templates

**Goal.** Route questions before retrieval and bind the ask pipeline to the Phase 3 retrieve contract (architecture §8.1–§8.3, §8.7). Refusal, performance, abstain, and PII paths work without a chat model. **Do not fork scheme/statement resolution** — call the same helpers retrieve uses.

### Work

1. Implement / keep `app/policy/pii.py`:
   - Detect PAN, Aadhaar, OTP+code, email, Indian mobile, folio/account/demat labels
   - Return match boolean only; do not log the matched span
2. Implement / keep `app/policy/intent.py` with ordered rules (**before** retrieve):
   - Advice / recommendation phrasing → `refusal`
   - Multi-scheme / compare / versus / “which is better” → `refusal` (AMFI education link; not silent abstain)
   - Returns / CAGR / performance windows → `performance` (**no retrieve** — dense would happily return return grids if filters were off)
   - Known factual attributes or shared topics (ELSS, statements) → `factual`
   - Else → `abstain` when no in-scope scheme/topic
3. Scheme / attribute resolution for the factual path (**must match Phase 3**):
   - Import `detect_retrieval_scheme_ids`, `detect_retrieval_amc`, `detect_attribute` from `app.rag.retrieve` (single source of truth)
   - Multi-scheme / bare colliding aliases (e.g. “multi cap”) → **refusal** template; **do not call retrieve** (global dense would mix Mid Cap / Multi Cap TERs within Δ≈0.02)
   - `scheme_ids = detect_retrieval_scheme_ids(question)` then:
     - `[]` after a scheme-attribute or unresolved statement → **abstain** (covers Liquid and statement-without-AMC)
     - non-empty → `retrieve(question, scheme_ids=..., attribute=..., amc=detect_retrieval_amc(...) when statement)`
   - ELSS → `shared` + `attribute=elss_lock_in` (no AMC filter)
   - Statement with resolvable AMC → `shared` + hard `amc` filter inside retrieve; without AMC → abstain **without** Chroma
   - Outside-catalog / other-AMC brand → abstain (catalog already returns no scheme hits)
4. Implement / keep `app/policy/templates.py` with architecture §8.7 texts, citations from catalog shared docs / factsheet URLs, and dates from snapshot metadata when available.
5. Wire / keep `app/ask.py` pipeline:
   - `PII → intent → scheme/attribute resolve → (retrieve only if factual) → template or Phase 5`
   - Factual + retrieve `[]` → **abstain template** immediately (no LLM)
   - Factual + hits → structured result carrying **already-reranked** passages for Phase 5 (order is citation-ready; do not re-sort by raw cosine)
   - Log only `kind`, latency, optional `scheme_id` / `attribute` / `amc` — never the raw question or chunk text
6. Seed / extend `eval/golden.yaml` with refusal, performance, multi-scheme, ambiguous alias, out-of-corpus, PII, **statement-without-AMC → abstain**, and **retrieval-miss → abstain** (incl. ICICI Liquid exit load). Factual expected values filled in Phase 5.

### Exit gate

- “Should I invest in HDFC Mid Cap Fund?” → `kind=refusal`, AMFI education URL, **no retrieval call**.
- “Which is better, ICICI Liquid or Kotak Corporate Bond?” → `kind=refusal`, **no retrieval call**.
- “Compare HDFC Mid Cap and Kotak Multi Cap” → `kind=refusal`.
- Bare “multi cap” (ambiguous) → `kind=refusal`.
- “What is the 3-year return of HDFC Mid Cap?” → `kind=performance`, factsheet URL, no return % in text, **no retrieval call**.
- Question containing a PAN → `kind=pii`, SEBI education URL, **no retrieval call**.
- Outside-catalog scheme → `kind=abstain`.
- “How do I download my statement?” (no AMC) → `kind=abstain`, **no retrieval call**.
- Factual question whose retrieve returns `[]` (e.g. ICICI Liquid exit load today) → `kind=abstain`.

---

## Phase 5 — Grounded generation and output validator

**Goal.** Produce factual answers only from Phase 3 passages (already scheme-filtered + attribute/Direct-reranked), with application-attached citation and date (architecture §8.5–§8.6).

### Work

1. Implement / keep `app/rag/prompts.py`:
   - System: use only supplied passages; 1–3 sentences; no URLs/footer; no advice/performance; fixed abstain sentence when unsupported
   - User: question, scheme name, ordered passages; **omit passage URLs** (app attaches citation)
   - Instruct the model to prefer figures from atomic **Direct** key-fact lines (`Attribute | Direct | value`) when present; ignore Regular rows unless asked; ignore return % even if a noisy prose key_fact still contains digits
2. Implement / keep `app/rag/generate.py`:
   - Call OpenAI-compatible chat API at temperature `0` (default model via config; Groq `openai/gpt-oss-120b` as architecture default)
   - One retry with validator reason if needed
   - Fallback when credentials missing: **passage-trim** — prefer the chosen atomic Direct `key_fact` text; do not trim a random section pack or Regular TER over a matching Direct key_fact
3. Implement / keep `app/policy/validator.py`:
   - Sentence count 1–3; no `http` / `www.` in prose
   - Ban advice/performance phrases from architecture §8.6
   - Every number in the answer appears in the **citation passage** (blocks inventing a Multi Cap TER after a Mid Cap ask)
   - Citation host allowlisted; URL equals that chunk’s `source_url` (correct scheme / AMC)
   - `last_updated` equals that chunk’s `as_of` or `fetched_at`
4. Complete the ask pipeline factual branch (consumes Phase 3 retrieve output as-is):
   - `retrieve` → if empty → abstain template (Liquid / miss / below attribute floor)
   - **Select citation chunk:** first passage with `chunk_type=key_fact` + matching `attribute` + **Direct plan** when the question prefers Direct; else any matching atomic `key_fact`; else covering bundle; else top passage
   - Generate from the returned passages (**citation chunk first** in the prompt; keep retrieve’s rerank order for the rest)
   - Validate → attach citation/date from the citation chunk only
   - Validation fail twice → abstain template
   - Never call the chat model when retrieve returned `[]`
5. Fill factual rows in `eval/golden.yaml` from **indexed** key_fact values (≥1 factual case per AMC), aligned with retrieve anchors:
   - HDFC Mid Cap expense → Direct `0.73%`-class TER + HDFC host
   - ICICI Prudential **Aggressive Hybrid** exit load → prose exit-load key_fact + ICICI host (not Liquid)
   - Kotak Contra min SIP → `₹ 100` + Kotak host
   - ICICI Aggressive Hybrid expense → **Direct** `0.79%` (must not cite Regular `1.24%`)
   - ELSS lock-in; **per-AMC** statement download; Liquid / empty-retrieve → abstain

### Exit gate

- Mid Cap expense-ratio answer is ≤3 sentences, includes **Direct** TER from the key_fact passage, exactly one allowlisted citation, valid footer date.
- Citation URL is that scheme’s allowlisted source (not Multi Cap / Small Cap / other-AMC TER — embedding distractors stay filtered upstream).
- ICICI Aggressive Hybrid exit-load answer cites the exit-load key_fact (hybrid retrieve), not benchmark/expense siblings that beat it on dense cosine.
- ICICI Direct Growth expense answer cites Direct `0.79%`, not Regular `1.24%`.
- One factual ask per AMC cites that AMC’s allowlisted host only.
- Validator rejects invented percentages and prose URLs.
- Missing API key still returns a cited factual answer via Direct key_fact passage-trim fallback.
- Performance path still never quotes return numbers and still skips retrieve.
- ICICI Liquid factual ask → abstain (empty retrieve), no model call.

---

## Phase 6 — API and minimal UI

**Goal.** Expose the full ask path over HTTP and ship the disclaimer-first single page (architecture §9–§10). Example buttons must hit **indexed** key_facts so the demo does not abstain.

### Work

1. Finalize `POST /api/ask` in `app/main.py`:
   - Body: `{ "question": "<text>" }` only
   - Response: `kind`, `sentences`, `citation`, `last_updated`, `disclaimer`
   - Handler calls the shared ask pipeline (same function Phase 7 will eval) — no separate retrieve path
2. Logging policy: log `kind`, latency, optional `scheme_id` / `attribute` / `amc` — never the raw question; never retrieved chunk text; never embeddings.
3. Build / update `app/ui/index.html` served at `/`:
   - Welcome naming **HDFC, ICICI Prudential, and Kotak** and the **14 Direct Growth schemes** (compact roster, not a comparison grid)
   - Persistent disclaimer: **Facts-only. No investment advice.**
   - Three example question buttons — **one per AMC**, matching Phase 3/5 anchors (Liquid is **not** an example until a factsheet is indexed):
     1. What is the expense ratio of HDFC Mid Cap Fund Direct Growth?
     2. What is the exit load of ICICI Prudential **Aggressive Hybrid** Fund Direct Growth?
     3. What is the minimum SIP amount for Kotak Contra Fund Direct Growth?
   - Question box + submit
   - Render sentences, `Source: <link>`, and `Last updated from sources: <date>`
4. Keep the page free of chat history, retrieved-chunk debug panels, analytics, accounts, and tracking cookies.
5. Confirm reload clears the answer (in-memory only).

### Exit gate

- Browser load shows welcome (three AMCs / 14 schemes), disclaimer, and three **indexed** examples before any ask.
- Each example returns a contract-compliant factual answer grounded in the matching Direct/`key_fact` (HDFC expense, ICICI Aggressive Hybrid exit load, Kotak Contra min SIP).
- Advisory / cross-AMC compare typed manually returns the refusal template with one education link (**no retrieve**).
- Typing an ICICI Liquid FAQ returns abstain until indexed (acceptable; not a UI button).
- Network tab shows only the ask request; no identity fields in the payload.

---

## Phase 7 — Evaluation suite and README

**Goal.** Make regressions automatic and leave an operator-ready README (architecture §12, §14). Eval must lock the Phase 3 embedding lessons (hard `scheme_id` filter, attribute/Direct rerank, Liquid abstain).

### Work

1. Complete `eval/golden.yaml` for architecture §12 **plus retrieval-contract cases**:
   - Factual attributes with expected figures and expected `scheme_id` / AMC host — **≥1 factual case per AMC** using indexed values:
     - HDFC Mid Cap expense (Direct TER)
     - ICICI Aggressive Hybrid exit load (prose key_fact; hybrid path)
     - Kotak Contra min SIP
     - Optional: ICICI expense asserts **Direct** not Regular
   - ELSS lock-in → three years, AMFI/SEBI citation, `shared` scope
   - Statement download → each AMC’s investor-services citation when AMC is named; **no AMC → abstain**
   - Refusal, performance, multi-scheme, **cross-AMC compare**, ambiguous `multi cap`, out-of-corpus, PII
   - Retrieval miss / empty retrieve → `abstain` (**ICICI Liquid** exit load; unknown scheme)
   - Assert refusal/performance/PII/statement-without-AMC do **not** require a Chroma hit (policy short-circuit)
   - Fail on **wrong-scheme** or **wrong-AMC** citation (catches missing `scheme_id` filter)
2. Implement / keep `eval/run_eval.py` calling the same ask function the API uses (not HTTP-only).
3. Fail the suite if any case violates kind, citation host, sentence limit, forbidden content, wrong-scheme / wrong-AMC citation, or Regular TER on a Direct Growth expense ask.
4. Keep `eval/verify_embeddings.py` as a complementary retrieval regression:
   - Dense-only vs hybrid ranks (ICICI exit load: dense may lose, hybrid must win)
   - Cross-scheme / within-AMC TER distractor report (Mid Cap vs Multi/Small Cap)
   - Direct vs Regular near-tie; Liquid empty retrieve
   - Mention in README troubleshooting: if factual answers cite the wrong fund, re-run `verify_embeddings` before touching the LLM
5. Write / update `README.md`:
   - Setup (venv, deps, `.env`, `python -m app.ingest index`, run server)
   - Selected **AMCs and all 14 schemes**; note Liquid (and any future thin docs) abstain until chunked
   - Short RAG summary: offline ingest → Chroma **`mf_facts`** → **scheme-filtered bge-small retrieve + attribute/Direct rerank** (`candidate_k≥8`) → grounded answer
   - Note hard `scheme_id` + `performance=false` filters; attribute is rerank-only; **bge-large out of scope**
   - Known limitations from architecture §14 + embedding research (near-clone TERs; prose key_facts need hybrid)
   - Disclaimer snippet: **Facts-only. No investment advice.**
6. Optional: script shortcut for `ingest` → `verify_embeddings` → `run_eval` → `serve`.

### Success criteria (architecture §12)

- Accurate retrieval across all three AMCs for **indexed** in-scope schemes
- Strict facts-only responses
- Valid allowlisted citations (correct scheme / AMC / Direct plan when asked)
- Proper refusal of advisory, comparative, and ambiguous multi-scheme queries
- Clean minimal UI that names all three AMCs and demos only indexed FAQs

### Exit gate

- `python eval/run_eval.py` passes all golden cases (including per-AMC factual rows + Liquid abstain + statement-without-AMC).
- `python eval/verify_embeddings.py` still passes (or is documented as a required manual/CI check).
- README alone is enough for a new developer to ingest, verify embeddings, and run the UI.
- No Groww pages in the index; no query logs containing PII fixtures.

---

## Cross-phase checklist

Use this after Phase 7, and again before any demo.

| Requirement | Where enforced |
| --- | --- |
| Official sources only | Catalog allowlist + fetch reject |
| Exactly one citation | App attaches URL from chosen chunk; validator blocks prose links |
| Citation chunk preference | Matching Direct atomic `key_fact` → any matching key_fact → bundle → section pack |
| ≤3 sentences | Validator + templates |
| Footer date | Chosen chunk `as_of` / `fetched_at` |
| No investment advice | Intent refusal before retrieval |
| No return calculations | Performance template; no retrieve; `performance` chunks filtered |
| No cross-scheme dense mix-up | Hard `scheme_id` filter before Chroma query (Δ≈0.016 Mid vs Multi Cap TER) |
| Prose FAQ attrs still win | Attribute rerank (+ Direct preference); `candidate_k≥8`; no Chroma attribute hard-filter |
| Direct Growth ≠ Regular TER | Retrieve plan preference + citation selection + golden assert |
| Empty retrieve → no LLM guess | Ask pipeline maps `[]` to abstain (incl. Liquid / statement sans AMC) |
| No PII collection | PII screen first; single `question` field; no query store |
| Minimal UI + disclaimer | Phase 6 page chrome; examples = indexed anchors only |
| Ambiguous multi-scheme alias | Detect all matches → refusal |
| bge-small default | Config / manifest; bge-large out of scope |

## Suggested timeline

| Phase | Relative effort |
| --- | --- |
| 0 Skeleton | Small |
| 1 Catalog | Large (URL research × 14 schemes / 3 AMCs) |
| 2 Fetch/parse/chunk | Large (table fidelity; per-AMC HTML/PDF quirks) |
| 3 Index/retrieve | Medium–large (cross-scheme distractors; prose rerank) — **done for v1 corpus** |
| 4 Policy/templates | Medium (bind to retrieve helpers; statement AMC) |
| 5 Generate/validate | Large (citation = Direct key_fact; number-in-passage) |
| 6 API/UI | Small–medium (swap Liquid example → Aggressive Hybrid) |
| 7 Eval/README | Medium (`verify_embeddings` + golden contract cases) |

Phases 2 and 5 carry the most risk (table fidelity; number-in-passage validator). Phase 4 must stay tightly coupled to the Phase 3 retrieve contract so multi-scheme refusals, statement-without-AMC, and empty-retrieve abstains are not reimplemented incorrectly. Do not “fix” wrong-fund citations by changing the embedder — fix filters / rerank / citation selection.

## Explicit non-goals for this plan

Aligned with architecture §3 Out of scope:

- Schemes, plans, or AMCs outside the 14 named Direct Growth schemes (including Regular / IDCW variants as answer targets)
- Query-time web scraping
- Chat history, user accounts, analytics, or retrieved-chunk debug panels
- Multi-citation answers or fund / AMC comparisons
- Live query-time NAV tickers (published AMFI/AMC NAV from offline ingest is in scope)
- Answers grounded in Groww or other aggregator / blog content
- Global / unfiltered dense search for scheme FAQs
- Hard-filtering Chroma on `attribute` (drops dense-losing prose key_facts before rerank)
- Shrinking `candidate_k` below 8 after pipe FAQs look “easy”
- Upgrading to bge-large to “fix” cross-scheme, Direct/Regular, or prose-attribute confusion
- UI / golden examples that assume ICICI Liquid is indexed before a factsheet exists

## Build sequencing note

If an earlier HDFC-only baseline already exists in the repo, complete the remaining AMC work **inside the same phases** before treating the product as architecture-complete:

1. **Phase 1** — allowlist ICICI/Kotak hosts; all 9 remaining scheme catalog entries + per-AMC statement docs; AMC-safe aliases.
2. **Phase 2** — fetch/parse/chunk ICICI + Kotak; inspect one doc per AMC.
3. **Phase 3** — re-index into `mf_facts` (210 vectors); scheme-filtered bge-small + attribute/Direct rerank; `verify_embeddings` per-AMC + Liquid abstain + distractors. **Complete for current corpus.**
4. **Phases 4–5** — ask path must call retrieve helpers (not fork resolution); statement routing by AMC; citation prefers Direct key_fact; golden factual rows for ICICI Aggressive Hybrid / Kotak; wrong-scheme / Regular-TER failures; Liquid → abstain.
5. **Phases 6–7** — UI welcome + one **indexed** example per AMC (Aggressive Hybrid, not Liquid); README lists all 14 schemes and documents hard filters / bge-large out of scope.
