"""Parse fetched HTML/PDF snapshots into structured content blocks.

Produces ``corpus/raw/<doc_id>/parsed.json`` with title, optional ``as_of``,
and ordered blocks (headings, paragraphs, table rows). Table cells are
serialized as ``Expense ratio | Direct | 0.78%`` so Direct figures stay
distinct from Regular / IDCW. Return/CAGR/rank sections are flagged
``performance: true``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path

from bs4 import BeautifulSoup, Tag
from pypdf import PdfReader

from app.config import PROJECT_ROOT, Settings, get_settings
from app.ingest.fetch import raw_corpus_dir

PERFORMANCE_HEADING_RE = re.compile(
    r"\b("
    r"historical (?:nav|performance)|benchmark performance|"
    r"scheme performance|nav and historical performance|"
    r"performance summary|trailing returns?|"
    r"scheme returns?|cagr|xirr|rank(?:ing)?"
    r")\b",
    re.IGNORECASE,
)
PERFORMANCE_LINE_RE = re.compile(
    r"\b("
    r"cagr|xirr|annuali[sz]ed return|scheme returns?\s*\(%\)|"
    r"benchmark returns?\s*\(%\)|additional benchmark|"
    r"performance summary|trailing returns?"
    r")\b",
    re.IGNORECASE,
)

AS_OF_PATTERNS = [
    re.compile(
        r"\b(?:as on|as of|data as on|nav\s*\(as on)\s*:?\s*"
        r"([0-3]?\d[\s/\-]+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[\s/\-,]+\d{2,4}"
        r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[\s/\-,]+\d{1,2},?\s*\d{2,4}"
        r"|[0-3]?\d[/\-.][01]?\d[/\-.]\d{2,4})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b([0-3]?\d\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{1,2},?\s+\d{4})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+\d{4})\b",
        re.IGNORECASE,
    ),
]

# "Regular: 0.55% Direct: 0.23%" (HDFC leaflets) and
# "Other : 0.83% p. a. Direct : 0.43% p. a." (ICICI factsheets).
PLAN_EXPENSE_LINE_RE = re.compile(
    r"(?:Regular|Other)\s*:?\s*([0-9]+(?:\.[0-9]+)?)\s*%?(?:\s*p\.?\s*a\.?)?\s*"
    r"Direct\s*:?\s*([0-9]+(?:\.[0-9]+)?)\s*%?(?:\s*p\.?\s*a\.?)?",
    re.IGNORECASE,
)
DIRECT_ONLY_EXPENSE_RE = re.compile(
    r"Expense\s*Ratio\s*\(\s*Direct\s*\)\s*:?\s*([0-9]+(?:\.[0-9]+)?)\s*%?",
    re.IGNORECASE,
)
KOTAK_UI_EXPENSE_RE = re.compile(
    r"Expense\s*Ratio\s*\*+\s*</div>\s*<div[^>]*>\s*([0-9]+(?:\.[0-9]+)?)\s*<",
    re.IGNORECASE,
)

BOILERPLATE_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "form",
    "button",
    "nav",
    "footer",
    "header",
}
BOILERPLATE_CLASS_RE = re.compile(
    r"(cookie|consent|newsletter|social-share|share-button|breadcrumb|navbar|"
    r"site-footer|header-menu|chatbot|whatsapp|modal|popup|cookie-banner|"
    r"promo-banner|ad-banner)",
    re.IGNORECASE,
)
BOILERPLATE_TEXT_RE = re.compile(
    r"^(cookie|accept all|reject all|share this|follow us|subscribe|"
    r"mutual fund investments are subject to market risks)",
    re.IGNORECASE,
)


@dataclass
class ContentBlock:
    kind: str  # heading | paragraph | table_row
    text: str
    section: str = ""
    performance: bool = False
    level: int | None = None
    page: int | None = None


@dataclass
class ParsedDocument:
    doc_id: str
    doc_type: str | None
    scheme_id: str | None
    amc: str | None
    source_url: str | None
    fetched_at: str | None
    content_hash: str | None
    title: str
    as_of: str | None
    blocks: list[ContentBlock] = field(default_factory=list)
    performance_block_count: int = 0

    def to_dict(self) -> dict:
        payload = asdict(self)
        return payload


def _clean_ws(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text).replace("\xa0", " ").strip()


def _join_cells(cells: list[str]) -> str:
    cleaned = [_clean_ws(cell) for cell in cells if _clean_ws(cell)]
    return " | ".join(cleaned)


def _is_performance_heading(text: str) -> bool:
    return bool(PERFORMANCE_HEADING_RE.search(text))


def _looks_performance_text(text: str) -> bool:
    return bool(PERFORMANCE_LINE_RE.search(text))


_MONTH_NUM = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


def parse_as_of_to_ymd(raw: str | None) -> tuple[int, int, int] | None:
    """Best-effort parse of document as_of / NAV date strings into (Y, M, D)."""
    if not raw:
        return None
    text = _clean_ws(str(raw))
    if not text:
        return None
    iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if iso:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    dmy = re.match(
        r"^(\d{1,2})[\s/\-]([A-Za-z]{3,9})[\s/\-,]+(\d{2,4})$",
        text,
        re.IGNORECASE,
    )
    if dmy:
        day = int(dmy.group(1))
        month = _MONTH_NUM.get(dmy.group(2).lower()[:3]) or _MONTH_NUM.get(dmy.group(2).lower())
        year = int(dmy.group(3))
        if year < 100:
            year += 2000
        if month:
            return year, month, day
    mdy = re.match(
        r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$",
        text,
        re.IGNORECASE,
    )
    if mdy:
        month = _MONTH_NUM.get(mdy.group(1).lower()[:3]) or _MONTH_NUM.get(mdy.group(1).lower())
        day = int(mdy.group(2))
        year = int(mdy.group(3))
        if month:
            return year, month, day
    # Month + year only → treat as first of month (weak signal).
    my = re.match(r"^([A-Za-z]{3,9})\s+(\d{4})$", text, re.IGNORECASE)
    if my:
        month = _MONTH_NUM.get(my.group(1).lower()[:3]) or _MONTH_NUM.get(my.group(1).lower())
        year = int(my.group(2))
        if month:
            return year, month, 1
    return None


def _extract_as_of(*texts: str) -> str | None:
    """Return the chronologically latest as-on/as-of date found in the texts."""
    blob = "\n".join(t for t in texts if t)
    candidates: list[tuple[tuple[int, int, int], str]] = []
    for pattern in AS_OF_PATTERNS:
        for match in pattern.finditer(blob):
            raw = _clean_ws(match.group(1))
            key = parse_as_of_to_ymd(raw)
            if key:
                candidates.append((key, raw))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def _expand_plan_expense_line(line: str) -> list[str] | None:
    match = PLAN_EXPENSE_LINE_RE.search(line)
    if match:
        regular = _normalize_percent(match.group(1).strip())
        direct = _normalize_percent(match.group(2).strip())
        return [
            f"Expense ratio | Regular | {regular}",
            f"Expense ratio | Direct | {direct}",
        ]
    direct_only = DIRECT_ONLY_EXPENSE_RE.search(line)
    if direct_only:
        return [f"Expense ratio | Direct | {_normalize_percent(direct_only.group(1))}"]
    return None


def _normalize_percent(value: str) -> str:
    value = _clean_ws(value)
    if value and not value.endswith("%") and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return f"{value}%"
    return value


def parse_html(
    html: str,
    *,
    prefer_direct_plan: bool = False,
    amc: str | None = None,
) -> tuple[str, list[ContentBlock], str | None]:
    soup = BeautifulSoup(html, "lxml")
    # Keep a raw copy for JSON-LD / Angular markup extraction before boilerplate strip.
    raw_soup = BeautifulSoup(html, "lxml")

    for tag in list(soup.find_all(BOILERPLATE_TAGS)):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        attrs = getattr(tag, "attrs", None) or {}
        classes = " ".join(attrs.get("class") or [])
        tag_id = attrs.get("id") or ""
        if BOILERPLATE_CLASS_RE.search(f"{classes} {tag_id}"):
            tag.decompose()

    title = ""
    if soup.title and soup.title.string:
        title = _clean_ws(soup.title.string)
    h1 = soup.find("h1")
    if h1:
        title = _clean_ws(h1.get_text(" ", strip=True)) or title

    root = soup.body or soup
    blocks: list[ContentBlock] = []
    section = title or "Document"
    performance_section = _is_performance_heading(section)
    seen_rows: set[str] = set()

    def add_block(kind: str, text: str, *, level: int | None = None) -> None:
        text = _clean_ws(text)
        if not text or BOILERPLATE_TEXT_RE.search(text):
            return
        if len(text) < 2:
            return
        if kind == "table_row":
            if text in seen_rows:
                return
            seen_rows.add(text)
        perf = performance_section or _looks_performance_text(text)
        blocks.append(
            ContentBlock(
                kind=kind,
                text=text,
                section=section,
                performance=perf,
                level=level,
            )
        )

    # Emit plan-tied fact rows from Direct scheme pages (card UI / JSON-LD / FAQ / Groww).
    if prefer_direct_plan:
        groww_rows = _extract_groww_structured_facts(html)
        for row in groww_rows:
            add_block("table_row", row)
        # Groww __NEXT_DATA__ facts are authoritative; skip brittle HTML/JSON-LD extractors
        # that duplicate NAV/TER with garbled prose ("… as on … is").
        if not groww_rows:
            for row in _extract_direct_page_fact_rows(soup, amc=amc):
                add_block("table_row", row)
            for row in _extract_kotak_structured_facts(raw_soup, html):
                add_block("table_row", row)

    for element in root.descendants:
        if not isinstance(element, Tag):
            continue
        name = element.name.lower()
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            text = _clean_ws(element.get_text(" ", strip=True))
            if not text:
                continue
            section = text
            performance_section = _is_performance_heading(text)
            add_block("heading", text, level=int(name[1]))
        elif name == "table":
            # Skip tables nested inside already-walked tables by only handling
            # when the parent chain does not already include another table above.
            if element.find_parent("table") is not None:
                continue
            for row_text in _iter_html_table_rows(element):
                expanded = _expand_plan_expense_line(row_text)
                if expanded:
                    for item in expanded:
                        add_block("table_row", item)
                else:
                    add_block("table_row", row_text)
        elif name in {"p", "li"}:
            # Avoid double-counting text inside tables/headings.
            if element.find_parent("table") is not None:
                continue
            if element.find_parent(["h1", "h2", "h3", "h4", "h5", "h6"]) is not None:
                continue
            text = _clean_ws(element.get_text(" ", strip=True))
            if not text:
                continue
            expanded = _expand_plan_expense_line(text)
            if expanded:
                for item in expanded:
                    add_block("table_row", item)
            else:
                add_block("paragraph", text)

    as_of = _extract_as_of(title, *[b.text for b in blocks])
    return title, blocks, as_of


def _iter_html_table_rows(table: Tag) -> list[str]:
    rows: list[str] = []
    for tr in table.find_all("tr"):
        cells = [
            _clean_ws(cell.get_text(" ", strip=True))
            for cell in tr.find_all(["th", "td"], recursive=False)
        ]
        if not cells:
            cells = [
                _clean_ws(cell.get_text(" ", strip=True))
                for cell in tr.find_all(["th", "td"])
            ]
        joined = _join_cells(cells)
        if joined:
            rows.append(joined)
    return rows


def _extract_direct_page_fact_rows(
    soup: BeautifulSoup,
    *,
    amc: str | None = None,
) -> list[str]:
    """Build Direct-plan fact rows from scheme page cards (HDFC-style layout)."""
    text = soup.get_text("\n", strip=True)
    rows: list[str] = []

    ter = re.search(
        r"to view the Total Expense Ratio\n([0-9]+(?:\.[0-9]+)?)",
        text,
        re.IGNORECASE,
    )
    if not ter:
        ter = re.search(
            r"\bTER\b\nTER\n[\s\S]{0,500}?\n([0-9]+(?:\.[0-9]+)?)\nLock in",
            text,
            re.IGNORECASE,
        )
    if ter:
        rows.append(f"Expense ratio (TER) | Direct | {_normalize_percent(ter.group(1))}")

    min_sip = re.search(
        r"\bMin(?:imum)?\s*SIP\b\n(₹\s*[0-9,]+|[0-9,]+)",
        text,
        re.IGNORECASE,
    )
    if min_sip:
        amount = _clean_ws(min_sip.group(1))
        if not amount.startswith("₹"):
            amount = f"₹ {amount}"
        rows.append(f"Minimum SIP | Direct | {amount}")

    risk = re.search(
        r"\bRiskometer\b\n(Very High|High|Moderately High|Moderate|Low to Moderate|Low)\b",
        text,
        re.IGNORECASE,
    )
    if risk:
        rows.append(f"Riskometer | Direct | {_clean_ws(risk.group(1))}")

    bench = re.search(
        r"\bBenchmark\b\nA benchmark is[\s\S]{0,300}?\n([A-Z0-9][^\n]{5,120}?Index[^\n]*)",
        text,
        re.IGNORECASE,
    )
    if bench:
        rows.append(f"Benchmark | Direct | {_clean_ws(bench.group(1))}")

    exit_load = re.search(
        r"(Exit Load of\s*[0-9]+(?:\.[0-9]+)?\s*%[^\n.]*(?:year|days)[^\n.]*)",
        text,
        re.IGNORECASE,
    )
    if exit_load:
        rows.append(f"Exit load | Direct | {_clean_ws(exit_load.group(1))}")

    # AMC-agnostic fallbacks for pages that print "Expense Ratio (Direct): x%"
    if not any(row.startswith("Expense ratio") for row in rows):
        direct_expense = DIRECT_ONLY_EXPENSE_RE.search(text)
        if direct_expense:
            rows.append(
                f"Expense ratio | Direct | {_normalize_percent(direct_expense.group(1))}"
            )

    _ = amc  # reserved for AMC-specific card layouts
    return rows


def _extract_groww_structured_facts(html: str) -> list[str]:
    """Pull Direct-plan facts from Groww ``__NEXT_DATA__`` / ``mfServerSideData``."""
    match = re.search(
        r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html,
        re.S,
    )
    if not match:
        return []
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return []

    data = (
        (payload.get("props") or {}).get("pageProps") or {}
    ).get("mfServerSideData")
    if not isinstance(data, dict):
        return []

    rows: list[str] = []

    # Groww UI "Expense ratio" is base_expense_ratio (ex-GST); prefer that for FAQ parity.
    base_er = data.get("base_expense_ratio")
    full_er = data.get("expense_ratio")
    er_value = base_er if base_er not in (None, "") else full_er
    if er_value not in (None, ""):
        rows.append(f"Expense ratio | Direct | {_normalize_percent(str(er_value))}")

    min_sip = data.get("min_sip_investment")
    if min_sip not in (None, ""):
        amount = str(min_sip).replace(",", "")
        rows.append(f"Minimum SIP | Direct | ₹ {amount}")

    exit_load = data.get("exit_load")
    if exit_load:
        rows.append(f"Exit load | Direct | {_clean_ws(str(exit_load))}")

    benchmark = data.get("benchmark_name") or data.get("benchmark")
    if benchmark:
        rows.append(f"Benchmark | Direct | {_clean_ws(str(benchmark))}")

    risk = None
    stats = data.get("return_stats")
    if isinstance(stats, list) and stats:
        risk = (stats[0] or {}).get("risk") if isinstance(stats[0], dict) else None
    if not risk:
        risk = data.get("nfo_risk")
    if risk:
        risk_text = _clean_ws(str(risk)).replace(" Riskometer", "")
        rows.append(f"Riskometer | Direct | {risk_text}")

    nav = data.get("nav")
    nav_date = data.get("nav_date")
    if nav not in (None, ""):
        nav_text = _clean_ws(str(nav))
        if nav_date:
            rows.append(
                f"NAV | Direct | Rs. {nav_text} as on {_clean_ws(str(nav_date))}"
            )
        else:
            rows.append(f"NAV | Direct | Rs. {nav_text}")

    aum = data.get("aum")
    if aum not in (None, ""):
        rows.append(f"Fund size (AUM) | Direct | ₹ {_clean_ws(str(aum))} Cr")

    return rows


def _extract_kotak_structured_facts(soup: BeautifulSoup, html: str) -> list[str]:
    """Pull Direct-plan facts from Kotak JSON-LD, FAQ answers, and TER UI rows."""
    rows: list[str] = []

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for fees in _walk_json_values(data, key="feesAndCommissionsSpecification"):
            fees_text = _clean_ws(str(fees))
            direct = DIRECT_ONLY_EXPENSE_RE.search(fees_text)
            if direct:
                rows.append(
                    f"Expense ratio | Direct | {_normalize_percent(direct.group(1))}"
                )
            exit_match = re.search(
                r"Exit\s*Load\s*:\s*(.+?)(?:\.\s*$|$)",
                fees_text,
                re.IGNORECASE,
            )
            if exit_match:
                rows.append(f"Exit load | Direct | {_clean_ws(exit_match.group(1))}")

        for entity in _walk_json_values(data, key="mainEntity"):
            if not isinstance(entity, list):
                entity = [entity]
            for item in entity:
                if not isinstance(item, dict):
                    continue
                question = _clean_ws(str(item.get("name") or ""))
                accepted = item.get("acceptedAnswer") or {}
                answer = _clean_ws(str((accepted or {}).get("text") or ""))
                if not question or not answer:
                    continue
                q_lower = question.lower()
                if "minimum sip" in q_lower or "sip and lump" in q_lower:
                    sip = re.search(
                        r"(?:SIP(?:\s+Minimum|\s+Purchase)?|Minimum\s+SIP)[^\d₹]*"
                        r"(₹?\s*[0-9][0-9,]*)",
                        answer,
                        re.IGNORECASE,
                    )
                    if sip:
                        amount = _clean_ws(sip.group(1))
                        if not amount.startswith("₹"):
                            amount = f"₹ {amount}"
                        rows.append(f"Minimum SIP | Direct | {amount}")
                if "exit load" in q_lower:
                    rows.append(f"Exit load | Direct | {answer}")

    ui_ter = KOTAK_UI_EXPENSE_RE.search(html)
    if ui_ter and not any(row.startswith("Expense ratio") for row in rows):
        rows.append(f"Expense ratio | Direct | {_normalize_percent(ui_ter.group(1))}")

    # Published Direct Growth NAV from Kotak scheme-page state / visible card.
    nav_match = re.search(
        r"nav&q;:&q;([0-9]+\.[0-9]+)&q;,&q;navDate&q;:&q;([^&]+)&q;",
        html,
    )
    if not nav_match:
        nav_match = re.search(
            r'"nav"\s*:\s*"([0-9]+\.[0-9]+)"\s*,\s*"navDate"\s*:\s*"([^"]+)"',
            html,
        )
    if not nav_match:
        plain = soup.get_text("\n", strip=True)
        nav_match = re.search(
            r"NAV\s*(?:as on|as of)?\s*([A-Za-z0-9, ]{6,24})\s*₹\s*([0-9]+\.[0-9]+)",
            plain,
            re.IGNORECASE,
        )
        if nav_match:
            rows.append(
                f"NAV | Direct | Rs. {nav_match.group(2)} as on {_clean_ws(nav_match.group(1))}"
            )
            nav_match = None
    if nav_match:
        rows.append(
            f"NAV | Direct | Rs. {nav_match.group(1)} as on {_clean_ws(nav_match.group(2))}"
        )

    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for row in rows:
        if row not in seen:
            seen.add(row)
            unique.append(row)
    return unique


def _walk_json_values(obj: object, *, key: str) -> list[object]:
    found: list[object] = []
    if isinstance(obj, dict):
        for k, value in obj.items():
            if k == key:
                found.append(value)
            found.extend(_walk_json_values(value, key=key))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_walk_json_values(item, key=key))
    return found


def parse_pdf(data: bytes) -> tuple[str, list[ContentBlock], str | None]:
    reader = PdfReader(BytesIO(data))
    blocks: list[ContentBlock] = []
    title = ""
    section = "Document"
    performance_section = False
    page_texts: list[str] = []

    for page_index, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        page_texts.append(raw)
        lines = [_clean_ws(line) for line in raw.splitlines()]
        lines = [line for line in lines if line]

        if page_index == 1:
            for line in lines[:8]:
                if len(line) > 5 and not line.lower().startswith("page "):
                    title = line
                    section = line
                    break

        # ICICI factsheets print Direct Growth NAV as a dated block.
        for nav_row in _extract_icici_nav_rows("\n".join(lines)):
            blocks.append(
                ContentBlock(
                    kind="table_row",
                    text=nav_row,
                    section=section or "NAV",
                    performance=False,
                    page=page_index,
                )
            )

        paragraph_buf: list[str] = []

        def flush_paragraph(page_no: int) -> None:
            nonlocal paragraph_buf
            if not paragraph_buf:
                return
            text = _clean_ws(" ".join(paragraph_buf))
            paragraph_buf = []
            if not text:
                return
            # ICICI leaflets often bury "Other : x% Direct : y%" inside a dense paragraph.
            expanded = _expand_plan_expense_line(text)
            if expanded:
                for item in expanded:
                    blocks.append(
                        ContentBlock(
                            kind="table_row",
                            text=item,
                            section=section,
                            performance=False,
                            page=page_no,
                        )
                    )
                # Keep remaining narrative without dropping the surrounding context.
                stripped = PLAN_EXPENSE_LINE_RE.sub(" ", text)
                stripped = DIRECT_ONLY_EXPENSE_RE.sub(" ", stripped)
                text = _clean_ws(stripped)
                if not text or len(text) < 12:
                    return
            perf = performance_section or _looks_performance_text(text)
            blocks.append(
                ContentBlock(
                    kind="paragraph",
                    text=text,
                    section=section,
                    performance=perf,
                    page=page_no,
                )
            )

        for line in lines:
            expanded = _expand_plan_expense_line(line)
            if expanded:
                flush_paragraph(page_index)
                for item in expanded:
                    blocks.append(
                        ContentBlock(
                            kind="table_row",
                            text=item,
                            section=section,
                            performance=False,
                            page=page_index,
                        )
                    )
                continue

            if _looks_like_table_row(line):
                flush_paragraph(page_index)
                row = _normalize_pdf_table_row(line)
                blocks.append(
                    ContentBlock(
                        kind="table_row",
                        text=row,
                        section=section,
                        performance=performance_section or _looks_performance_text(row),
                        page=page_index,
                    )
                )
                continue

            if _looks_like_heading(line):
                flush_paragraph(page_index)
                section = line
                performance_section = _is_performance_heading(line)
                blocks.append(
                    ContentBlock(
                        kind="heading",
                        text=line,
                        section=section,
                        performance=performance_section,
                        level=2,
                        page=page_index,
                    )
                )
                continue

            paragraph_buf.append(line)
            # Keep paragraphs bounded for later chunking.
            if sum(len(part) for part in paragraph_buf) > 500:
                flush_paragraph(page_index)

        flush_paragraph(page_index)

    as_of = _extract_as_of(title, *page_texts[:3])
    return title or "PDF Document", blocks, as_of


def _looks_like_heading(line: str) -> bool:
    if len(line) > 120:
        return False
    if _looks_like_table_row(line):
        return False
    if line.endswith("."):
        return False
    words = line.split()
    if len(words) <= 12 and (
        line.isupper()
        or _is_performance_heading(line)
        or re.match(
            r"^(HDFC|ICICI|Kotak|Fund|Scheme|Exit Load|Portfolio|Product|Riskometer)\b",
            line,
            re.I,
        )
    ):
        return True
    return False


def _looks_like_table_row(line: str) -> bool:
    if " | " in line:
        return True
    # Multiple whitespace-separated columns from PDF extractors.
    if re.search(r"\S+\s{2,}\S+\s{2,}\S+", line):
        return True
    if PLAN_EXPENSE_LINE_RE.search(line):
        return True
    return False


def _normalize_pdf_table_row(line: str) -> str:
    if " | " in line:
        return _clean_ws(line)
    parts = re.split(r"\s{2,}", line)
    return _join_cells(parts)


def _extract_icici_nav_rows(page_text: str) -> list[str]:
    """Direct Plan Growth NAV from ICICI factsheet 'NAV (As on ...)' blocks."""
    rows: list[str] = []
    for match in re.finditer(
        r"(?is)NAV\s*\(\s*As on\s*([^)]+?)\s*\)\s*:?(.*?)(?=Application Amount|\n\s*Equity Shares|\Z)",
        page_text,
    ):
        as_on = _clean_ws(match.group(1))
        body = match.group(2)
        direct = re.search(
            r"(?i)Direct Plan Growth Option\s*:?\s*(?:Rs\.?\s*)?([0-9]+(?:\.[0-9]+)?)",
            body,
        )
        if direct:
            rows.append(f"NAV | Direct | Rs. {direct.group(1)} as on {as_on}")
    if rows:
        return rows
    # Fallback when the Direct figure is on the same compressed line.
    for match in re.finditer(
        r"(?i)NAV\s*\(\s*As on\s*([^)]+?)\s*\)\s*:?[^\n]{0,200}?Direct Plan Growth Option\s*:?\s*(?:Rs\.?\s*)?([0-9]+(?:\.[0-9]+)?)",
        page_text,
    ):
        rows.append(
            f"NAV | Direct | Rs. {match.group(2)} as on {_clean_ws(match.group(1))}"
        )
    return rows


def parse_navall_text(text: str) -> tuple[str, list[ContentBlock], str | None]:
    """Lightweight parse for AMFI NAVAll.txt — chunk layer emits per-scheme key facts."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    dates = re.findall(r"\b([0-3]\d-[A-Za-z]{3}-[0-9]{4})\b", "\n".join(lines[-50:] + lines[:20]))
    as_of = dates[-1] if dates else None
    blocks = [
        ContentBlock(
            kind="paragraph",
            text=(
                "AMFI published daily NAV table (NAVAll). "
                f"Snapshot covers {len(lines)} rows."
            ),
            section="AMFI NAVAll",
            performance=False,
        )
    ]
    return "AMFI NAVAll", blocks, as_of


