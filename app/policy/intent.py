"""Rule-based intent router. Runs after PII screen and before retrieve."""

from __future__ import annotations

import re
from typing import Literal

from app.catalog import SchemeCatalog, get_catalog
from app.rag.retrieve import detect_attribute

IntentKind = Literal["refusal", "performance", "factual", "abstain"]

# Advice / recommendation / comparison → refusal (architecture §8.2 / edgecase.md §1.1–1.2)
_REFUSAL = re.compile(
    r"(?i)("
    r"\bshould\s+i\b|"
    r"\brecommend(?:s|ed|ing)?\b|"
    r"\bsuggest(?:s|ed|ing|ion)?\b|"
    r"\bsuitab(?:le|ility)\b|"
    r"\bwhich\s+is\s+better\b|"
    r"\bwhich\s+fund\b|"
    r"\bcompare\b|"
    r"\bversus\b|"
    r"\bvs\.?\b|"
    r"\bsafer\b|"
    r"\bworth\s+(?:buying|it|investing)\b|"
    r"\bgood\s+time\b|"
    r"\bgood\s+for\s+me\b|"
    r"\bgood\s+to\s+(?:buy|invest)\b|"
    r"\bis\s+.+?\s+good\s+for\b|"
    r"\bbest\s+fund\b|"
    r"\bis\s+it\s+good\b|"
    r"\bbuy\s+this\b"
    r")"
)

# Strong return language → performance (no retrieve)
_PERFORMANCE_STRONG = re.compile(
    r"(?i)\b("
    r"returns?|cagr|xirr|performance|profit|gain\s+over|"
    r"how\s+much\s+will\s+i|nav\s+return|trailing\s+return"
    r")\b"
)

# Year windows alone imply performance unless the question is about lock-in / ELSS
_PERFORMANCE_WINDOW = re.compile(
    r"(?i)\b(1[\s-]?year|3[\s-]?year|5[\s-]?year|since\s+inception)\b"
)

_LOCK_IN = re.compile(r"(?i)\b(lock[\s-]?in|elss)\b")

_SHARED_TOPIC = re.compile(
    r"(?i)\b(elss|lock[\s-]?in|statement|capital\s+gains?)\b"
)


def _is_performance_question(text: str) -> bool:
    if _PERFORMANCE_STRONG.search(text):
        return True
    if _PERFORMANCE_WINDOW.search(text) and not _LOCK_IN.search(text):
        return True
    return False


def classify_intent(question: str, catalog: SchemeCatalog | None = None) -> IntentKind:
    """
    Ordered rules (architecture §8.2 / Phase 4 plan / edgecase.md):
      advice / comparison → refusal
      returns / performance → performance
      multi-scheme alias match (e.g. bare "multi cap") → refusal
      known factual attribute or shared topic → factual
      scheme mention without a known FAQ attribute → abstain (missing_fact)
      else → abstain
    Ask still refuses 2+ schemes as a safety net if intent is bypassed.
    Never treat "scheme only" as factual — that answers unrelated key_facts
    (e.g. fund manager → riskometer).
    """
    catalog = catalog or get_catalog()
    text = (question or "").strip()
    if not text:
        return "abstain"

    if _REFUSAL.search(text):
        return "refusal"

    if _is_performance_question(text):
        return "performance"

    attribute = detect_attribute(text)
    schemes = catalog.detect_schemes(text)
    # Ambiguous multi-match (e.g. bare "multi cap") → refusal before retrieve
    # (edgecase.md §1.3). Ask also refuses 2+ schemes; keep intent aligned.
    if len(schemes) > 1:
        return "refusal"

    shared = bool(_SHARED_TOPIC.search(text)) or attribute in {
        "elss_lock_in",
        "statement_download",
    }

    # Require a known attribute (or shared topic). Scheme alone is abstain.
    if attribute or shared:
        return "factual"

    return "abstain"
