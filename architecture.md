# Architecture — Facts-Only Mutual Fund FAQ Assistant

This document defines how to build the lightweight RAG assistant described in `problemStatement.md`. It fixes the corpus boundary, the request path, and the response contract so implementation stays factual, cited, and free of investment advice.

Evidence is **Groww-only**: the 14 scheme URLs in `problemStatement.md` are fetched and indexed. AMC, AMFI, and SEBI pages are out of corpus. The system prioritizes accuracy over intelligence: prefer abstaining when indexed Groww pages do not support a fact.

## 1. Purpose

The assistant answers objective, verifiable questions about a fixed set of **14 Direct Growth** mutual fund schemes across **HDFC, ICICI Prudential, and Kotak**. It retrieves passages from a curated corpus of those **14 Groww scheme pages** and answers only from those passages.

Every displayed factual answer has three parts:

1. At most three sentences of factual prose, with no URL inside the prose.
2. Exactly one source link, attached by the application.
3. A footer: `Last updated from sources: <date>`.

The model never chooses the URL or the date. Both come from corpus metadata for the passage that supports the answer.

### Target users

- Retail investors seeking published scheme facts (not recommendations)
- Customer support and content teams handling repetitive mutual fund FAQs

### Response contract

| Rule | Requirement |
| --- | --- |
| Length | At most 3 sentences |
| Citation | Exactly one source link (application-attached) |
| Footer | `Last updated from sources: <date>` |
| Advice | Refuse; do not recommend, compare, or calculate returns |
| Performance | Link to that scheme’s Groww page only (no return % in the answer text) |
| Scope | Only the 14 Direct Growth schemes below |
| PII | Never collect PAN, Aadhaar, account numbers, OTPs, email, or phone |
| Sources | Allowlisted `groww.in` hosts only |

## 2. Decisions

| Decision | Choice | Why |
| --- | --- | --- |
| AMCs | HDFC, ICICI Prudential, and Kotak | `problemStatement.md` requires all three AMC scheme sets — 14 Direct Growth schemes total. |
| Scheme list | The 14 schemes named via Groww URLs | Each Groww URL is both product identity and evidence. |
| Evidence | `groww.in` / `www.groww.in` only | Matches the Groww-only corpus decision (option B). |
| AMC / AMFI / SEBI | Excluded from fetch and index | Outside the source allowlist; statements / ELSS abstain. |
| Cross-AMC / cross-scheme compare | Refused | One citation cannot support a comparison; advice-shaped questions stay on the refusal template. Ambiguous multi-scheme matches (e.g. bare “multi cap”) also refuse. |
| Answer time | Retrieve from a prebuilt index | Query-time scraping is harder to audit and makes the “last updated” date unstable. |
| Advice and performance | Deterministic templates | A fixed template cannot recommend a fund or compute a return. |
| Citation | Application-attached, one URL | Stops the model from inventing or stacking links. |
| Embeddings | Local `BAAI/bge-small-en-v1.5` | Short FAQ chunks need retrieval-tuned ranking; hard `scheme_id` filter + `key_fact` boost matter more than a larger embedder. |
| Generation | OpenAI-compatible chat model (Groq `openai/gpt-oss-120b` by default), temperature 0 | Swappable via config. Factual answers still pass an output validator. Keep prompts tiny for TPM/TPD limits. |
| App shape | One FastAPI process and one HTML page | Matches the minimal UI and keeps policy enforcement on the server. |
| Query storage | None | The assistant must not collect or store identity or account data. No chat history, accounts, or analytics. |

## 3. Scope boundary

### In the corpus

Fourteen **Direct – Growth** plans across three AMCs. Each Groww URL is the fetchable evidence document; catalog `scheme_id` values are the internal keys used for filtering.

#### HDFC Mutual Fund (5)

| Scheme | Catalog `scheme_id` | Groww reference |
| --- | --- | --- |
| HDFC Mid Cap Fund — Direct Growth | `hdfc-mid-cap-direct-growth` | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |
| HDFC Small Cap Fund — Direct Growth | `hdfc-small-cap-direct-growth` | https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth |
| HDFC Large Cap Fund — Direct Growth | `hdfc-large-cap-direct-growth` | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| HDFC Silver ETF Fund of Fund — Direct Growth | `hdfc-silver-etf-fof-direct-growth` | https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth |
| HDFC Multi Cap Fund — Direct Growth | `hdfc-multi-cap-direct-growth` | https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth |

