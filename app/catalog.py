"""Scheme catalog loader with Groww-only host validation."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from app.config import Settings, get_settings

# Fetchable evidence must be Groww (problemStatement option B).
REQUIRED_DOCUMENT_HOST_SUFFIXES = ("groww.in",)
# Legacy AMC / regulator hosts — never allow as evidence.
BLOCKED_DOCUMENT_HOST_SUFFIXES = (
    "hdfcfund.com",
    "icicipruamc.com",
    "kotakmf.com",
    "amfiindia.com",
    "sebi.gov.in",
)

# Exact product set from architecture.md / problemStatement.md (14 Direct Growth schemes).
EXPECTED_SCHEME_IDS: tuple[str, ...] = (
    "hdfc-mid-cap-direct-growth",
    "hdfc-small-cap-direct-growth",
    "hdfc-large-cap-direct-growth",
    "hdfc-silver-etf-fof-direct-growth",
    "hdfc-multi-cap-direct-growth",
    "icici-equity-income-direct-growth",
    "icici-liquid-direct-growth",
    "icici-aggressive-hybrid-direct-growth",
    "icici-retirement-pure-equity-direct-growth",
    "kotak-contra-direct-growth",
    "kotak-corporate-bond-direct-growth",
    "kotak-floater-short-term-direct-growth",
    "kotak-multi-cap-direct-growth",
    "kotak-pioneer-direct-growth",
)

EXPECTED_AMCS: tuple[str, ...] = ("hdfc", "icici", "kotak")

# Out-of-corpus AMCs / brands — short aliases like "large cap" must not claim these.
# ICICI and Kotak are in-corpus (problemStatement 14-scheme set); do not list them here.
_OTHER_AMC = re.compile(
    r"(?i)\b("
    r"nippon|sbi\b|axis|uti|"
    r"aditya\s+birla|mirae|parag\s+parikh|quant|"
    r"tata|dsp|franklin|invesco|edelweiss|bandhan|"
    r"canara|hsbc|motilal|zerodha"
    r")\b"
)


class CatalogError(ValueError):
    """Raised when the catalog or a URL violates corpus rules."""


@dataclass(frozen=True)
class CatalogDocument:
    doc_id: str
    doc_type: str
    url: str
    use_for: tuple[str, ...] = ()
    scheme_id: str | None = None
    amc: str | None = None


@dataclass(frozen=True)
class SchemeEntry:
    scheme_id: str
    scheme_name: str
    plan: str
    option: str
    amc: str
    aliases: tuple[str, ...]
    reference_url: str
    documents: tuple[CatalogDocument, ...]
    amfi_code: str | None = None


@dataclass(frozen=True)
class SchemeCatalog:
    amcs: tuple[str, ...]
    amc: str  # primary / default AMC for backwards compatibility
    amc_name: str
    schemes: tuple[SchemeEntry, ...]
    shared_documents: tuple[CatalogDocument, ...]
    allowlist_hosts: frozenset[str]
    # alias → one or more scheme_ids (e.g. bare "multi cap" → HDFC + Kotak)
    _alias_index: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)

    def list_schemes(self, amc: str | None = None) -> list[SchemeEntry]:
        if amc is None:
            return list(self.schemes)
        key = amc.strip().lower()
        return [scheme for scheme in self.schemes if scheme.amc == key]

    def get_scheme(self, scheme_id: str) -> SchemeEntry | None:
        for scheme in self.schemes:
            if scheme.scheme_id == scheme_id:
                return scheme
        return None

    def resolve_alias(self, text: str) -> str | None:
        """Return scheme_id if `text` matches a unique known alias."""
        key = _normalize_alias(text)
        ids = self._alias_index.get(key) or ()
        if len(ids) == 1:
            return ids[0]
        return None

    def detect_schemes(self, question: str) -> list[str]:
        """
        Find scheme_ids mentioned in a question.
        Longer aliases are matched first; overlapping shorter aliases are skipped
        so "HDFC Multi Cap" does not also fire bare "multi cap" → Kotak.
        Bare colliding aliases (e.g. "multi cap" alone) can return multiple ids.
        Mentions of an out-of-corpus AMC return no hits so the ask path can abstain.
        """
        if _OTHER_AMC.search(question or ""):
            return []
        normalized = f" {_normalize_alias(question)} "
        hits: list[str] = []
        seen: set[str] = set()
        covered = [False] * len(normalized)
        aliases = sorted(self._alias_index.items(), key=lambda item: len(item[0]), reverse=True)
        for alias, scheme_ids in aliases:
            needle = f" {alias} "
            start = 0
            while True:
                idx = normalized.find(needle, start)
                if idx < 0:
                    break
                end = idx + len(needle)
                # Interior of the alias (exclude flanking spaces) already claimed?
                if any(covered[i] for i in range(idx + 1, end - 1)):
                    start = idx + 1
                    continue
                for scheme_id in scheme_ids:
                    if scheme_id not in seen:
                        hits.append(scheme_id)
                        seen.add(scheme_id)
                for i in range(idx, end):
                    covered[i] = True
                start = end
        return hits

    def get_factsheet_url(self, scheme_id: str) -> str | None:
        scheme = self.get_scheme(scheme_id)
        if scheme is None:
            return None
        for doc in scheme.documents:
            if doc.doc_type == "factsheet":
                return doc.url
        return None

    def get_scheme_page_url(self, scheme_id: str) -> str | None:
        scheme = self.get_scheme(scheme_id)
        if scheme is None:
            return None
        for doc in scheme.documents:
            if doc.doc_type == "scheme_page":
                return doc.url
        return None

    def get_shared_document(
        self,
        use_for: str,
        *,
        amc: str | None = None,
    ) -> CatalogDocument | None:
        amc_key = amc.strip().lower() if amc else None
        for doc in self.shared_documents:
            if use_for not in doc.use_for:
                continue
            if amc_key is None:
                return doc
            if (doc.amc or "").lower() == amc_key:
                return doc
        return None

    def get_amc_statement_url(self, amc: str) -> str | None:
        """Official investor-services URL for statement / capital-gains instructions."""
        doc = self.get_shared_document("statement_download", amc=amc)
        if doc is None:
            doc = self.get_shared_document("capital_gains_report", amc=amc)
        return doc.url if doc else None

    def get_refusal_education_url(self) -> str | None:
        doc = self.get_shared_document("refusal_citation")
        return doc.url if doc else None

    def get_pii_education_url(self) -> str | None:
        doc = self.get_shared_document("pii_citation")
        return doc.url if doc else None

    def iter_fetchable_documents(self) -> list[CatalogDocument]:
        docs: list[CatalogDocument] = []
        for scheme in self.schemes:
            for doc in scheme.documents:
                docs.append(
                    CatalogDocument(
                        doc_id=doc.doc_id,
                        doc_type=doc.doc_type,
                        url=doc.url,
                        use_for=doc.use_for,
                        scheme_id=scheme.scheme_id,
                        amc=scheme.amc,
                    )
                )
        docs.extend(self.shared_documents)
        return docs


def load_allowlist(path: Path) -> frozenset[str]:
    if not path.is_file():
        raise CatalogError(f"Allowlist not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    hosts = data.get("hosts")
    if not isinstance(hosts, list) or not hosts:
        raise CatalogError("Allowlist must contain a non-empty 'hosts' list")
    return frozenset(str(host).strip().lower() for host in hosts if str(host).strip())


def host_of(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise CatalogError(f"Invalid URL (expected http/https with host): {url}")
    return parsed.netloc.lower()


def _host_matches_suffix(host: str, suffix: str) -> bool:
    host = host.lower()
    suffix = suffix.lower()
    return host == suffix or host.endswith(f".{suffix}")


def is_blocked_document_host(host: str) -> bool:
    return any(_host_matches_suffix(host, suffix) for suffix in BLOCKED_DOCUMENT_HOST_SUFFIXES)


def is_required_document_host(host: str) -> bool:
    return any(_host_matches_suffix(host, suffix) for suffix in REQUIRED_DOCUMENT_HOST_SUFFIXES)


def assert_fetchable_url(url: str, allowlist_hosts: frozenset[str]) -> str:
    """
    Validate that a document URL may be fetched.
    Groww-only corpus: require Groww host, allowlist membership, and reject AMC/regulator hosts.
    Returns the normalized host on success.
    """
    host = host_of(url)
    if is_blocked_document_host(host):
        raise CatalogError(f"Blocked non-Groww evidence host for documents: {host} ({url})")
    if not is_required_document_host(host):
        raise CatalogError(f"Document host must be Groww: {host} ({url})")
    if host not in allowlist_hosts:
        raise CatalogError(f"Host not on source allowlist: {host} ({url})")
    return host


def _normalize_alias(text: str) -> str:
    # Strip punctuation so "Large Cap?" still matches alias "large cap".
    cleaned = re.sub(r"[^\w\s]", " ", text.lower().replace("-", " "))
    return " ".join(cleaned.split())


def _parse_document(raw: dict[str, Any], *, default_scheme_id: str | None = None) -> CatalogDocument:
    try:
        doc_id = str(raw["doc_id"])
        doc_type = str(raw["doc_type"])
        url = str(raw["url"])
    except KeyError as exc:
        raise CatalogError(f"Document missing required field: {exc}") from exc
    use_for = tuple(str(item) for item in (raw.get("use_for") or []))
    scheme_id = str(raw["scheme_id"]) if raw.get("scheme_id") else default_scheme_id
    amc = str(raw["amc"]).strip().lower() if raw.get("amc") else None
    return CatalogDocument(
        doc_id=doc_id,
        doc_type=doc_type,
        url=url,
        use_for=use_for,
        scheme_id=scheme_id,
        amc=amc,
    )


def _parse_scheme(raw: dict[str, Any]) -> SchemeEntry:
    try:
        scheme_id = str(raw["scheme_id"])
        scheme_name = str(raw["scheme_name"])
        plan = str(raw["plan"])
        option = str(raw["option"])
        amc = str(raw["amc"]).strip().lower()
        reference_url = str(raw["reference_url"])
        documents_raw = raw["documents"]
    except KeyError as exc:
        raise CatalogError(f"Scheme missing required field: {exc}") from exc

    if amc not in EXPECTED_AMCS:
        raise CatalogError(f"Scheme {scheme_id} has unknown amc={amc!r}")

    if not isinstance(documents_raw, list) or not documents_raw:
        raise CatalogError(f"Scheme {scheme_id} must list at least one document")

    aliases = tuple(str(item) for item in (raw.get("aliases") or []))
    documents = tuple(_parse_document(doc, default_scheme_id=scheme_id) for doc in documents_raw)
    amfi_raw = raw.get("amfi_code")
    amfi_code = str(amfi_raw).strip() if amfi_raw not in (None, "") else None
    if amfi_code is not None and not amfi_code.isdigit():
        raise CatalogError(f"Scheme {scheme_id} has invalid amfi_code={amfi_code!r}")
    return SchemeEntry(
        scheme_id=scheme_id,
        scheme_name=scheme_name,
        plan=plan,
        option=option,
        amc=amc,
        aliases=aliases,
        reference_url=reference_url,
        documents=documents,
        amfi_code=amfi_code,
    )


def load_catalog(
    catalog_path: Path | None = None,
    allowlist_path: Path | None = None,
    settings: Settings | None = None,
) -> SchemeCatalog:
    settings = settings or get_settings()
    catalog_path = catalog_path or settings.scheme_catalog_path
    allowlist_path = allowlist_path or settings.source_allowlist_path

    if not catalog_path.is_file():
        raise CatalogError(f"Scheme catalog not found: {catalog_path}")

    allowlist_hosts = load_allowlist(allowlist_path)
    data = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) or {}

    schemes_raw = data.get("schemes")
    if not isinstance(schemes_raw, list) or not schemes_raw:
        raise CatalogError("Catalog must contain a non-empty 'schemes' list")

    schemes = tuple(_parse_scheme(item) for item in schemes_raw)
    scheme_ids = tuple(scheme.scheme_id for scheme in schemes)
    if len(scheme_ids) != len(set(scheme_ids)):
        raise CatalogError("Catalog contains duplicate scheme_id values")
    missing = [sid for sid in EXPECTED_SCHEME_IDS if sid not in scheme_ids]
    extra = [sid for sid in scheme_ids if sid not in EXPECTED_SCHEME_IDS]
    if missing or extra:
        raise CatalogError(
            "Catalog scheme set must match the 14-scheme product boundary; "
            f"missing={missing or []}, extra={extra or []}"
        )

    shared_raw = data.get("shared_documents") or []
    if not isinstance(shared_raw, list):
        raise CatalogError("'shared_documents' must be a list")
    shared_documents = tuple(
        _parse_document(item, default_scheme_id="shared") for item in shared_raw
    )

    amcs_raw = data.get("amcs")
    if isinstance(amcs_raw, list) and amcs_raw:
        amcs = tuple(str(item).strip().lower() for item in amcs_raw)
    else:
        amcs = tuple(sorted({scheme.amc for scheme in schemes}))
    if set(amcs) != set(EXPECTED_AMCS):
        raise CatalogError(f"Catalog amcs must be {EXPECTED_AMCS}, got {amcs}")

    for amc in EXPECTED_AMCS:
        if not any(scheme.amc == amc for scheme in schemes):
            raise CatalogError(f"Catalog has no schemes for amc={amc}")

    if not any("refusal_citation" in doc.use_for for doc in shared_documents):
        raise CatalogError("Missing shared Groww refusal_citation document")
    if not any("pii_citation" in doc.use_for for doc in shared_documents):
        raise CatalogError("Missing shared Groww pii_citation document")

    catalog = SchemeCatalog(
        amcs=amcs,
        amc=str(data.get("amc") or amcs[0]),
        amc_name=str(data.get("amc_name") or "Multi-AMC Mutual Fund FAQ"),
        schemes=schemes,
        shared_documents=shared_documents,
        allowlist_hosts=allowlist_hosts,
    )

    # Every fetchable document (scheme pages + shared refusal/PII) must be Groww.
    for doc in catalog.iter_fetchable_documents():
        assert_fetchable_url(doc.url, allowlist_hosts)

    for scheme in catalog.schemes:
        if "groww.in" not in scheme.reference_url.lower():
            raise CatalogError(
                f"reference_url for {scheme.scheme_id} must be the Groww product URL"
            )
        if not scheme.documents:
            raise CatalogError(f"Scheme {scheme.scheme_id} has no documents")
        if scheme.documents[0].url.rstrip("/") != scheme.reference_url.rstrip("/"):
            raise CatalogError(
                f"Scheme {scheme.scheme_id} document URL must match reference_url"
            )

    alias_index: dict[str, list[str]] = {}
    for scheme in catalog.schemes:
        for alias in (scheme.scheme_name, scheme.scheme_id, *scheme.aliases):
            key = _normalize_alias(alias)
            bucket = alias_index.setdefault(key, [])
            if scheme.scheme_id not in bucket:
                bucket.append(scheme.scheme_id)
    object.__setattr__(
        catalog,
        "_alias_index",
        {key: tuple(ids) for key, ids in alias_index.items()},
    )
    return catalog


@lru_cache
def get_catalog() -> SchemeCatalog:
    return load_catalog()


def run_phase1_exit_gate() -> int:
    """CLI checks for implementation-plan Phase 1 exit gate."""
    catalog = load_catalog()
    print(f"schemes={len(catalog.schemes)} amcs={list(catalog.amcs)}")
    by_amc = {amc: len(catalog.list_schemes(amc)) for amc in catalog.amcs}
    print(f"by_amc={by_amc}")

    for doc in catalog.iter_fetchable_documents():
        assert_fetchable_url(doc.url, catalog.allowlist_hosts)
        if "groww.in" not in doc.url.lower():
            raise CatalogError(f"Non-Groww found in fetchable docs: {doc.doc_id}")

    try:
        assert_fetchable_url("https://example.com/x", catalog.allowlist_hosts)
    except CatalogError:
        print("reject_unknown_host=ok")
    else:
        raise CatalogError("expected unknown host to raise")

    try:
        assert_fetchable_url(
            "https://www.hdfcfund.com/explore/mutual-funds/hdfc-mid-cap-fund/direct",
            catalog.allowlist_hosts,
        )
    except CatalogError:
        print("reject_amc_host=ok")
    else:
        raise CatalogError("expected AMC host to raise")

    assert_fetchable_url(
        "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
        catalog.allowlist_hosts,
    )
    print("accept_groww=ok")

    hdfc_mc = catalog.resolve_alias("HDFC Multi Cap")
    kotak_mc = catalog.resolve_alias("Kotak Multi Cap")
    bare = catalog.detect_schemes("What is the expense ratio of multi cap?")
    print(f"alias_hdfc_multi_cap={hdfc_mc}")
    print(f"alias_kotak_multi_cap={kotak_mc}")
    print(f"bare_multi_cap={bare}")
    if hdfc_mc != "hdfc-multi-cap-direct-growth":
        raise CatalogError("HDFC Multi Cap alias failed")
    if kotak_mc != "kotak-multi-cap-direct-growth":
        raise CatalogError("Kotak Multi Cap alias failed")
    if set(bare) != {"hdfc-multi-cap-direct-growth", "kotak-multi-cap-direct-growth"}:
        raise CatalogError("bare multi cap must hit both HDFC and Kotak")

    refusal = catalog.get_refusal_education_url()
    if not refusal or "groww.in" not in refusal.lower():
        raise CatalogError("refusal citation must be a Groww URL")
    print(f"refusal_citation={refusal}")

    print("phase1_exit_gate=PASS")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run_phase1_exit_gate())
    except CatalogError as exc:
        print(f"phase1_exit_gate=FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
