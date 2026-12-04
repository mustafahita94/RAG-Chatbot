"""Chunk parsed documents using the Phase 2 data-informed strategy.

Reads ``corpus/raw/<doc_id>/parsed.json`` and writes ``chunks.json``.
Emits atomic key-fact chunks (pipe + prose), narrative section packs
(120–280 tokens), and isolated performance packs. Skips thin ICICI shells,
deduplicates catalog twins, rescues under-flagged Kotak return sections,
and scheme-scopes the multi-fund Silver Index Solutions PDF.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.catalog import EXPECTED_SCHEME_IDS, SchemeCatalog, get_catalog
from app.config import PROJECT_ROOT, Settings, get_settings
from app.ingest.fetch import raw_corpus_dir
from app.ingest.parse import parse_as_of_to_ymd

_FACT_AS_ON_RE = re.compile(
    r"(?i)\bas\s+on\s+([0-3]?\d[\s/\-][A-Za-z]{3,9}[\s/\-,]+\d{2,4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}"
    r"|[0-3]?\d-[A-Za-z]{3}-\d{4})"
)

TARGET_MAX_TOKENS = 280
SOFT_MAX_TOKENS = 320
SMALL_SECTION_TOKENS = 40
OVERLAP_TOKENS = 40
MIN_ORPHAN_TOKENS = 3
THIN_BLOCK_LIMIT = 5

SILVER_FACTSHEET_DOC_ID = "hdfc-silver-etf-fof-factsheet"
SILVER_PAGE_DOC_ID = "hdfc-silver-etf-fof-page"
SILVER_SCOPE_MARKERS = (
    "silver etf fund of fund",
    "hdfc silver etf fund of fund",
    "hdfc silver etf fof",
)

PLAN_FACT_ROW_RE = re.compile(
    r"^(?P<attr>.+?)\s*\|\s*(?P<plan>Direct|Regular)\s*\|\s*(?P<value>.+)$",
    re.IGNORECASE | re.DOTALL,
)

ATTRIBUTE_MAP = (
    (re.compile(r"expense|\(ter\)|\bter\b", re.I), "expense_ratio"),
    (re.compile(r"exit\s*load", re.I), "exit_load"),
    (re.compile(r"min(?:imum)?\s*sip|application\s+amount|min\.?\s*addl", re.I), "min_sip"),
    (re.compile(r"riskometer|risk\s*o?\s*meter", re.I), "riskometer"),
    (re.compile(r"benchmark", re.I), "benchmark"),
    (re.compile(r"lock[\s-]?in", re.I), "elss_lock_in"),
    (re.compile(r"\bnav\b|net\s+asset\s+value", re.I), "nav"),
)

PERFORMANCE_SECTION_RE = re.compile(
    r"(?i)\b("
    r"historical\s+returns|return\s+calculator|rolling\s+returns|"
    r"benchmark\s+performance|\bcagr\b|swp\s+calculator|sip\s+calculator|"
    r"scheme\s+returns|past\s+performance"
    r")\b"
)

RETURN_GRID_RE = re.compile(
    r"(?i)(\b\d+\s*y\b|\b\d+\s*m\b|\bsince\s+inception\b).{0,40}\|.{0,40}%",
)
RETURN_PCT_CELLS_RE = re.compile(r"%")

HOLDINGS_STOP_RE = re.compile(
    r"(?i)\b("
    r"equity\s+shares|top\s+ten\s+holdings|portfolio\s+as\s+on|"
    r"sector\s+allocation|company/issuer|% to\s+nav"
    r")\b"
)

PORTFOLIO_TABLE_RE = re.compile(
    r"(?i)^(sector|type|stock|company|issuer)\s*\|"
    r"|^\s*[A-Za-z][A-Za-z0-9 &\-/']+\s*\|\s*[\d.]+\s*%?\s*$"
)

CHROME_RE = re.compile(
    r"(?i)^(chat with us|cookie|accept all|share|follow us|download app)\b"
)

EXIT_LOAD_PROSE_RE = re.compile(
    r"(?is)(exit\s*load(?:\s+for\s+redemption\s*/\s*switch\s*out)?\s*:?-?\s*)(.+)"
)
# ICICI Liquid-style prose when the PDF splits the heading from the policy sentence.
EXIT_LOAD_LEVIED_RE = re.compile(
    r"(?is)exit\s*load\s+shall\s+be\s+levied\s+on\s+investors\s+"
    r"within\s+(\d+)\s+days\s+of\s+their\s+investment[^.]*"
)
EXIT_LOAD_HEADING_ONLY_RE = re.compile(
    r"(?i)^exit\s*load(?:\s+for\s+redemption\s*/\s*switch\s*out)?$"
)
APP_AMOUNT_RE = re.compile(
    r"(?i)application\s+amount\s+for\s+fresh\s+subscription\s*:?\s*"
    r"(rs\.?\s*[\d,]+(?:\s*\([^)]+\))?)"
)
MIN_ADDL_RE = re.compile(
    r"(?i)min\.?\s*addl\.?\s*investment\s*:?\s*"
    r"(rs\.?\s*[\d,]+(?:\s*\([^)]+\))?)"
)
BENCHMARK_PAREN_RE = re.compile(
    r"\(([A-Za-z][^)]*(?:Index|TRI|Gilt)[^)]*)\)"
)
RISK_LEVEL_RE = re.compile(
    r"(?i)\b(low(?:\s+to\s+moderate)?|moderate(?:ly\s+high)?|high|very\s+high)\b"
)
SCHEME_RISK_RE = re.compile(
    r"(?i)the\s+risk\s+of\s+the\s+scheme\s+is\s+"
    r"(low(?:\s+to\s+moderate)?|moderate(?:ly\s+high)?|high|very\s+high)"
)

FAQ_ATTRIBUTES = {
    "expense_ratio",
    "min_sip",
    "exit_load",
    "riskometer",
    "benchmark",
    "elss_lock_in",
    "nav",
}

AMFI_NAV_DOC_ID = "amfi-nav-all"


@dataclass
class ParsedBlock:
    kind: str
    text: str
    section: str = ""
    performance: bool = False
    level: int | None = None
    page: int | None = None


@dataclass
class Chunk:
    chunk_id: str
    chunk_type: str
    text: str
    doc_id: str
    doc_type: str | None
    scheme_id: str | None
    scheme_name: str | None
    plan: str | None
    option: str | None
    amc: str | None
    section: str
    source_url: str | None
    as_of: str | None
    fetched_at: str | None
    performance: bool
    attribute: str | None = None
    token_estimate: int = 0
    extraction: str | None = None


@dataclass
class ChunkDocResult:
    doc_id: str
    skipped: bool
    skip_reason: str | None
    scoped: bool
    chunk_count: int
    key_fact_count: int
    prose_key_fact_count: int = 0
    performance_count: int = 0
    chunks_path: str | None = None


@dataclass
class _PipeFact:
    attr_label: str
    plan_label: str
    value: str
    attribute: str
    row_text: str
    section: str


@dataclass
class _ProseFact:
    attribute: str
    attr_label: str
    value: str
    section: str
    row_text: str


@dataclass
class _DocCandidate:
    dir: Path
    doc_id: str
    doc_type: str | None
    scheme_id: str | None
    source_url: str | None
    amc: str | None
    block_count: int
    plan_fact_count: int
    has_prose_attrs: bool
    parsed: dict = field(repr=False)

    @property
    def is_thin(self) -> bool:
        return (
            self.block_count <= THIN_BLOCK_LIMIT
            and self.plan_fact_count == 0
            and not self.has_prose_attrs
        )

    @property
    def richness(self) -> tuple[int, int, int]:
        return (self.plan_fact_count, int(self.has_prose_attrs), self.block_count)


def estimate_tokens(text: str) -> int:
    """Word-count proxy — adequate for English finance prose in this corpus."""
    return len(text.split())


def classify_attribute(attr_label: str) -> str:
    for pattern, name in ATTRIBUTE_MAP:
        if pattern.search(attr_label):
            return name
    return "other"


def parse_plan_fact_row(text: str) -> tuple[str, str, str] | None:
    match = PLAN_FACT_ROW_RE.match(text.strip())
    if not match:
        return None
    return (
        match.group("attr").strip(),
        match.group("plan").strip().title(),
        match.group("value").strip(),
    )


def load_parsed(doc_dir: Path) -> dict:
    path = doc_dir / "parsed.json"
    if not path.is_file():
        raise FileNotFoundError(f"Missing parsed.json in {doc_dir}")
    return json.loads(path.read_text(encoding="utf-8"))


def _blocks_from_parsed(data: dict) -> list[ParsedBlock]:
    return [
        ParsedBlock(
            kind=str(item.get("kind") or "paragraph"),
            text=str(item.get("text") or "").strip(),
            section=str(item.get("section") or ""),
            performance=bool(item.get("performance")),
            level=item.get("level"),
            page=item.get("page"),
        )
        for item in data.get("blocks") or []
        if str(item.get("text") or "").strip()
    ]


def _has_recoverable_prose_attrs(blocks: list[ParsedBlock]) -> bool:
    for block in blocks:
        blob = f"{block.section}\n{block.text}"
        if EXIT_LOAD_PROSE_RE.search(blob):
            return True
        if APP_AMOUNT_RE.search(blob) or MIN_ADDL_RE.search(blob):
            return True
        if block.section.lower().startswith("riskometer") and BENCHMARK_PAREN_RE.search(block.text):
            return True
    return False


def _count_plan_facts(blocks: list[ParsedBlock]) -> int:
    return sum(
        1
        for block in blocks
        if block.kind == "table_row" and parse_plan_fact_row(block.text)
    )


def scope_silver_factsheet_blocks(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    """Keep only the Silver ETF FoF window inside the multi-scheme PDF."""
    start = None
    for index, block in enumerate(blocks):
        lowered = block.text.lower()
        if any(marker in lowered for marker in SILVER_SCOPE_MARKERS):
            start = index
            break
    if start is None:
        return []

    window = [blocks[start]]
    for block in blocks[start + 1 :]:
        lowered = block.text.lower()
        if (
            block.kind == "heading"
            and lowered.startswith("hdfc ")
            and "silver" not in lowered
            and not any(marker in lowered for marker in SILVER_SCOPE_MARKERS)
        ):
            break
        window.append(block)
        if len(window) >= 250:
            break
    return window


def rescue_performance_flags(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    """Force performance=true on return sections / grids under-flagged by parse."""
    rescued: list[ParsedBlock] = []
    for block in blocks:
        performance = block.performance
        section = block.section or ""
        if PERFORMANCE_SECTION_RE.search(section) or PERFORMANCE_SECTION_RE.search(block.text[:80]):
            performance = True
        if (
            block.kind == "table_row"
            and not parse_plan_fact_row(block.text)
            and (
                RETURN_GRID_RE.search(block.text)
                or (block.text.count("|") >= 3 and len(RETURN_PCT_CELLS_RE.findall(block.text)) >= 2)
            )
        ):
            performance = True
        rescued.append(
            ParsedBlock(
                kind=block.kind,
                text=block.text,
                section=block.section,
                performance=performance,
                level=block.level,
                page=block.page,
            )
        )
    return rescued


def _load_candidates(raw_dir: Path) -> list[_DocCandidate]:
    candidates: list[_DocCandidate] = []
    for doc_dir in sorted(path for path in raw_dir.iterdir() if path.is_dir()):
        parsed_path = doc_dir / "parsed.json"
        if not parsed_path.is_file():
            continue
        parsed = json.loads(parsed_path.read_text(encoding="utf-8"))
        meta_path = doc_dir / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        blocks = _blocks_from_parsed(parsed)
        candidates.append(
            _DocCandidate(
                dir=doc_dir,
                doc_id=str(parsed.get("doc_id") or doc_dir.name),
                doc_type=parsed.get("doc_type") or meta.get("doc_type"),
                scheme_id=parsed.get("scheme_id") or meta.get("scheme_id"),
                source_url=parsed.get("source_url") or meta.get("source_url"),
                amc=parsed.get("amc") or meta.get("amc"),
                block_count=len(blocks),
                plan_fact_count=_count_plan_facts(blocks),
                has_prose_attrs=_has_recoverable_prose_attrs(blocks),
                parsed=parsed,
            )
        )
    return candidates


def _prefer_candidate(left: _DocCandidate, right: _DocCandidate) -> _DocCandidate:
    """Prefer richer docs; on ties prefer scheme_page (HDFC equal twins)."""
    if left.richness != right.richness:
        return left if left.richness > right.richness else right
    if left.doc_type == "scheme_page" and right.doc_type != "scheme_page":
        return left
    if right.doc_type == "scheme_page" and left.doc_type != "scheme_page":
        return right
    # Prefer factsheet over empty-like page when richness somehow tied but page is shell-ish.
    if left.doc_type == "factsheet" and right.doc_type == "scheme_page" and right.is_thin:
        return left
    if right.doc_type == "factsheet" and left.doc_type == "scheme_page" and left.is_thin:
        return right
    return left


def select_docs_to_chunk(raw_dir: Path) -> tuple[list[Path], list[ChunkDocResult]]:
    """Skip thin shells; AMC-aware twin selection; dedupe same URL+scheme pairs."""
    candidates = _load_candidates(raw_dir)
    skipped: list[ChunkDocResult] = []
    selected_ids: set[str] = set()

    # 1) Thin shells always skip (AMFI NAVAll is intentionally sparse; chunk emits
    # per-scheme NAV key_facts from the raw file).
    usable: list[_DocCandidate] = []
    for item in candidates:
        if item.doc_id == AMFI_NAV_DOC_ID:
            usable.append(item)
            continue
        if item.is_thin or item.block_count == 0:
            skipped.append(
                ChunkDocResult(
                    doc_id=item.doc_id,
                    skipped=True,
                    skip_reason="thin_or_empty",
                    scoped=False,
                    chunk_count=0,
                    key_fact_count=0,
                    prose_key_fact_count=0,
                    performance_count=0,
                )
            )
        else:
            usable.append(item)

    # 2) Same source_url + scheme_id → one winner.
    by_url_scheme: dict[tuple[str, str], list[_DocCandidate]] = {}
    remainder: list[_DocCandidate] = []
    for item in usable:
        if item.source_url and item.scheme_id:
            by_url_scheme.setdefault((str(item.source_url), str(item.scheme_id)), []).append(item)
        else:
            remainder.append(item)

    winners: list[_DocCandidate] = list(remainder)
    for pair in by_url_scheme.values():
        preferred = pair[0]
        for item in pair[1:]:
            preferred = _prefer_candidate(preferred, item)
        winners.append(preferred)
        for item in pair:
            if item.doc_id == preferred.doc_id:
                continue
            skipped.append(
                ChunkDocResult(
                    doc_id=item.doc_id,
                    skipped=True,
                    skip_reason=(
                        f"duplicate of {preferred.doc_id} "
                        "(same source_url+scheme_id; prefer richer/scheme_page)"
                    ),
                    scoped=False,
                    chunk_count=0,
                    key_fact_count=0,
                    prose_key_fact_count=0,
                    performance_count=0,
                )
            )

    # 3) Same scheme_id with a thin twin already skipped — if multiple usable
    # docs remain for one scheme with very unequal richness, keep both when
    # URLs differ (factsheet + page both useful). No further collapse needed.

    # Prefer silver Direct page over noisy multi-scheme PDF when page exists.
    winner_ids = {item.doc_id for item in winners}
    if SILVER_PAGE_DOC_ID in winner_ids and SILVER_FACTSHEET_DOC_ID in winner_ids:
        winners = [item for item in winners if item.doc_id != SILVER_FACTSHEET_DOC_ID]
        skipped.append(
            ChunkDocResult(
                doc_id=SILVER_FACTSHEET_DOC_ID,
                skipped=True,
                skip_reason=(
                    f"deferred to {SILVER_PAGE_DOC_ID} "
                    "(multi-scheme PDF; Direct page preferred for key facts)"
                ),
                scoped=True,
                chunk_count=0,
                key_fact_count=0,
                prose_key_fact_count=0,
                performance_count=0,
            )
        )

    selected = sorted((item.dir for item in winners), key=lambda path: path.name)
    selected_ids = {path.name for path in selected}
    # Drop skipped entries that somehow also won (should not happen).
    skipped = [item for item in skipped if item.doc_id not in selected_ids]
    return selected, skipped


def _scheme_context(
    catalog: SchemeCatalog,
    scheme_id: str | None,
) -> tuple[str | None, str | None, str | None, str | None]:
    if not scheme_id or scheme_id == "shared":
        return None, None, None, None
    scheme = catalog.get_scheme(scheme_id)
    if scheme is None:
        return None, None, None, None
    return scheme.scheme_name, scheme.plan, scheme.option, scheme.amc


def resolve_key_fact_as_of(
    *,
    fact_text: str,
    doc_type: str | None,
    doc_as_of: str | None,
    fetched_at: str | None,
) -> str | None:
    """
    Prefer a date embedded in the fact (e.g. NAV as on 04-Dec-2026).
    For live scheme pages, FAQ cards (TER / SIP / …) are current as of scrape —
    do not inherit a stale returns-section ``as_of`` (e.g. Nov 30) onto those rows.
    """
    match = _FACT_AS_ON_RE.search(fact_text or "")
    if match:
        return match.group(1).strip()
    if (doc_type or "").lower() == "scheme_page" and fetched_at:
        return str(fetched_at)[:10]
    # Keep the newer of document as_of vs fetched_at when both parse.
    doc_key = parse_as_of_to_ymd(doc_as_of)
    fetch_key = parse_as_of_to_ymd(fetched_at)
    if doc_key and fetch_key:
        return str(fetched_at)[:10] if fetch_key >= doc_key else doc_as_of
    return doc_as_of or (str(fetched_at)[:10] if fetched_at else None)


def _make_chunk(
    *,
    chunk_id: str,
    chunk_type: str,
    text: str,
    doc_id: str,
    doc_type: str | None,
    scheme_id: str | None,
    scheme_name: str | None,
    plan: str | None,
    option: str | None,
    amc: str | None,
    section: str,
    source_url: str | None,
    as_of: str | None,
    fetched_at: str | None,
    performance: bool,
    attribute: str | None = None,
    extraction: str | None = None,
) -> Chunk:
    cleaned = text.strip()
    return Chunk(
        chunk_id=chunk_id,
        chunk_type=chunk_type,
        text=cleaned,
        doc_id=doc_id,
        doc_type=doc_type,
        scheme_id=scheme_id,
        scheme_name=scheme_name,
        plan=plan,
        option=option,
        amc=amc,
        section=section,
        source_url=source_url,
        as_of=as_of,
        fetched_at=fetched_at,
        performance=performance,
        attribute=attribute,
        token_estimate=estimate_tokens(cleaned),
        extraction=extraction,
    )


def _prefixed_fact(scheme_name: str | None, row_text: str) -> str:
    if scheme_name:
        return f"{scheme_name} — {row_text}"
    return row_text


def _overlap_prefix(parts: list[str]) -> str:
    words: list[str] = []
    for part in reversed(parts):
        part_words = part.split()
        if len(part_words) + len(words) > OVERLAP_TOKENS:
            remain = OVERLAP_TOKENS - len(words)
            if remain > 0:
                words = part_words[-remain:] + words
            break
        words = part_words + words
    return " ".join(words)


def _truncate_before_holdings(text: str) -> str:
    match = HOLDINGS_STOP_RE.search(text)
    if not match or match.start() < 20:
        return text.strip()
    return text[: match.start()].strip(" :-|\n\t")


def _collect_pipe_facts(blocks: list[ParsedBlock]) -> list[_PipeFact]:
    best: dict[tuple[str, str], _PipeFact] = {}
    for block in blocks:
        if block.kind != "table_row":
            continue
        parsed_row = parse_plan_fact_row(block.text)
        if not parsed_row:
            continue
        attr_label, plan_label, value = parsed_row
        attribute = classify_attribute(attr_label)
        key = (attribute, plan_label.lower())
        candidate = _PipeFact(
            attr_label=attr_label,
            plan_label=plan_label,
            value=value,
            attribute=attribute,
            row_text=re.sub(r"\s+", " ", block.text).strip(),
            section=block.section,
        )
        existing = best.get(key)
        if existing is None or len(candidate.value) > len(existing.value):
            best[key] = candidate
    # Stable-ish order: FAQ attrs first, then others; Direct before Regular.
    order = {name: index for index, name in enumerate(
        ["expense_ratio", "min_sip", "exit_load", "riskometer", "benchmark", "elss_lock_in", "other"]
    )}
    return sorted(
        best.values(),
        key=lambda item: (order.get(item.attribute, 99), item.plan_label.lower(), item.attr_label),
    )


def _extract_prose_facts(
    blocks: list[ParsedBlock],
    *,
    existing_attributes: set[str],
) -> list[_ProseFact]:
    """Pull ICICI-style FAQ attrs from heading/paragraph prose when pipes are missing."""
    facts: list[_ProseFact] = []
    found = set(existing_attributes)

    # Exit load — prefer dedicated headings / "Exit load for Redemption" labels.
    if "exit_load" not in found:
        # Prefer the complete "shall be levied within N days" sentence (ICICI Liquid PDFs
        # often split the heading from the policy line across blocks).
        joined = " ".join(block.text for block in blocks)
        levied = EXIT_LOAD_LEVIED_RE.search(joined)
        if levied:
            days = levied.group(1)
            value = (
                f"levied on investors within {days} days of their investment "
                f"in the Scheme on a graded basis"
            )
            facts.append(
                _ProseFact(
                    attribute="exit_load",
                    attr_label="Exit load",
                    value=value,
                    section="Exit load",
                    row_text=f"Exit load | Direct | {value}",
                )
            )
            found.add("exit_load")

    if "exit_load" not in found:
        for block in blocks:
            section = block.section or ""
            section_l = section.lower()
            dedicated = bool(re.match(r"(?i)^exit\s*load\b", section_l))
            labeled = bool(re.search(r"(?i)exit\s*load\s+for\s+redemption", f"{section} {block.text}"))
            if not (dedicated or labeled):
                continue
            match = EXIT_LOAD_PROSE_RE.search(f"{section} {block.text}" if dedicated else block.text)
            if not match:
                # Heading-only section: use following-style text from block body.
                value = _truncate_before_holdings(block.text)
            else:
                value = _truncate_before_holdings(match.group(2))
            value = re.sub(r"\s+", " ", value).strip(" :-")
            if len(value) < 12:
                continue
            if EXIT_LOAD_HEADING_ONLY_RE.match(value):
                continue
            if HOLDINGS_STOP_RE.match(value):
                continue
            # Require policy-shaped value (nil / % / redemption window), not mid-sentence scraps.
            if not re.search(r"(?i)\b(nil|%|redeem|switch|allotment|year|days)\b", value):
                continue
            # Heading leftovers like "for Redemption / Switch out" are not a load policy.
            if not re.search(r"(?i)\b(nil|%|\d+\s*days?|within\s+\d+|allotment)\b", value):
                continue
            row = f"Exit load | Direct | {value}"
            facts.append(
                _ProseFact(
                    attribute="exit_load",
                    attr_label="Exit load",
                    value=value,
                    section=section or "Exit load",
                    row_text=row,
                )
            )
            found.add("exit_load")
            break

    # Min investment / application amount
    if "min_sip" not in found:
        for block in blocks:
            app = APP_AMOUNT_RE.search(block.text)
            addl = MIN_ADDL_RE.search(block.text)
            if app:
                value = app.group(1).strip()
                facts.append(
                    _ProseFact(
                        attribute="min_sip",
                        attr_label="Application Amount for fresh Subscription",
                        value=value,
                        section=block.section or "Scheme Details",
                        row_text=f"Application Amount for fresh Subscription | Direct | {value}",
                    )
                )
                found.add("min_sip")
                break
            if addl:
                value = addl.group(1).strip()
                facts.append(
                    _ProseFact(
                        attribute="min_sip",
                        attr_label="Min.Addl.Investment",
                        value=value,
                        section=block.section or "Scheme Details",
                        row_text=f"Min.Addl.Investment | Direct | {value}",
                    )
                )
                found.add("min_sip")
                break

    # Benchmark from Riskometer / labelling parenthetical
    if "benchmark" not in found:
        for block in blocks:
            section_l = (block.section or "").lower()
            if "riskometer" not in section_l and "benchmark" not in section_l and "benchmark" not in block.text.lower():
                continue
            match = BENCHMARK_PAREN_RE.search(block.text)
            if not match:
                continue
            value = match.group(1).strip()
            if len(value) < 4:
                continue
            facts.append(
                _ProseFact(
                    attribute="benchmark",
                    attr_label="Benchmark",
                    value=value,
                    section=block.section or "Benchmark",
                    row_text=f"Benchmark | Direct | {value}",
                )
            )
            found.add("benchmark")
            break

    # Riskometer only when a discrete level is present (not the whole suitability blurb)
    if "riskometer" not in found:
        for block in blocks:
            scheme_risk = SCHEME_RISK_RE.search(block.text)
            if scheme_risk:
                value = scheme_risk.group(1).strip().title().replace("To", "to")
                facts.append(
                    _ProseFact(
                        attribute="riskometer",
                        attr_label="Riskometer",
                        value=value,
                        section=block.section or "Riskometer",
                        row_text=f"Riskometer | Direct | {value}",
                    )
                )
                found.add("riskometer")
                break
            section_l = (block.section or "").lower()
            if "riskometer" not in section_l and not re.search(r"(?i)\briskometer\b", block.text):
                continue
            # Prefer short blocks / headings that state a level.
            level_match = RISK_LEVEL_RE.search(block.text)
            if not level_match:
                continue
            # Skip long suitability essays — only accept short discrete statements.
            if estimate_tokens(block.text) > 40 and "suitable for investors" in block.text.lower():
                continue
            value = level_match.group(1).strip().title().replace("To", "to")
            facts.append(
                _ProseFact(
                    attribute="riskometer",
                    attr_label="Riskometer",
                    value=value,
                    section=block.section or "Riskometer",
                    row_text=f"Riskometer | Direct | {value}",
                )
            )
            found.add("riskometer")
            break

    return facts


def _is_portfolio_or_chrome(block: ParsedBlock) -> bool:
    if CHROME_RE.search(block.text) or CHROME_RE.search(block.section or ""):
        return True
    if block.kind == "table_row" and not parse_plan_fact_row(block.text):
        if PORTFOLIO_TABLE_RE.search(block.text):
            return True
        section_l = (block.section or "").lower()
        if any(token in section_l for token in ("portfolio", "sector", "market capitalisation", "holdings")):
            return True
    section_l = (block.section or "").lower()
    if section_l in {"chat with us"}:
        return True
    return False


def _pack_sections(
    blocks: list[ParsedBlock],
    *,
    performance: bool,
    chunk_type: str,
    base: dict,
    id_prefix: str,
    start_index: int,
    skip_texts: set[str] | None = None,
) -> tuple[list[Chunk], int]:
    """Group by section, merge tiny adjacent sections, then pack by token budget."""
    skip_texts = skip_texts or set()
    filtered = [
        block
        for block in blocks
        if block.performance == performance
        and block.text not in skip_texts
        and not (chunk_type == "section_pack" and _is_portfolio_or_chrome(block))
        and not (block.kind == "table_row" and parse_plan_fact_row(block.text))
    ]
    if not filtered:
        return [], start_index

    sections: list[tuple[str, list[ParsedBlock]]] = []
    current_section = filtered[0].section or ""
    bucket: list[ParsedBlock] = []
    for block in filtered:
        sec = block.section or current_section
        if sec != current_section and bucket:
            sections.append((current_section, bucket))
            bucket = []
        bucket.append(block)
        current_section = sec
    if bucket:
        sections.append((current_section, bucket))

    merged: list[list[ParsedBlock]] = []
    for _sec_name, sec_blocks in sections:
        tokens = sum(estimate_tokens(block.text) for block in sec_blocks)
        if (
            merged
            and tokens < SMALL_SECTION_TOKENS
            and chunk_type == "section_pack"
            and not any(block.kind == "table_row" for block in sec_blocks)
        ):
            merged[-1].extend(sec_blocks)
        else:
            merged.append(list(sec_blocks))

    flat = [block for group in merged for block in group]
    packed: list[Chunk] = []
    index = start_index
    buffer_parts: list[str] = []
    buffer_section = base["section"]
    pending_overlap = ""

    def buffer_tokens() -> int:
        text = "\n".join(buffer_parts)
        if pending_overlap and not buffer_parts:
            return estimate_tokens(pending_overlap)
        if pending_overlap:
            return estimate_tokens(pending_overlap + "\n" + text)
        return estimate_tokens(text)

    def flush(*, with_overlap: bool) -> None:
        nonlocal buffer_parts, pending_overlap, index, buffer_section
        parts = list(buffer_parts)
        if pending_overlap:
            parts = [pending_overlap, *parts]
        kept = [
            part
            for part in parts
            if estimate_tokens(part) >= MIN_ORPHAN_TOKENS or len(parts) == 1
        ]
        text = "\n".join(kept).strip()
        if text:
            packed.append(
                _make_chunk(
                    chunk_id=f"{id_prefix}-{index:04d}",
                    chunk_type=chunk_type,
                    text=text,
                    performance=performance,
                    **{**base, "section": buffer_section},
                )
            )
            index += 1
            pending_overlap = _overlap_prefix(kept) if with_overlap else ""
        else:
            pending_overlap = ""
        buffer_parts = []

    for block in flat:
        if block.kind == "heading" and estimate_tokens(block.text) < MIN_ORPHAN_TOKENS:
            continue
        if estimate_tokens(block.text) < MIN_ORPHAN_TOKENS and block.kind != "table_row":
            continue

        if not buffer_parts:
            buffer_section = block.section or base["section"]

        piece = block.text
        piece_tokens = estimate_tokens(piece)
        projected = buffer_tokens() + piece_tokens + (1 if buffer_parts or pending_overlap else 0)

        if buffer_parts and projected > SOFT_MAX_TOKENS:
            flush(with_overlap=True)
            buffer_section = block.section or base["section"]
        elif buffer_parts and buffer_tokens() >= TARGET_MAX_TOKENS and projected > TARGET_MAX_TOKENS:
            flush(with_overlap=True)
            buffer_section = block.section or base["section"]

        if block.kind == "table_row" and buffer_parts and buffer_tokens() + piece_tokens > TARGET_MAX_TOKENS:
            flush(with_overlap=False)
            buffer_section = block.section or base["section"]

        buffer_parts.append(piece)
        if buffer_tokens() >= TARGET_MAX_TOKENS:
            flush(with_overlap=True)

    if buffer_parts:
        flush(with_overlap=False)
    elif pending_overlap:
        pending_overlap = ""

    return packed, index


def _chunk_amfi_nav_all(
    doc_dir: Path,
    data: dict,
    *,
    catalog: SchemeCatalog,
) -> tuple[list[Chunk], ChunkDocResult]:
    """Emit one Direct Growth NAV key_fact per catalog scheme from AMFI NAVAll.txt."""
    from app.ingest.nav_amfi import extract_scheme_navs

    doc_id = AMFI_NAV_DOC_ID
    meta_path = doc_dir / "meta.json"
    filename = "content.txt"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            filename = str(meta.get("filename") or filename)
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    content_path = doc_dir / filename
    if not content_path.is_file():
        return [], ChunkDocResult(
            doc_id=doc_id,
            skipped=True,
            skip_reason="missing NAVAll content",
            scoped=False,
            chunk_count=0,
            key_fact_count=0,
            prose_key_fact_count=0,
            performance_count=0,
        )

    text = content_path.read_text(encoding="utf-8", errors="replace")
    facts = extract_scheme_navs(text, catalog)
    source_url = data.get("source_url")
    fetched_at = data.get("fetched_at")
    chunks: list[Chunk] = []
    for index, fact in enumerate(facts, start=1):
        chunks.append(
            _make_chunk(
                chunk_id=f"{doc_id}-kf-{index:04d}",
                chunk_type="key_fact",
                text=fact.key_fact_text,
                doc_id=doc_id,
                doc_type=data.get("doc_type") or "nav_table",
                scheme_id=fact.scheme_id,
                scheme_name=fact.scheme_name,
                plan="direct",
                option="growth",
                amc=fact.amc,
                section="AMFI published NAV",
                source_url=source_url,
                as_of=fact.as_on,
                fetched_at=fetched_at,
                performance=False,
                attribute="nav",
                extraction="amfi_navall",
            )
        )

    if not chunks:
        return [], ChunkDocResult(
            doc_id=doc_id,
            skipped=True,
            skip_reason="no AMFI NAV rows matched catalog amfi_code values",
            scoped=False,
            chunk_count=0,
            key_fact_count=0,
            prose_key_fact_count=0,
            performance_count=0,
        )

    return chunks, ChunkDocResult(
        doc_id=doc_id,
        skipped=False,
        skip_reason=None,
        scoped=False,
        chunk_count=len(chunks),
        key_fact_count=len(chunks),
        prose_key_fact_count=0,
        performance_count=0,
    )


def chunk_document(
    doc_dir: Path,
    *,
    catalog: SchemeCatalog | None = None,
) -> tuple[list[Chunk], ChunkDocResult]:
    catalog = catalog or get_catalog()
    data = load_parsed(doc_dir)
    doc_id = str(data.get("doc_id") or doc_dir.name)
    doc_type = data.get("doc_type")
    scheme_id = data.get("scheme_id")
    source_url = data.get("source_url")
    as_of = data.get("as_of")
    fetched_at = data.get("fetched_at")
    scheme_name, plan, option, scheme_amc = _scheme_context(catalog, scheme_id)
    amc = data.get("amc") or scheme_amc

    if doc_id == AMFI_NAV_DOC_ID:
        return _chunk_amfi_nav_all(doc_dir, data, catalog=catalog)

    blocks = _blocks_from_parsed(data)
    scoped = False
    if doc_id == SILVER_FACTSHEET_DOC_ID:
        blocks = scope_silver_factsheet_blocks(blocks)
        scoped = True

    if not blocks:
        return [], ChunkDocResult(
            doc_id=doc_id,
            skipped=True,
            skip_reason="empty blocks after scoping" if scoped else "empty blocks",
            scoped=scoped,
            chunk_count=0,
            key_fact_count=0,
            prose_key_fact_count=0,
            performance_count=0,
        )

    if (
        len(blocks) <= THIN_BLOCK_LIMIT
        and _count_plan_facts(blocks) == 0
        and not _has_recoverable_prose_attrs(blocks)
    ):
        return [], ChunkDocResult(
            doc_id=doc_id,
            skipped=True,
            skip_reason="thin_or_empty",
            scoped=scoped,
            chunk_count=0,
            key_fact_count=0,
            prose_key_fact_count=0,
            performance_count=0,
        )

    blocks = rescue_performance_flags(blocks)

    base = {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "scheme_id": scheme_id,
        "scheme_name": scheme_name,
        "plan": plan,
        "option": option,
        "amc": amc,
        "source_url": source_url,
        "as_of": as_of,
        "fetched_at": fetched_at,
        "section": data.get("title") or doc_id,
    }

    chunks: list[Chunk] = []
    index = 1
    pipe_facts = _collect_pipe_facts(blocks)
    # For noisy multi-scheme silver PDF, suppress foreign plan pipes; page owns FAQ rows.
    if doc_id == SILVER_FACTSHEET_DOC_ID:
        pipe_facts = [
            fact
            for fact in pipe_facts
            if "silver" in (fact.section or "").lower() or "silver" in fact.row_text.lower()
        ]

    consumed_pipe_texts = {fact.row_text for fact in pipe_facts}
    # Also skip original unnormalized texts
    for block in blocks:
        if block.kind == "table_row" and parse_plan_fact_row(block.text):
            consumed_pipe_texts.add(block.text)

    for fact in pipe_facts:
        text = _prefixed_fact(scheme_name, fact.row_text)
        fact_as_of = resolve_key_fact_as_of(
            fact_text=fact.row_text,
            doc_type=str(doc_type) if doc_type else None,
            doc_as_of=str(as_of) if as_of else None,
            fetched_at=str(fetched_at) if fetched_at else None,
        )
        chunks.append(
            _make_chunk(
                chunk_id=f"{doc_id}-kf-{index:04d}",
                chunk_type="key_fact",
                text=text,
                performance=False,
                attribute=fact.attribute,
                extraction="pipe",
                **{
                    **base,
                    "plan": fact.plan_label.lower(),
                    "section": fact.section or base["section"],
                    "as_of": fact_as_of,
                },
            )
        )
        index += 1

    existing_direct_attrs = {
        fact.attribute
        for fact in pipe_facts
        if fact.plan_label.lower() == "direct" and fact.attribute in FAQ_ATTRIBUTES
    }
    # Prose FAQ extractors are for scheme factsheets/pages (esp. ICICI), not shared docs.
    prose_facts: list[_ProseFact] = []
    if scheme_id and scheme_id != "shared":
        prose_facts = _extract_prose_facts(blocks, existing_attributes=existing_direct_attrs)
    prose_count = 0
    for fact in prose_facts:
        text = _prefixed_fact(scheme_name, fact.row_text)
        fact_as_of = resolve_key_fact_as_of(
            fact_text=fact.row_text,
            doc_type=str(doc_type) if doc_type else None,
            doc_as_of=str(as_of) if as_of else None,
            fetched_at=str(fetched_at) if fetched_at else None,
        )
        chunks.append(
            _make_chunk(
                chunk_id=f"{doc_id}-kf-{index:04d}",
                chunk_type="key_fact",
                text=text,
                performance=False,
                attribute=fact.attribute,
                extraction="prose",
                **{
                    **base,
                    "plan": "direct",
                    "section": fact.section or base["section"],
                    "as_of": fact_as_of,
                },
            )
        )
        index += 1
        prose_count += 1

    direct_bundle_rows: list[str] = [
        fact.row_text for fact in pipe_facts if fact.plan_label.lower() == "direct"
    ]
    direct_bundle_rows.extend(fact.row_text for fact in prose_facts)
    if direct_bundle_rows:
        bundle_as_of = resolve_key_fact_as_of(
            fact_text="\n".join(direct_bundle_rows),
            doc_type=str(doc_type) if doc_type else None,
            doc_as_of=str(as_of) if as_of else None,
            fetched_at=str(fetched_at) if fetched_at else None,
        )
        chunks.append(
            _make_chunk(
                chunk_id=f"{doc_id}-kfb-0001",
                chunk_type="key_fact_bundle",
                text="\n".join(_prefixed_fact(scheme_name, row) for row in direct_bundle_rows),
                performance=False,
                attribute="bundle",
                extraction="pipe" if not prose_facts else "mixed",
                **{**base, "as_of": bundle_as_of},
            )
        )

    section_chunks, index = _pack_sections(
        blocks,
        performance=False,
        chunk_type="section_pack",
        base=base,
        id_prefix=f"{doc_id}-sec",
        start_index=index,
        skip_texts=consumed_pipe_texts,
    )
    chunks.extend(section_chunks)

    perf_chunks, _ = _pack_sections(
        blocks,
        performance=True,
        chunk_type="performance_pack",
        base=base,
        id_prefix=f"{doc_id}-perf",
        start_index=1,
        skip_texts=consumed_pipe_texts,
    )
    chunks.extend(perf_chunks)

    result = ChunkDocResult(
        doc_id=doc_id,
        skipped=False,
        skip_reason=None,
        scoped=scoped,
        chunk_count=len(chunks),
        key_fact_count=sum(1 for chunk in chunks if chunk.chunk_type == "key_fact"),
        prose_key_fact_count=prose_count,
        performance_count=sum(
            1 for chunk in chunks if chunk.performance or chunk.chunk_type == "performance_pack"
        ),
    )
    return chunks, result


def write_chunks(doc_dir: Path, chunks: list[Chunk]) -> Path:
    path = doc_dir / "chunks.json"
    payload = {
        "doc_id": doc_dir.name,
        "chunk_count": len(chunks),
        "chunks": [asdict(chunk) for chunk in chunks],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def chunk_all(
    *,
    settings: Settings | None = None,
    catalog: SchemeCatalog | None = None,
    doc_ids: set[str] | None = None,
) -> list[ChunkDocResult]:
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    raw_dir = raw_corpus_dir(settings)

    selected, skipped = select_docs_to_chunk(raw_dir)
    if doc_ids is not None:
        selected = [path for path in selected if path.name in doc_ids]
        # Explicit --doc-id should still attempt chunking even if pre-pass marked thin.
        forced = [item for item in skipped if item.doc_id in doc_ids]
        skipped = [item for item in skipped if item.doc_id not in doc_ids]
        for item in forced:
            doc_dir = raw_dir / item.doc_id
            if (doc_dir / "parsed.json").is_file():
                selected.append(doc_dir)
        requested_missing = doc_ids - {path.name for path in selected} - {item.doc_id for item in skipped}
        for doc_id in sorted(requested_missing):
            doc_dir = raw_dir / doc_id
            if (doc_dir / "parsed.json").is_file():
                selected.append(doc_dir)

    results: list[ChunkDocResult] = list(skipped)
    for item in skipped:
        print(f"SKIP  {item.doc_id}  {item.skip_reason}", file=sys.stderr)

    for doc_dir in selected:
        try:
            chunks, result = chunk_document(doc_dir, catalog=catalog)
            if result.skipped:
                print(f"SKIP  {result.doc_id}  {result.skip_reason}", file=sys.stderr)
                results.append(result)
                # Remove stale chunks.json for skipped docs
                stale = doc_dir / "chunks.json"
                if stale.is_file():
                    stale.unlink()
                continue
            out = write_chunks(doc_dir, chunks)
            result.chunks_path = str(out.relative_to(PROJECT_ROOT))
            print(
                f"OK  {result.doc_id}  chunks={result.chunk_count}  "
                f"key_facts={result.key_fact_count}  "
                f"prose_kf={result.prose_key_fact_count}  "
                f"perf={result.performance_count}"
                f"{'  scoped' if result.scoped else ''}  {result.chunks_path}"
            )
            results.append(result)
        except Exception as exc:  # noqa: BLE001
            print(f"SKIP  {doc_dir.name}  {exc}", file=sys.stderr)
            results.append(
                ChunkDocResult(
                    doc_id=doc_dir.name,
                    skipped=True,
                    skip_reason=str(exc),
                    scoped=False,
                    chunk_count=0,
                    key_fact_count=0,
                    prose_key_fact_count=0,
                    performance_count=0,
                )
            )

    # Clear chunks.json for docs skipped in pre-pass (thin twins, duplicates).
    skipped_ids = {item.doc_id for item in results if item.skipped}
    for doc_id in skipped_ids:
        stale = raw_dir / doc_id / "chunks.json"
        if stale.is_file():
            stale.unlink()

    # Per-scheme key-fact coverage (exit-gate visibility for thin-only schemes).
    scheme_key_facts: dict[str, int] = {}
    for doc_dir_name in {item.doc_id for item in results if not item.skipped}:
        chunks_path = raw_dir / doc_dir_name / "chunks.json"
        if not chunks_path.is_file():
            continue
        payload = json.loads(chunks_path.read_text(encoding="utf-8"))
        for chunk in payload.get("chunks") or []:
            scheme_id = chunk.get("scheme_id")
            if not scheme_id or scheme_id == "shared":
                continue
            if chunk.get("chunk_type") == "key_fact" and chunk.get("attribute") == "expense_ratio":
                if str(chunk.get("plan") or "").lower() == "direct":
                    scheme_key_facts[str(scheme_id)] = scheme_key_facts.get(str(scheme_id), 0) + 1

    schemes_missing_direct_expense = [
        scheme_id for scheme_id in EXPECTED_SCHEME_IDS if scheme_key_facts.get(scheme_id, 0) == 0
    ]

    report = {
        "chunked": [asdict(item) for item in results if not item.skipped],
        "skipped": [asdict(item) for item in results if item.skipped],
        "chunked_count": sum(1 for item in results if not item.skipped),
        "skipped_count": sum(1 for item in results if item.skipped),
        "total_chunks": sum(item.chunk_count for item in results if not item.skipped),
        "total_key_facts": sum(item.key_fact_count for item in results if not item.skipped),
        "total_prose_key_facts": sum(
            item.prose_key_fact_count for item in results if not item.skipped
        ),
        "schemes_with_direct_expense_key_fact": sorted(scheme_key_facts),
        "schemes_missing_direct_expense_key_fact": schemes_missing_direct_expense,
    }
    (raw_dir / "_chunk_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if schemes_missing_direct_expense:
        print(
            "Schemes missing Direct expense key_fact: "
            + ", ".join(schemes_missing_direct_expense),
            file=sys.stderr,
        )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chunk parsed corpus snapshots")
    parser.add_argument(
        "--doc-id",
        action="append",
        dest="doc_ids",
        help="Chunk only this doc_id (repeatable).",
    )
    args = parser.parse_args(argv)
    doc_ids = set(args.doc_ids) if args.doc_ids else None
    results = chunk_all(doc_ids=doc_ids)
    ok = sum(1 for item in results if not item.skipped)
    print(
        f"Chunk complete: {ok} document(s), "
        f"{sum(item.chunk_count for item in results)} chunks."
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