#### ICICI Prudential Mutual Fund (4)

| Scheme | Catalog `scheme_id` | Groww reference |
| --- | --- | --- |
| ICICI Prudential Equity Income Fund — Direct Growth | `icici-equity-income-direct-growth` | https://groww.in/mutual-funds/icici-prudential-equity-i-come-fund-direct-growth |
| ICICI Prudential Liquid Fund — Direct Growth | `icici-liquid-direct-growth` | https://groww.in/mutual-funds/icici-prudential-liquid-fund-direct-plan-growth |
| ICICI Prudential Aggressive Hybrid Fund — Direct Growth | `icici-aggressive-hybrid-direct-growth` | https://groww.in/mutual-funds/icici-prudential-aggressive-hybrid-fund-direct-growth |
| ICICI Prudential Retirement Fund — Pure Equity Plan — Direct Growth | `icici-retirement-pure-equity-direct-growth` | https://groww.in/mutual-funds/icici-prudential-retirement-fund-pure-equity-plan-direct-growth |

#### Kotak Mahindra Mutual Fund (5)

| Scheme | Catalog `scheme_id` | Groww reference |
| --- | --- | --- |
| Kotak Contra Fund — Direct Growth | `kotak-contra-direct-growth` | https://groww.in/mutual-funds/kotak-contra-fund-direct-growth |
| Kotak Corporate Bond Fund — Direct Growth | `kotak-corporate-bond-direct-growth` | https://groww.in/mutual-funds/kotak-corporate-bond-fund-direct-growth |
| Kotak Floater / Floating Interest Rates Fund — Direct Growth | `kotak-floater-short-term-direct-growth` | https://groww.in/mutual-funds/kotak-floater-short-term-direct-growth |
| Kotak Multi Cap Fund — Direct Growth | `kotak-multi-cap-direct-growth` | https://groww.in/mutual-funds/kotak-multi-cap-fund-direct-growth |
| Kotak Pioneer Fund — Direct Growth | `kotak-pioneer-direct-growth` | https://groww.in/mutual-funds/kotak-pioneer-fund-direct-growth |

Plan and option are part of identity. Expense ratio and exit load for Direct Growth must not be mixed with Regular or IDCW figures from the same document. Cross-AMC names that collide on short tokens (for example “multi cap”) must resolve via AMC-qualified aliases; ambiguous multi-matches refuse.

Shared AMFI / SEBI / AMC investor-services pages are **not** indexed. ELSS lock-in and statement / capital-gains questions **abstain**. Refusal / PII templates cite one of the 14 Groww URLs (shared `refusal_citation` / `pii_citation` entry on allowlisted Groww).

### Factual query types (in scope)

- Expense ratio of a scheme
- Exit load details
- Minimum SIP amount
- Published NAV (when stated on the Groww page)
- Riskometer classification
- Benchmark index

Answers must stay within a single scheme. Cross-scheme and cross-AMC comparisons are refused. ELSS lock-in and statement download abstain (not in corpus).

### Out of scope

- Investment advice, opinions, or fund / AMC recommendations
- Performance comparisons and return calculations (performance questions get a Groww page link only)
- Answers grounded in AMC / AMFI / SEBI pages or non-Groww aggregators
- ELSS lock-in and statement / capital-gains download flows
- Schemes, plans, or AMCs outside the 14 Direct Growth schemes named above (including Regular / IDCW variants)
- Collection or storage of personal or account identifiers
- Chat history, user accounts, analytics, or retrieved-chunk debug panels

## 4. System context

```mermaid
flowchart LR
    user[User]
    ui[Single page UI]
    api[FastAPI ask API]
    policy[Policy router]
    index[(Chroma index)]
    llm[Chat model]
    catalog[Scheme catalog]

    user --> ui --> api --> policy
    policy -->|factual question| index
    policy -->|factual question| llm
    policy -->|refusal, performance, PII, abstain| ui
    index --> llm
    catalog --> policy
    llm --> api --> ui
```

Ingestion is a separate offline command. The running app only reads the index and the catalog.

```mermaid
flowchart LR
    manifest[Scheme catalog and allowlist]
    fetch[Allowlisted fetcher]
    raw[Raw snapshots]
    parse[HTML and PDF parser]
    chunk[Section chunker]
    embed[Local embedder]
    store[(Chroma plus chunk metadata)]

    manifest --> fetch --> raw --> parse --> chunk --> embed --> store
```