def load_raw_snapshot(doc_dir: Path) -> tuple[dict, bytes, str]:
    meta_path = doc_dir / "meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Missing meta.json in {doc_dir}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    filename = meta.get("filename")
    if not filename:
        raise FileNotFoundError(f"meta.json missing filename in {doc_dir}")
    content_path = doc_dir / filename
    if not content_path.is_file():
        raise FileNotFoundError(f"Missing content file {content_path}")
    return meta, content_path.read_bytes(), filename


def parse_snapshot(doc_dir: Path) -> ParsedDocument:
    meta, data, filename = load_raw_snapshot(doc_dir)
    suffix = Path(filename).suffix.lower()
    source_url = meta.get("source_url") or ""
    amc = meta.get("amc")
    scheme_id = str(meta.get("scheme_id") or "")
    prefer_direct = (
        "/direct" in source_url.lower()
        or "/dir-g" in source_url.lower()
        or "groww.in" in source_url.lower()
        or scheme_id.endswith("-direct-growth")
    )

    if suffix == ".pdf" or (meta.get("content_type") or "").startswith("application/pdf"):
        title, blocks, as_of = parse_pdf(data)
    elif suffix == ".txt" or (meta.get("content_type") or "").startswith("text/plain"):
        title, blocks, as_of = parse_navall_text(data.decode("utf-8", errors="replace"))
    else:
        html = data.decode("utf-8", errors="replace")
        title, blocks, as_of = parse_html(
            html,
            prefer_direct_plan=prefer_direct,
            amc=amc,
        )

    # Prefer document-stated as_of; leave None if absent (chunk layer uses fetched_at).
    parsed = ParsedDocument(
        doc_id=str(meta.get("doc_id") or doc_dir.name),
        doc_type=meta.get("doc_type"),
        scheme_id=meta.get("scheme_id"),
        amc=amc,
        source_url=meta.get("source_url"),
        fetched_at=meta.get("fetched_at"),
        content_hash=meta.get("content_hash"),
        title=title,
        as_of=as_of,
        blocks=blocks,
        performance_block_count=sum(1 for block in blocks if block.performance),
    )
    return parsed


