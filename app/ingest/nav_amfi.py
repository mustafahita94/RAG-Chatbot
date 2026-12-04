"""Parse AMFI NAVAll.txt into Direct Growth NAV key facts for catalog schemes."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.catalog import SchemeCatalog

# Scheme Code;ISIN1;ISIN2;Scheme Name;Plan;Option/type;NAV;Date
_NAV_LINE = re.compile(
    r"^(?P<code>\d+);(?P<isin1>[^;]*);(?P<isin2>[^;]*);(?P<name>[^;]+);"
    r"(?P<plan>[^;]+);(?P<option>[^;]+);(?P<nav>[0-9]+(?:\.[0-9]+)?);(?P<date>[0-9]{2}-[A-Za-z]{3}-[0-9]{4})\s*$"
)

_DIRECT = re.compile(r"(?i)\bdirect\b")
_GROWTHISH = re.compile(r"(?i)\b(growth|cumulative)\b")
_IDCW = re.compile(r"(?i)\b(idcw|dividend)\b")


@dataclass(frozen=True)
class AmfiNavFact:
    scheme_id: str
    scheme_name: str
    amc: str
    amfi_code: str
    nav: str
    as_on: str
    source_line: str

    @property
    def pipe_row(self) -> str:
        return f"NAV | Direct | Rs. {self.nav} as on {self.as_on}"

    @property
    def key_fact_text(self) -> str:
        return f"{self.scheme_name} — {self.pipe_row}"


def _is_direct_growth_row(plan: str, option: str) -> bool:
    blob = f"{plan} {option}"
    if not _DIRECT.search(blob):
        return False
    if _IDCW.search(blob):
        return False
    return bool(_GROWTHISH.search(blob))


def extract_scheme_navs(navall_text: str, catalog: SchemeCatalog) -> list[AmfiNavFact]:
    """
    Match AMFI scheme codes from the catalog to Direct Growth (or Cumulative) rows.
    Returns one fact per matched scheme_id (first matching growth row wins).
    """
    by_code: dict[str, AmfiNavFact] = {}
    code_to_scheme = {
        scheme.amfi_code: scheme
        for scheme in catalog.schemes
        if scheme.amfi_code
    }
    if not code_to_scheme:
        return []

    for raw_line in navall_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("Scheme Code") or ";" not in line:
            continue
        match = _NAV_LINE.match(line)
        if not match:
            continue
        code = match.group("code")
        scheme = code_to_scheme.get(code)
        if scheme is None or code in by_code:
            continue
        if not _is_direct_growth_row(match.group("plan"), match.group("option")):
            continue
        by_code[code] = AmfiNavFact(
            scheme_id=scheme.scheme_id,
            scheme_name=scheme.scheme_name,
            amc=scheme.amc,
            amfi_code=code,
            nav=match.group("nav"),
            as_on=match.group("date"),
            source_line=line,
        )

    # Stable order: catalog scheme order.
    facts: list[AmfiNavFact] = []
    for scheme in catalog.schemes:
        if not scheme.amfi_code:
            continue
        fact = by_code.get(scheme.amfi_code)
        if fact:
            facts.append(fact)
    return facts