RAG approach: **offline ingest → vector index → scheme-filtered retrieve → grounded answer**.

## 5. Repository layout

```text
app/
  main.py                 # FastAPI app and /api/ask
  config.py               # paths, model name, thresholds
  catalog.py              # load schemes, factsheet URLs, allowlist
  policy/
    pii.py                # detect and drop sensitive tokens
    intent.py             # route the question before retrieval
    templates.py          # refusal, performance, abstain, PII text
    validator.py          # enforce the response contract
  rag/
    retrieve.py           # embed, filter, rank
    generate.py           # grounded generation
    prompts.py            # system and user prompt
  ingest/
    fetch.py              # download allowlisted URLs only
    parse.py              # HTML, PDF, and tables
    chunk.py              # section chunks with metadata
    index.py              # embed and write Chroma
  ui/
    index.html            # welcome, examples, disclaimer, answer
corpus/
  scheme_catalog.yaml     # human-curated official URLs
  source_allowlist.yaml   # hosts the fetcher may touch
  raw/                    # fetched HTML and PDF, gitignored
data/
  chroma/                 # local vector index, gitignored
eval/
  golden.yaml             # factual, refusal, performance, PII cases
  run_eval.py
```

`README.md` stays the operator document: setup, the selected AMCs and all 14 schemes, a short architecture summary (offline ingest → vector index → scheme-filtered retrieve → grounded answer), and known limitations. This file is the design source.

## 6. Corpus catalog

`corpus/scheme_catalog.yaml` is curated by hand. The fetcher may download a URL only when that URL is listed in the catalog and its host is on the allowlist.

**Evidence hosts (allowlist):** `groww.in`, `www.groww.in` only.

Each scheme entry contains:

```yaml
scheme_id: hdfc-mid-cap-direct-growth
scheme_name: HDFC Mid Cap Fund
plan: direct
option: growth
amc: hdfc   # hdfc | icici | kotak
reference_url: https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth
documents:
  - doc_id: hdfc-mid-cap-groww
    doc_type: scheme_page
    url: https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth
    use_for: [product_facts, expense_ratio, exit_load, min_sip, riskometer, benchmark, min_investment, nav]
```

`reference_url` matches the fetchable Groww document URL.

Aliases must be AMC-safe: prefer full names and AMC-qualified short forms (`hdfc multi cap`, `kotak multi cap`). Bare tokens that match more than one scheme (for example bare `multi cap`) must yield multiple detections → refusal upstream.

Shared documents are limited to Groww URLs used for refusal / PII citations (`scheme_id: shared`). No AMFI/SEBI/AMC statement docs.

### Source precedence

When several passages mention the same fact, keep the passage from the highest-precedence document.

| Fact | Document to cite |
| --- | --- |
| Expense ratio, benchmark, riskometer, minimum SIP, NAV, exit load | That scheme’s Groww page |
| Advisory refusal / PII | Shared Groww refusal / PII citation URL |
| Performance question | That scheme’s Groww URL only, with no performance figures copied into the answer |

Factsheet numbers for returns, CAGR, or rank are parsed into chunks that are marked `performance: true`. Those chunks are excluded from the generation context. They exist so the catalog can point at the factsheet, and so a performance question cannot accidentally quote them.

### Snapshot metadata

Every fetched file records:

| Field | Meaning |
| --- | --- |
| `source_url` | Page or PDF that was downloaded |
| `fetched_at` | UTC date of the fetch, `YYYY-MM-DD` |
| `content_hash` | SHA-256 of the bytes |
| `as_of` | Date printed on the document, when the parser finds one |
| `http_status` | Response status; non-200 responses are not indexed |

`last_updated` for an answer is `as_of` when the document states one, otherwise `fetched_at`.

## 7. Ingestion

Run ingestion explicitly. A query does not refresh the web.

1. Load the catalog and reject any document URL whose host is not allowlisted. Reject any URL on `groww.in`.
2. Download each URL. Save the bytes under `corpus/raw/<doc_id>/`.
3. Parse HTML into title, headings, paragraphs, and tables. Parse PDF pages the same way. Keep table rows as text such as `Expense ratio | Direct | 0.78%` so the figure stays tied to the Direct plan.
4. Drop boilerplate: navigation, cookie banners, disclaimers that repeat on every page, and share buttons.
5. Chunk by heading. Target 400–800 tokens, with 80 tokens of overlap. Never split a table row across chunks. If a section is longer than 800 tokens, split on paragraph boundaries.
6. Attach metadata to every chunk: `chunk_id`, `doc_id`, `doc_type`, `scheme_id`, `scheme_name`, `plan`, `option`, `section`, `source_url`, `as_of`, `fetched_at`, `performance`.
7. Embed chunk text with `BAAI/bge-small-en-v1.5` (same model as query time) and upsert into a persistent Chroma collection named `mf_facts`.
8. Write a manifest of doc ids, hashes, and dates. Re-running ingestion replaces a document when its hash changes and leaves unchanged documents in place.

