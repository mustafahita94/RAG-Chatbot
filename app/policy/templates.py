"""Fixed response templates (architecture §8.7). No chat model required."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.catalog import SchemeCatalog, get_catalog
from app.config import Settings, get_settings

DISCLAIMER = "Facts-only. No investment advice."

REFUSAL_SENTENCE = (
    "This assistant shares published scheme facts only and does not suggest what to buy "
    "or which scheme is better. You can ask about a single fact such as expense ratio, "
    "exit load, or minimum SIP."
)

PERFORMANCE_SENTENCE = (
    "This assistant does not calculate or compare returns. "
    "Published performance for {scheme} is on the Groww scheme page linked below."
)

ABSTAIN_SENTENCE = (
    "The official documents indexed for this assistant do not state that fact. "
    "The scheme's official page is linked below."
)

ABSTAIN_NO_SCHEME_SENTENCE = (
    "The official documents indexed for this assistant do not state that fact."
)

OUT_OF_SCOPE_SENTENCE = (
    "That scheme is not among the 14 Direct Growth schemes this assistant indexes "
    "(HDFC, ICICI Prudential, and Kotak). Ask about one covered scheme and one fact "
    "such as expense ratio, exit load, or minimum SIP."
)

UNSUPPORTED_NAV_SENTENCE = (
    "This assistant does not provide live or current NAV. "
    "Ask about a published scheme fact such as expense ratio, exit load, or minimum SIP."
)

STATEMENT_NEEDS_AMC_SENTENCE = (
    "This assistant does not cover statement or capital-gains download steps. "
    "Ask about a published scheme fact such as expense ratio, exit load, or minimum SIP."
)

ELSS_OUT_OF_CORPUS_SENTENCE = (
    "This assistant does not cover ELSS lock-in rules. "
    "Ask about a published scheme fact such as expense ratio, exit load, or minimum SIP."
)

PII_SENTENCE = (
    "Please do not share PAN, Aadhaar, account numbers, OTPs, email addresses, "
    "or phone numbers here. This assistant only answers general questions about "
    "published scheme facts."
)


@dataclass(frozen=True)
class TemplateResponse:
    kind: str
    sentences: list[str]
    citation: str
    last_updated: str
    disclaimer: str = DISCLAIMER
    scheme_id: str | None = None
    attribute: str | None = None


def _corpus_raw_dir(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    return Path(settings.corpus_dir) / "raw"


@lru_cache
def _normalize_snapshot_date(value: str) -> str:
    """Keep ISO YYYY-MM-DD; otherwise return the full human date (do not slice)."""
    text = str(value).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    # Prefer date-only prefix from ISO timestamps.
    if "T" in text and len(text) >= 10 and text[4] == "-":
        return text[:10]
    return text


def _doc_snapshot_date(doc_id: str, corpus_raw: str) -> str | None:
    """Prefer as_of from parsed.json, else fetched_at from meta.json."""
    base = Path(corpus_raw) / doc_id
    parsed_path = base / "parsed.json"
    if parsed_path.is_file():
        try:
            data = json.loads(parsed_path.read_text(encoding="utf-8"))
            as_of = data.get("as_of")
            if as_of:
                return _normalize_snapshot_date(str(as_of))
            fetched = data.get("fetched_at")
            if fetched:
                return _normalize_snapshot_date(str(fetched))
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    meta_path = base / "meta.json"
    if meta_path.is_file():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            fetched = data.get("fetched_at")
            if fetched:
                return _normalize_snapshot_date(str(fetched))
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return None


def snapshot_date_for_doc(doc_id: str | None, settings: Settings | None = None) -> str:
    if not doc_id:
        return ""
    settings = settings or get_settings()
    return _doc_snapshot_date(doc_id, str(_corpus_raw_dir(settings))) or ""


def snapshot_date_for_url(
    url: str,
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
) -> str:
    """Resolve last_updated from the catalog document whose URL matches."""
    catalog = catalog or get_catalog()
    settings = settings or get_settings()
    if not url:
        return ""
    for doc in catalog.iter_fetchable_documents():
        if doc.url == url:
            return snapshot_date_for_doc(doc.doc_id, settings=settings)
    return ""


def refusal_template(
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
) -> TemplateResponse:
    catalog = catalog or get_catalog()
    settings = settings or get_settings()
    doc = catalog.get_shared_document("refusal_citation")
    citation = doc.url if doc else (catalog.get_refusal_education_url() or "")
    last_updated = snapshot_date_for_doc(doc.doc_id if doc else None, settings=settings)
    return TemplateResponse(
        kind="refusal",
        sentences=[REFUSAL_SENTENCE],
        citation=citation,
        last_updated=last_updated,
    )


def performance_template(
    scheme_id: str | None = None,
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
) -> TemplateResponse:
    catalog = catalog or get_catalog()
    settings = settings or get_settings()
    scheme = catalog.get_scheme(scheme_id) if scheme_id else None
    scheme_label = scheme.scheme_name if scheme else "the scheme"

    citation = ""
    doc_id: str | None = None
    if scheme_id:
        for doc in scheme.documents if scheme else ():
            if doc.doc_type == "factsheet":
                citation = doc.url
                doc_id = doc.doc_id
                break
        if not citation and scheme:
            for doc in scheme.documents:
                if doc.doc_type == "scheme_page":
                    citation = doc.url
                    doc_id = doc.doc_id
                    break
            if not citation:
                citation = scheme.reference_url
    if not citation:
        edu = catalog.get_shared_document("refusal_citation")
        citation = edu.url if edu else ""
        doc_id = edu.doc_id if edu else None

    return TemplateResponse(
        kind="performance",
        sentences=[PERFORMANCE_SENTENCE.format(scheme=scheme_label)],
        citation=citation,
        last_updated=snapshot_date_for_doc(doc_id, settings=settings),
        scheme_id=scheme_id,
    )


def abstain_template(
    scheme_id: str | None = None,
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
    *,
    reason: str = "missing_fact",
) -> TemplateResponse:
    """
    reason:
      missing_fact — indexed docs lack the asked fact (prefer scheme page citation)
      out_of_scope — scheme / brand outside the 14-scheme catalog
      unsupported_nav — live / current NAV is an explicit non-goal
      statement_needs_amc — statement / capital-gains (out of Groww-only corpus)
      elss_out_of_corpus — ELSS lock-in (out of Groww-only corpus)
    """
    catalog = catalog or get_catalog()
    settings = settings or get_settings()
    citation = ""
    doc_id: str | None = None

    if scheme_id and scheme_id != "shared":
        scheme = catalog.get_scheme(scheme_id)
        if scheme:
            for doc in scheme.documents:
                if doc.doc_type == "scheme_page":
                    citation = doc.url
                    doc_id = doc.doc_id
                    break
            if not citation:
                for doc in scheme.documents:
                    if doc.doc_type == "factsheet":
                        citation = doc.url
                        doc_id = doc.doc_id
                        break
    if not citation:
        edu = catalog.get_shared_document("refusal_citation")
        citation = edu.url if edu else (catalog.get_refusal_education_url() or "")
        doc_id = edu.doc_id if edu else None

    if reason == "out_of_scope":
        sentence = OUT_OF_SCOPE_SENTENCE
    elif reason == "unsupported_nav":
        sentence = UNSUPPORTED_NAV_SENTENCE
    elif reason == "statement_needs_amc":
        sentence = STATEMENT_NEEDS_AMC_SENTENCE
    elif reason == "elss_out_of_corpus":
        sentence = ELSS_OUT_OF_CORPUS_SENTENCE
    elif scheme_id and scheme_id != "shared" and citation and "groww.in" in citation.lower():
        sentence = ABSTAIN_SENTENCE
    elif scheme_id and scheme_id != "shared" and citation:
        sentence = ABSTAIN_SENTENCE
    else:
        sentence = ABSTAIN_NO_SCHEME_SENTENCE

    return TemplateResponse(
        kind="abstain",
        sentences=[sentence],
        citation=citation,
        last_updated=snapshot_date_for_doc(doc_id, settings=settings),
        scheme_id=scheme_id,
    )


def pii_template(
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
) -> TemplateResponse:
    catalog = catalog or get_catalog()
    settings = settings or get_settings()
    doc = catalog.get_shared_document("pii_citation")
    citation = doc.url if doc else (catalog.get_pii_education_url() or "")
    last_updated = snapshot_date_for_doc(doc.doc_id if doc else None, settings=settings)
    return TemplateResponse(
        kind="pii",
        sentences=[PII_SENTENCE],
        citation=citation,
        last_updated=last_updated,
    )