def write_parsed(doc_dir: Path, parsed: ParsedDocument) -> Path:
    path = doc_dir / "parsed.json"
    path.write_text(
        json.dumps(parsed.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def parse_all(
    *,
    settings: Settings | None = None,
    doc_ids: set[str] | None = None,
    amcs: set[str] | None = None,
) -> list[ParsedDocument]:
    settings = settings or get_settings()
    raw_dir = raw_corpus_dir(settings)
    results: list[ParsedDocument] = []

    doc_dirs = sorted(
        path for path in raw_dir.iterdir() if path.is_dir() and (path / "meta.json").is_file()
    )
    if doc_ids is not None:
        doc_dirs = [path for path in doc_dirs if path.name in doc_ids]
    if amcs is not None:
        amc_keys = {item.strip().lower() for item in amcs}
        filtered: list[Path] = []
        for path in doc_dirs:
            meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
            amc = (meta.get("amc") or "").lower()
            if amc in amc_keys or (not amc and "shared" in amc_keys):
                filtered.append(path)
        doc_dirs = filtered

    for doc_dir in doc_dirs:
        try:
            parsed = parse_snapshot(doc_dir)
            out = write_parsed(doc_dir, parsed)
            rel = out.relative_to(PROJECT_ROOT)
            print(
                f"OK  {parsed.doc_id}  blocks={len(parsed.blocks)}  "
                f"performance={parsed.performance_block_count}  as_of={parsed.as_of!r}  {rel}"
            )
            results.append(parsed)
        except Exception as exc:  # noqa: BLE001 - CLI should continue on one bad doc
            print(f"SKIP  {doc_dir.name}  {exc}", file=sys.stderr)

    report = {
        "parsed_count": len(results),
        "documents": [
            {
                "doc_id": item.doc_id,
                "amc": item.amc,
                "blocks": len(item.blocks),
                "performance_block_count": item.performance_block_count,
                "as_of": item.as_of,
                "title": item.title,
            }
            for item in results
        ],
    }
    (raw_dir / "_parse_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse corpus/raw snapshots into structured parsed.json files",
    )
    parser.add_argument(
        "--doc-id",
        action="append",
        dest="doc_ids",
        help="Parse only this doc_id (repeatable). Default: all snapshots with meta.json.",
    )
    parser.add_argument(
        "--amc",
        action="append",
        dest="amcs",
        choices=["hdfc", "icici", "kotak", "shared"],
        help="Parse only this AMC (or shared). Repeatable.",
    )
    args = parser.parse_args(argv)
    doc_ids = set(args.doc_ids) if args.doc_ids else None
    amcs = set(args.amcs) if args.amcs else None
    results = parse_all(doc_ids=doc_ids, amcs=amcs)
    print(f"Parse complete: {len(results)} document(s).")
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