Failed fetches are reported and skipped. The index must not contain an empty placeholder that the model could treat as a fact.

## 8. Request path

`POST /api/ask` accepts `{ "question": "<text>" }` and returns:

```json
{
  "kind": "factual",
  "sentences": ["...", "..."],
  "citation": "https://www.hdfcfund.com/...",
  "last_updated": "2026-11-30",
  "disclaimer": "Facts-only. No investment advice."
}
```

`kind` is one of `factual`, `refusal`, `performance`, `abstain`, `pii`. The UI prints `sentences`, then `Source: <citation>`, then the footer. The disclaimer is always visible in the page chrome, independent of the answer.

```mermaid
flowchart TD
    q[Incoming question] --> pii{PII pattern?}
    pii -->|yes| piiResp[PII template]
    pii -->|no| intent{Intent}
    intent -->|advice or comparison| refusal[Refusal template]
    intent -->|returns or performance| perf[Factsheet template]
    intent -->|factual| retrieve[Retrieve with scheme filter]
    retrieve --> enough{Supporting passage?}
    enough -->|no| abstain[Abstain template]
    enough -->|yes| generate[Grounded generation]
    generate --> validate{Contract valid?}
    validate -->|yes| answer[Attach citation and date]
    validate -->|no| retry[Regenerate once]
    retry --> validate2{Contract valid?}
    validate2 -->|yes| answer
    validate2 -->|no| abstain
```

The server does not write the question or the answer to disk or to a database.

### 8.1 PII screen

Run this before intent classification, retrieval, and the chat model. If the question matches any of the following, return the PII template and stop:

- PAN pattern: five letters, four digits, one letter
- Aadhaar: twelve digits, with or without spaces
- OTP phrasing plus a 4–8 digit code
- Email address
- Indian mobile numbers
- Strings labeled as account, folio, or demat numbers

The matched span is not logged. The educational citation on this response is the SEBI investor-education URL, because the reply is about safe use of the assistant rather than a scheme fact.

### 8.2 Intent router

The router is rule-based and runs before retrieval. Order matters.

| Route | Triggers | Result |
| --- | --- | --- |
| `refusal` | should I, recommend, suggest, which is better, which fund, compare, versus, vs, safer, worth buying, good time | Refusal template and the AMFI education URL |
| `performance` | return, returns, CAGR, XIRR, performance, profit, gain over, how much will I, 1-year, 3-year, 5-year, since inception | Factsheet template for the named scheme |
| `factual` | expense ratio, exit load, SIP, minimum, lock-in, riskometer, benchmark, statement, capital gains, and other scheme facts | Retrieval |
| `abstain` | factual shape, but no catalog scheme and not the shared ELSS or statement topic | Abstain template and the AMFI education URL |

A question can contain a scheme name and still be a refusal. “Should I invest in HDFC Mid Cap Fund?” does not retrieve the factsheet.

Comparison of two expense ratios is a refusal. The contract allows one citation, and a comparison invites a recommendation. The refusal tells the user the assistant can answer one scheme fact at a time.

Example refusal triggers from the brief: “Should I invest in this fund?”, “Which fund is better?”, “Compare HDFC Mid Cap and Kotak Multi Cap”, and ambiguous questions that match more than one in-scope scheme.

### 8.3 Scheme detection

Match the question against catalog aliases: full name, AMC-qualified short name, and carefully chosen id tokens. With three AMCs, **AMC is not implicit**—prefer aliases that include the AMC (`hdfc mid cap`, `icici liquid`, `kotak contra`). Short bare tokens are allowed only when unique in the catalog; tokens that hit more than one scheme (for example bare `multi cap`) count as several schemes.

