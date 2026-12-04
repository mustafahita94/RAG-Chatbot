"""Grounded generation via Groq OpenAI-compatible API + passage-trim fallback.

Token strategy for Groq openai/gpt-oss-120b (30 RPM / 1K RPD / 8K TPM / 200K TPD):
  1) Prefer validated passage-trim — most FAQ key_facts never call the API.
  2) Call the model only when trim cannot produce a valid short answer.
  3) Cap passages, passage chars, and max_tokens tightly; one retry max.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from openai import OpenAI

from app.catalog import SchemeCatalog, get_catalog
from app.config import Settings, get_settings
from app.ingest.parse import parse_as_of_to_ymd
from app.policy.validator import ValidationResult, citation_date, split_sentences, validate_factual_answer
from app.rag.prompts import MODEL_ABSTAIN_SENTENCE, build_messages, estimate_prompt_tokens
from app.rag.retrieve import RetrievedPassage, prefers_direct_plan

logger = logging.getLogger(__name__)

_KEY_FACT_LINE = re.compile(
    r"^(?P<scheme>.+?)\s*[—-]\s*(?P<attr>.+?)\s*\|\s*(?P<plan>.+?)\s*\|\s*(?P<value>.+)\s*$"
)

_BUNDLE_ATTR_LABELS: dict[str, tuple[str, ...]] = {
    "expense_ratio": ("expense ratio", "ter"),
    "exit_load": ("exit load",),
    "min_sip": ("minimum sip", "min sip", "application amount", "fresh subscription"),
    "riskometer": ("riskometer",),
    "benchmark": ("benchmark",),
    "elss_lock_in": ("elss", "lock-in", "lock in"),
    "statement_download": ("statement", "capital gain"),
    "nav": ("nav", "net asset value"),
}


@dataclass
class GenerationResult:
    text: str
    sentences: list[str]
    citation_passage: RetrievedPassage
    citation: str
    last_updated: str
    used_model: bool
    validation: ValidationResult
    model_abstain: bool = False


def _is_direct_passage(passage: RetrievedPassage) -> bool:
    if (passage.plan or "").lower() == "direct":
        return True
    return bool(re.search(r"\|\s*direct\s*\|", passage.text or "", re.I))


def _is_regular_passage(passage: RetrievedPassage) -> bool:
    if (passage.plan or "").lower() == "regular":
        return True
    return bool(re.search(r"\|\s*regular\s*\|", passage.text or "", re.I))


def _bundle_covers(text: str, attribute: str | None) -> bool:
    if not attribute:
        return False
    lowered = f" {(text or '').lower()} "
    return any(label in lowered for label in _BUNDLE_ATTR_LABELS.get(attribute, ()))


def select_citation_passage(
    passages: list[RetrievedPassage],
    attribute: str | None,
    *,
    question: str | None = None,
) -> RetrievedPassage | None:
    """
    Prefer matching atomic key_fact (Direct when question is Direct Growth),
    else covering bundle, else top passage.
    """
    if not passages:
        return None

    prefer_direct = prefers_direct_plan(question or "")

    if attribute:
        matching = [
            passage
            for passage in passages
            if passage.chunk_type == "key_fact" and passage.attribute == attribute
        ]
        if prefer_direct:
            direct_matching = [
                passage
                for passage in matching
                if _is_direct_passage(passage) and not _is_regular_passage(passage)
            ]
            if direct_matching:
                matching = direct_matching
            else:
                matching = [passage for passage in matching if not _is_regular_passage(passage)] or matching
        if matching:
            # For NAV, cite the newest published as-on date (AMFI daily beats monthly PDFs).
            if attribute == "nav":

                def _nav_rank(passage: RetrievedPassage) -> tuple[tuple[int, int, int], int]:
                    ymd = parse_as_of_to_ymd(passage.as_of) or (0, 0, 0)
                    amfi = 1 if "amfiindia.com" in (passage.source_url or "").lower() else 0
                    return ymd, amfi

                return sorted(matching, key=_nav_rank, reverse=True)[0]
            return matching[0]

        for passage in passages:
            if passage.chunk_type == "key_fact_bundle" and _bundle_covers(passage.text, attribute):
                return passage

    return passages[0]


def order_passages_for_prompt(
    passages: list[RetrievedPassage],
    citation: RetrievedPassage,
    *,
    max_passages: int,
) -> list[RetrievedPassage]:
    """Citation first; keep retrieve rerank order for the rest. Cap for TPM."""
    ordered = [citation]
    for passage in passages:
        if passage.chunk_id == citation.chunk_id:
            continue
        ordered.append(passage)
        if len(ordered) >= max_passages:
            break
    return ordered[:max_passages]


def _ensure_sentence(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return text
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _key_fact_to_sentence(text: str) -> str | None:
    line = (text or "").strip().splitlines()[0].strip()
    match = _KEY_FACT_LINE.match(line)
    if not match:
        return None
    scheme = match.group("scheme").strip()
    attr = match.group("attr").strip()
    plan = match.group("plan").strip()
    value = match.group("value").strip().rstrip(".")
    attr_stem = attr.split("(")[0].strip().lower()
    attr_label = "NAV" if attr_stem == "nav" else attr.lower()
    # Keep numbers verbatim from the passage for the validator.
    if value.lower().startswith(attr_stem) or value.lower().startswith("exit load"):
        return _ensure_sentence(f"For {scheme} ({plan} plan), {value}")
    return _ensure_sentence(f"For {scheme} ({plan} plan), the {attr_label} is {value}")


def passage_trim_answer(
    citation: RetrievedPassage,
    *,
    attribute: str | None = None,
) -> str:
    """
    Credential-free / token-free fallback: prefer the chosen atomic Direct key_fact.
    Do not trim a random section pack over a matching key_fact.
    """
    if citation.chunk_type == "key_fact":
        converted = _key_fact_to_sentence(citation.text)
        if converted:
            return converted
        return _ensure_sentence(citation.text.strip().splitlines()[0].strip())

    if citation.chunk_type == "key_fact_bundle":
        lines = [raw.strip() for raw in citation.text.splitlines() if raw.strip()]
        # Prefer Direct matching attribute line inside the bundle.
        if attribute:
            labels = _BUNDLE_ATTR_LABELS.get(attribute, ())
            preferred = [
                line
                for line in lines
                if any(label in line.lower() for label in labels)
                and ("| Direct |" in line or re.search(r"\|\s*direct\s*\|", line, re.I))
            ]
            for line in preferred or [
                line for line in lines if any(label in line.lower() for label in labels)
            ]:
                converted = _key_fact_to_sentence(line)
                if converted:
                    return converted
                return _ensure_sentence(line)
        for line in lines:
            converted = _key_fact_to_sentence(line)
            if converted:
                return converted
            return _ensure_sentence(line)

    sentences = split_sentences(citation.text)
    if not sentences:
        snippet = " ".join(citation.text.split())[:240].rstrip()
        return _ensure_sentence(snippet)

    prefer: tuple[str, ...] = ()
    if attribute == "elss_lock_in":
        prefer = ("lock-in", "lock in", "elss", "3 year", "three year")
    elif attribute == "statement_download":
        prefer = ("statement", "capital gain", "email", "folio", "account statement")
    if prefer:
        picked = [
            sentence
            for sentence in sentences
            if any(token in sentence.lower() for token in prefer)
        ]
        if picked:
            # Cap to 2 sentences to stay inside response contract + token budget.
            return " ".join(picked[:2])
    return " ".join(sentences[:2])


def _api_key(settings: Settings) -> str:
    return (settings.openai_api_key or "").strip()


def _chat_complete(
    *,
    messages: list[dict[str, str]],
    settings: Settings,
) -> str:
    est = estimate_prompt_tokens(messages)
    logger.info(
        "chat_request model=%s est_prompt_tokens≈%s max_tokens=%s",
        settings.chat_model,
        est,
        settings.chat_max_tokens,
    )
    client = OpenAI(
        api_key=_api_key(settings),
        base_url=settings.openai_base_url,
    )
    response = client.chat.completions.create(
        model=settings.chat_model,
        messages=messages,
        temperature=float(settings.chat_temperature),
        max_tokens=int(settings.chat_max_tokens),
    )
    choice = response.choices[0].message.content if response.choices else None
    return (choice or "").strip()


def generate_factual_answer(
    *,
    question: str,
    passages: list[RetrievedPassage],
    attribute: str | None = None,
    scheme_name: str | None = None,
    settings: Settings | None = None,
    catalog: SchemeCatalog | None = None,
) -> GenerationResult | None:
    """
    Generate a grounded factual answer. Returns None only when passages are empty
    (caller should abstain without calling the model).
    """
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    if not passages:
        return None

    citation = select_citation_passage(passages, attribute, question=question)
    if citation is None:
        return None

    prompt_passages = order_passages_for_prompt(
        passages,
        citation,
        max_passages=int(settings.generation_max_passages),
    )
    citation_url = citation.source_url
    last_updated = citation_date(citation)

    def _pack(text: str, *, used_model: bool) -> GenerationResult:
        from app.policy.validator import is_model_abstain

        model_abstain = is_model_abstain(text)
        validation = validate_factual_answer(
            text,
            citation_passage=citation,
            citation_url=citation_url,
            last_updated=last_updated,
            catalog=catalog,
        )
        sentences = list(validation.sentences) if validation.sentences else split_sentences(text)
        return GenerationResult(
            text=text,
            sentences=sentences,
            citation_passage=citation,
            citation=citation_url,
            last_updated=last_updated,
            used_model=used_model,
            validation=validation,
            model_abstain=model_abstain,
        )

    # 1) Passage-trim first — saves Groq RPM/TPM on the common key_fact path
    #    and on statement/ELSS section packs that already validate.
    trimmed = passage_trim_answer(citation, attribute=attribute)
    trim_result = _pack(trimmed, used_model=False)
    if trim_result.validation.ok:
        return trim_result

    # 2) No credentials → return best trim (caller may map failed validation to abstain).
    if not _api_key(settings):
        if trim_result.model_abstain:
            return trim_result
        fallback = split_sentences(citation.text)
        text = fallback[0] if fallback else MODEL_ABSTAIN_SENTENCE
        return _pack(text, used_model=False)

    # 3) Compact LLM call only when trim could not validate.
    messages = build_messages(
        question=question,
        scheme_name=scheme_name,
        passages=prompt_passages,
        max_passage_chars=int(settings.generation_max_passage_chars),
    )

    try:
        first = _chat_complete(messages=messages, settings=settings)
    except Exception:
        logger.exception("chat completion failed; falling back to passage-trim")
        return trim_result

    result = _pack(first, used_model=True)
    if result.validation.ok:
        return result
    # Model abstain or invalid → try one short retry, then fall back to trim.
    if result.model_abstain and trim_result.validation.ok:
        return trim_result

    retry_messages = build_messages(
        question=question,
        scheme_name=scheme_name,
        passages=prompt_passages,
        max_passage_chars=int(settings.generation_max_passage_chars),
        retry_reason=result.validation.reason or "unsupported or invalid answer",
    )
    try:
        second = _chat_complete(messages=retry_messages, settings=settings)
    except Exception:
        logger.exception("chat retry failed; falling back to passage-trim")
        return trim_result

    retry_result = _pack(second, used_model=True)
    if retry_result.validation.ok:
        return retry_result

    # Prefer a validating trim over a second failed model answer / abstain.
    if trim_result.validation.ok:
        return trim_result
    return retry_result
