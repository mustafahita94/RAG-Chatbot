"""Output validator for factual answers (architecture §8.6)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.catalog import SchemeCatalog, get_catalog
from app.rag.prompts import MODEL_ABSTAIN_SENTENCE
from app.rag.retrieve import RetrievedPassage

_BANNED_PHRASES = (
    "you should",
    "i recommend",
    "consider investing",
    "better fund",
    "expected return",
    "you could earn",
    "outperform",
)

# End a sentence only when .!? is followed by whitespace or EOS — keeps 0.73% intact.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])(?:\s+|$)")
# Protect currency / title abbreviations so "Rs. 99" is one sentence, not two.
_ABBREV_DOT = re.compile(r"\b(Rs|Mr|Mrs|Ms|Dr|No|vs)\.", re.I)
_ABBREV_PLACEHOLDER = "\uff0e"
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?%?")
_URLISH = re.compile(r"(?i)(https?://|www\.)")


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str = ""
    sentences: tuple[str, ...] = ()


def split_sentences(text: str) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    protected = _ABBREV_DOT.sub(
        lambda match: f"{match.group(1)}{_ABBREV_PLACEHOLDER}",
        text,
    )
    parts = _SENTENCE_SPLIT.split(protected)
    return [
        part.replace(_ABBREV_PLACEHOLDER, ".").strip()
        for part in parts
        if part and part.strip()
    ]


def _normalize_number(token: str) -> str:
    return token.replace(",", "").lower()


def numbers_in(text: str) -> list[str]:
    return [_normalize_number(match.group(0)) for match in _NUMBER.finditer(text or "")]


def citation_date(passage: RetrievedPassage) -> str:
    """Prefer as_of, else fetched_at; normalize to a short display string."""
    raw = (passage.as_of or "").strip() or (passage.fetched_at or "").strip()
    if not raw:
        return ""
    # Keep ISO date prefix when present; otherwise keep the stated as_of text (e.g. 31 Oct 2026).
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return raw[:10]
    return raw


def is_model_abstain(text: str) -> bool:
    cleaned = " ".join((text or "").strip().split()).rstrip(".")
    expected = MODEL_ABSTAIN_SENTENCE.rstrip(".")
    return cleaned.lower() == expected.lower()


def validate_factual_answer(
    answer: str,
    *,
    citation_passage: RetrievedPassage,
    citation_url: str,
    last_updated: str,
    catalog: SchemeCatalog | None = None,
) -> ValidationResult:
    catalog = catalog or get_catalog()
    prose = (answer or "").strip()
    if not prose:
        return ValidationResult(ok=False, reason="empty answer")

    if is_model_abstain(prose):
        return ValidationResult(ok=False, reason="model abstain")

    if _URLISH.search(prose):
        return ValidationResult(ok=False, reason="prose contains URL")

    lowered = prose.lower()
    for phrase in _BANNED_PHRASES:
        if phrase in lowered:
            return ValidationResult(ok=False, reason=f"banned phrase: {phrase}")

    sentences = split_sentences(prose)
    if not (1 <= len(sentences) <= 3):
        return ValidationResult(
            ok=False,
            reason=f"sentence count {len(sentences)} not in 1-3",
            sentences=tuple(sentences),
        )

    passage_text = citation_passage.text or ""
    passage_numbers = set(numbers_in(passage_text))
    for number in numbers_in(prose):
        # Allow a number if it appears as a substring of any passage number token,
        # or the raw digit sequence appears in the passage (handles 0.73 vs 0.73%).
        if number in passage_numbers:
            continue
        raw = number.rstrip("%")
        if raw and raw in passage_text.replace(",", ""):
            continue
        if number and number in passage_text.replace(",", "").lower():
            continue
        return ValidationResult(
            ok=False,
            reason=f"number not in citation passage: {number}",
            sentences=tuple(sentences),
        )

    if not citation_url:
        return ValidationResult(ok=False, reason="missing citation", sentences=tuple(sentences))
    if citation_url != citation_passage.source_url:
        return ValidationResult(
            ok=False,
            reason="citation URL mismatch",
            sentences=tuple(sentences),
        )

    host = urlparse(citation_url).netloc.lower()
    if host not in catalog.allowlist_hosts:
        return ValidationResult(ok=False, reason="citation host not allowlisted", sentences=tuple(sentences))

    expected_date = citation_date(citation_passage)
    if last_updated != expected_date:
        return ValidationResult(
            ok=False,
            reason="last_updated mismatch",
            sentences=tuple(sentences),
        )

    return ValidationResult(ok=True, sentences=tuple(sentences))