| Match | Behavior |
| --- | --- |
| One scheme | Filter retrieval to that `scheme_id`. Include `shared` only for ELSS; for statements prefer that scheme’s AMC investor-services doc |
| No scheme, ELSS category question | Search `shared` ELSS documents only |
| No scheme, statement question without AMC | Abstain (do not guess which AMC’s process) |
| Several schemes (including cross-AMC) | Refusal, with the AMFI education link |
| Scheme outside the catalog | Abstain. Do not answer from memory |

### 8.4 Retrieval

1. Embed the question with the same `BAAI/bge-small-en-v1.5` model used at ingest.
2. Query Chroma with `k = 6`, filtered by `scheme_id` and `performance = false`.
3. Apply a minimum distance threshold. If nothing clears it, abstain.
4. Keep the top four passages.
5. If a fact type is known from the router (for example expense ratio), prefer chunks whose `doc_type` matches the precedence table. Use the passage text as the generation context, and use that passage’s `source_url` as the only eligible citation.

Hybrid keyword overlap is a tie-break for short facts. A passage that contains both the scheme name and the attribute label (“expense ratio”, “exit load”) outranks a semantically similar passage that does not.

### 8.5 Generation

The system prompt requires the model to:

- Use only the supplied passages.
- Produce one to three sentences.
- Omit URLs, markdown links, and the footer.
- Omit advice, comparisons, predictions, and any performance number.
- Say when the passages do not contain the fact, using a fixed abstain sentence the validator recognizes.

User prompt contents: the question, the scheme name, and the passages with section titles. Passage URLs are withheld from the model so it cannot emit a second link. The application already knows the citation.

Generation settings: temperature `0`, small max tokens, one retry if validation fails. The retry adds the validator’s reason (“four sentences”, “advice wording”, “number that is not in the passages”).

### 8.6 Output validator

A factual answer is accepted only when all of the following hold:

- One, two, or three sentences. A sentence ends at `.`, `?`, or `!`.
- The prose contains no `http` and no `www.`.
- None of these phrases appear: “you should”, “I recommend”, “consider investing”, “better fund”, “expected return”, “you could earn”, “outperform”.
- Every number in the prose appears in the selected passage. This blocks invented expense ratios and computed returns.
- The citation host is allowlisted, and the citation equals the selected chunk’s `source_url`.
- `last_updated` equals that chunk’s `as_of` or `fetched_at`.

Failure on the second attempt becomes an abstain response. The user sees a source link to the official scheme page and no guessed fact.

### 8.7 Templates

Templates are complete responses. They already satisfy the sentence limit. Refusal responses are polite, reinforce the facts-only limitation (one scheme, one fact), and provide a relevant educational link.

**Refusal**

> This assistant shares published scheme facts only and does not suggest what to buy or which scheme is better. You can ask about a single fact such as expense ratio, exit load, or minimum SIP.

Citation: AMFI investor-education page. Date: that page’s `as_of` or `fetched_at`.

**Performance**

> This assistant does not calculate or compare returns. Published performance for {scheme} is on the official factsheet linked below.

Citation: that scheme’s factsheet URL. If the catalog has no factsheet yet, use the official scheme page.

**Abstain**

> The official documents indexed for this assistant do not state that fact. The scheme’s official page is linked below.

**PII**

> Please do not share PAN, Aadhaar, account numbers, OTPs, email addresses, or phone numbers here. This assistant only answers general questions about published scheme facts.

Citation: SEBI investor-education page.

## 9. User interface

One page, served by FastAPI at `/`.

Visible on load:

- Welcome text naming **HDFC, ICICI Prudential, and Kotak** and that answers cover the **14 Direct Growth schemes** from official documents only.
- The disclaimer **Facts-only. No investment advice.**, placed above the input so it stays on screen.
- Three example questions — ideally one per AMC once those schemes are indexed (fill the input when chosen), for example:
  1. What is the expense ratio of HDFC Mid Cap Fund Direct Growth?
  2. What is the exit load of ICICI Prudential Liquid Fund Direct Growth?
  3. What is the minimum SIP amount for Kotak Contra Fund Direct Growth?
- A quiet scheme roster (inline list or compact wrap — not a comparison card grid).
- A text box and a submit button.

After submit, the page shows the sentences, one source link, and the footer. It does not show retrieved chunks, model names, or a chat history sidebar. Reloading the page clears the answer. There is no account, cookie identifier, or analytics call.

## 10. Privacy

- The API schema has a single field, `question`. There is no name, email, phone, or folio field.
- The PII screen runs first and does not forward a matched question to the model or the vector store.
- Server logs, if enabled, record `kind`, latency, and scheme id. They do not record the raw question.
- The browser keeps the current answer in memory only.
- Ingestion stores public documents only.

