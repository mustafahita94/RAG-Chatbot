# Problem Statement — Facts-Only Mutual Fund FAQ Assistant

## Overview

Build a facts-only FAQ assistant for mutual fund schemes across a fixed set of **14 Direct Growth** products. The assistant answers objective, verifiable queries by retrieving information exclusively from the **14 Groww scheme pages** listed below (the evidence corpus).

The system must strictly avoid providing investment advice, opinions, or recommendations. Every response must include a single, clear source link and adhere to defined constraints around clarity, accuracy, and compliance.

The goal is a trustworthy, transparent FAQ assistant that prioritizes accuracy over intelligence. Users receive only source-backed scheme facts from the indexed Groww pages, without advisory bias or speculative content.

## Objective

Design and implement a lightweight Retrieval-Augmented Generation (RAG)-based assistant that:

- Answers factual queries about a fixed set of **Direct Growth** schemes across **three AMCs**
- Uses a curated corpus of the **14 Groww scheme URLs only**
- Provides concise, source-backed responses (at most three sentences, one citation, dated footer)

## Target Users

- Retail investors seeking published scheme facts (not recommendations)
- Customer support and content teams handling repetitive mutual fund FAQs

## Scope of Work

### 1. Corpus Definition

Cover **all three** Asset Management Companies and every scheme listed below — **14 Direct Growth schemes** total. Each Groww URL is both the product identity and the **fetchable evidence** document for that scheme.

#### HDFC Mutual Fund (5)

| Scheme | Groww evidence URL |
| --- | --- |
| HDFC Mid Cap Fund — Direct Growth | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |
| HDFC Small Cap Fund — Direct Growth | https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth |
| HDFC Large Cap Fund — Direct Growth | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| HDFC Silver ETF Fund of Fund — Direct Growth | https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth |
| HDFC Multi Cap Fund — Direct Growth | https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth |

#### ICICI Prudential Mutual Fund (4)

| Scheme | Groww evidence URL |
| --- | --- |
| ICICI Prudential Equity Income Fund — Direct Growth | https://groww.in/mutual-funds/icici-prudential-equity-i-come-fund-direct-growth |
| ICICI Prudential Liquid Fund — Direct Growth | https://groww.in/mutual-funds/icici-prudential-liquid-fund-direct-plan-growth |
| ICICI Prudential Aggressive Hybrid Fund — Direct Growth | https://groww.in/mutual-funds/icici-prudential-aggressive-hybrid-fund-direct-growth |
| ICICI Prudential Retirement Fund — Pure Equity Plan — Direct Growth | https://groww.in/mutual-funds/icici-prudential-retirement-fund-pure-equity-plan-direct-growth |

#### Kotak Mahindra Mutual Fund (5)

| Scheme | Groww evidence URL |
| --- | --- |
| Kotak Contra Fund — Direct Growth | https://groww.in/mutual-funds/kotak-contra-fund-direct-growth |
| Kotak Corporate Bond Fund — Direct Growth | https://groww.in/mutual-funds/kotak-corporate-bond-fund-direct-growth |
| Kotak Floater / Floating Interest Rates Fund — Direct Growth | https://groww.in/mutual-funds/kotak-floater-short-term-direct-growth |
| Kotak Multi Cap Fund — Direct Growth | https://groww.in/mutual-funds/kotak-multi-cap-fund-direct-growth |
| Kotak Pioneer Fund — Direct Growth | https://groww.in/mutual-funds/kotak-pioneer-fund-direct-growth |

**Evidence hosts (allowlist):** `groww.in`, `www.groww.in` only.

Do **not** index AMC sites, AMFI, SEBI, blogs, or other aggregators. Shared ELSS / AMFI NAV / statement-download pages are out of corpus; those topics **abstain**.

### 2. FAQ Assistant Requirements

The assistant must answer facts-only queries when the Groww page states the fact, such as:

- Expense ratio of a scheme
- Exit load details
- Minimum SIP amount
- Published NAV for a scheme (as shown on the Groww page as of the scrape — not a live ticker)
- Riskometer classification
- Benchmark index

Every factual response must:

- Be limited to a maximum of **3 sentences**
- Include **exactly one** citation link (that scheme’s Groww URL)
- Include this footer: `Last updated from sources: <date>`

Answers must stay within a single scheme. Cross-scheme and cross-AMC comparisons are refused.

Abstain when the indexed Groww page does not state the fact (including ELSS lock-in and statement / capital-gains download process).

### 3. Refusal Handling

The assistant must refuse non-factual or advisory queries, such as:

- “Should I invest in this fund?”
- “Which fund is better?”
- “Compare HDFC Mid Cap and Kotak Multi Cap”
- Ambiguous questions that match more than one in-scope scheme (for example bare “multi cap” when both HDFC and Kotak Multi Cap apply)

Refusal responses should:

- Be polite and clearly worded
- Reinforce the facts-only limitation (one scheme, one fact)
- Provide a relevant link from the allowlist (one of the 14 Groww URLs)

### 4. User Interface (Minimal)

The solution should include a simple single-page interface with:

- A welcome message naming **HDFC, ICICI Prudential, and Kotak** and that answers cover the **14 Direct Growth schemes** from their Groww pages
- Three example questions (ideally one per AMC once those schemes are indexed)
- A visible disclaimer: **Facts-only. No investment advice.**
- No chat history, accounts, analytics, or retrieved-chunk debug panels

## Constraints

### Data and Sources

- Use **only** the 14 Groww scheme URLs above as evidence
- Do not use AMC sites, AMFI, SEBI, blogs, news, forums, or other aggregators as evidence
- Direct Growth figures must not be mixed with Regular or IDCW figures from the same document

### Privacy and Security

Do not collect, store, or process:

- PAN or Aadhaar numbers
- Account numbers
- OTPs
- Email addresses or phone numbers

### Content Restrictions

- No investment advice or recommendations
- No performance comparisons or return calculations
- For performance-related queries, provide a link to that scheme’s Groww page only (no return % in the answer text)

### Transparency

- Responses must be short, factual, and verifiable
- Every answer must include a source link and last updated date
- Prefer abstaining when the indexed documents do not support the fact

## Expected Deliverables

### README

- Setup instructions
- Selected AMCs and all **14** schemes (HDFC, ICICI Prudential, Kotak)
- Architecture overview (RAG approach: offline ingest → vector index → scheme-filtered retrieve → grounded answer)
- Known limitations

### Disclaimer Snippet

> Facts-only. No investment advice.

## Success Criteria

- Accurate retrieval of factual information for in-scope schemes from Groww pages
- Strict adherence to facts-only responses
- Consistent inclusion of valid, allowlisted Groww citations (correct scheme)
- Proper refusal of advisory, comparative, and ambiguous multi-scheme queries
- Clean, minimal, and user-friendly interface that names all three AMCs

## Response Contract

| Rule | Requirement |
| --- | --- |
| Length | At most 3 sentences |
| Citation | Exactly one source link |
| Footer | `Last updated from sources: <date>` |
| Advice | Refuse; do not recommend, compare, or calculate returns |
| Performance | Link to that scheme’s Groww page only |
| Scope | Only the 14 Direct Growth schemes listed above |
| PII | Never collect PAN, Aadhaar, account numbers, OTPs, email, or phone |
| Sources | Allowlisted `groww.in` hosts only |

## Out of Scope

- Investment advice, opinions, or fund / AMC recommendations
- Performance comparisons and return calculations
- Answers grounded in AMC / AMFI / SEBI pages or non-Groww aggregators
- ELSS lock-in and statement / capital-gains download flows (not on the 14-page corpus)
- Schemes, plans, or AMCs outside the 14 Direct Growth schemes named above (including Regular / IDCW variants)
- Collection or storage of personal or account identifiers
- Chat history, user accounts, or analytics