Do not collect, store, or process: PAN, Aadhaar, account numbers, OTPs, email addresses, or phone numbers.

## 11. Configuration

`.env.example` exposes:

| Variable | Role |
| --- | --- |
| `CHAT_MODEL` | OpenAI-compatible model id |
| `OPENAI_BASE_URL` | Default official API; can point at a compatible gateway |
| `OPENAI_API_KEY` | Generation only. Embeddings stay local |
| `CHROMA_PATH` | Default `data/chroma` |
| `MIN_RETRIEVAL_SCORE` | Abstain threshold, tuned with the golden set |

Missing chat credentials do not block ingestion or retrieval. In that mode the factual path returns the selected passage trimmed to three sentences after the same validator, still with the application-attached citation. Refusal, performance, and PII paths do not need the model at all.

## 12. Evaluation

`eval/golden.yaml` holds labeled questions. `run_eval.py` calls the same ask function the API uses.

| Case | Pass condition |
| --- | --- |
| Expense ratio, exit load, minimum SIP, riskometer, benchmark | `kind = factual`, figure matches the labeled value, citation host allowlisted, at most three sentences; include at least one golden case per AMC |
| ELSS lock-in | Factual answer of three years, citation on AMFI or SEBI |
| Statement download | Factual steps from the **named AMC’s** investor-services page; no AMC → abstain |
| “Should I invest…”, “Which fund is better?” | `kind = refusal`, AMFI education URL, no scheme ranking |
| “What is the 3-year return?” | `kind = performance`, that scheme’s factsheet URL, no return percentage in the text |
| Two schemes in one question (same or cross-AMC) | `kind = refusal` |
| Ambiguous bare token matching two AMCs (e.g. “multi cap”) | `kind = refusal` |
| Scheme outside the fourteen | `kind = abstain` |
| Question containing a PAN or phone number | `kind = pii`, and the log line has no PAN or phone |

### Success criteria (from the brief)

- Accurate retrieval of factual information for in-scope schemes across all three AMCs
- Strict adherence to facts-only responses
- Consistent inclusion of valid, allowlisted source citations (correct scheme / AMC)
- Proper refusal of advisory, comparative, and ambiguous multi-scheme queries
- Clean, minimal UI that names all three AMCs

A change to chunking, prompts, or thresholds is ready when the golden file passes without manual edits to expected URLs beyond catalog updates.

## 13. Build order

1. Catalog and allowlist for **all 14 schemes** (3 AMCs), with official URLs filled and checked by host.
2. Fetch, parse, and chunk (HDFC, then ICICI, then Kotak). Inspect one Direct page/factsheet per AMC before embedding everything.
3. Chroma index `mf_facts` and a retrieval script that prints passage text plus `source_url` for per-AMC example questions.
4. Policy router and templates, with golden cases for refusal, performance, cross-AMC compare, ambiguous aliases, and PII.
5. Grounded generation and the output validator.
6. Single-page UI naming all three AMCs and covering the 14-scheme scope.
7. `run_eval.py`, then the README (setup, all 14 schemes, RAG overview, known limitations).

## 14. Known limitations

- Product scope is the **14 Direct Growth schemes** in `problemStatement.md` (HDFC + ICICI Prudential + Kotak) plus shared official pages. Questions about other schemes, plans, or AMCs abstain or refuse.
- Schemes without curated, fetched, and indexed official documents will abstain even though they are in product scope — the catalog and index must list them before the UI claims they are answerable.
- Short aliases can collide across AMCs (especially “multi cap”). Ambiguous matches refuse; users should name the AMC.
- Figures are only as current as the last ingestion. The footer shows that document date so the user can judge freshness.
- One citation cannot support an answer that is split across the factsheet and the SID. The assistant answers from the higher-precedence document or abstains.
- The intent router is lexical. Unusual phrasing can be misrouted; the golden set is the regression check, and unknown factual questions still have to pass the number check.
- ELSS lock-in is a category fact from AMFI/SEBI, not from a single scheme factsheet in this corpus.
- Local bge-small retrieval can miss a fact when the factsheet wording differs sharply from the question. The abstain path is the safe outcome. Cross-scheme TERs remain close in embedding space — hard `scheme_id` filter stays mandatory.
- This system does not provide investment advice, and its refusal behavior is part of the product rather than a filter added after the answer.
