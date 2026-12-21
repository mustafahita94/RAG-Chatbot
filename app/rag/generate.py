"""Grounded generation: retrieved Chroma passages → Groq LLM → validator.

Every factual answer is written by the Groq chat model from passages retrieved
out of the vector store. There is no rule-based / template answer path:
  1) No Groq key → no answer (caller abstains).
  2) Groq answer is validated against the retrieved passages; one retry max.
  3) Still invalid / model abstain → caller abstains.

Token budget for Groq openai/gpt-oss-120b (30 RPM / 1K RPD / 8K TPM / 200K TPD):
cap passages, passage chars, and max_tokens tightly.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from openai import OpenAI

from app.catalog import SchemeCatalog, get_catalog
from app.config import Settings, get_settings
from app.ingest.parse import parse_as_of_to_ymd
from app.policy.validator import (
    ValidationResult,
    citation_date,
    is_model_abstain,
    numbers_in,
    split_sentences,
    validate_factual_answer,
)
from app.rag.prompts import build_messages, estimate_prompt_tokens
from app.rag.retrieve import RetrievedPassage, prefers_direct_plan

logger = logging.getLogger(__name__)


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
    # Summed Groq token usage across every chat call made for this answer (None = no call).
    usage: dict[str, int | str] | None = None


def _is_direct_passage(passage: RetrievedPassage) -> bool:
    if (passage.plan or "").lower() == "direct":
        return True
    return bool(re.search(r"\|\s*direct\s*\|", passage.text or "", re.I))


def _is_regular_passage(passage: RetrievedPassage) -> bool:
    if (passage.plan or "").lower() == "regular":
        return True
    return bool(re.search(r"\|\s*regular\s*\|", passage.text or "", re.I))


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
    Primary passage for the prompt: matching atomic key_fact (Direct when the
    question is Direct Growth), else covering bundle, else top retrieved passage.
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
    primary: RetrievedPassage,
    *,
    max_passages: int,
) -> list[RetrievedPassage]:
    """Primary first; keep retrieve rerank order for the rest. Cap for TPM."""
    ordered = [primary]
    for passage in passages:
        if passage.chunk_id == primary.chunk_id:
            continue
        ordered.append(passage)
        if len(ordered) >= max_passages:
            break
    return ordered[:max_passages]


def _passage_supports_numbers(passage: RetrievedPassage, answer: str) -> bool:
    flat = (passage.text or "").replace(",", "").lower()
    passage_numbers = set(numbers_in(passage.text or ""))
    for number in numbers_in(answer):
        if number in passage_numbers or number.rstrip("%") in flat or number in flat:
            continue
        return False
    return True


def pick_citation_for_answer(
    answer: str,
    prompt_passages: list[RetrievedPassage],
) -> RetrievedPassage:
    """Cite the first retrieved passage (prompt order) that contains every number in the answer."""
    for passage in prompt_passages:
        if _passage_supports_numbers(passage, answer):
            return passage
    return prompt_passages[0]


def _api_key(settings: Settings) -> str:
    return (settings.openai_api_key or "").strip()


def _chat_complete(
    *,
    messages: list[dict[str, str]],
    settings: Settings,
    usage_log: list[dict[str, int]] | None = None,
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
    kwargs: dict = {}
    effort = (settings.chat_reasoning_effort or "").strip()
    if effort:
        kwargs["extra_body"] = {"reasoning_effort": effort}
    response = client.chat.completions.create(
        model=settings.chat_model,
        messages=messages,
        temperature=float(settings.chat_temperature),
        max_tokens=int(settings.chat_max_tokens),
        **kwargs,
    )
    raw_usage = getattr(response, "usage", None)
    if raw_usage is not None:
        call_usage = {
            "prompt_tokens": int(getattr(raw_usage, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(raw_usage, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(raw_usage, "total_tokens", 0) or 0),
        }
        logger.info(
            "chat_usage model=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
            settings.chat_model,
            call_usage["prompt_tokens"],
            call_usage["completion_tokens"],
            call_usage["total_tokens"],
        )
        if usage_log is not None:
            usage_log.append(call_usage)
    choice = response.choices[0].message.content if response.choices else None
    return (choice or "").strip()


def _sum_usage(usage_log: list[dict[str, int]], model: str) -> dict[str, int | str] | None:
    if not usage_log:
        return None
    return {
        "model": model,
        "calls": len(usage_log),
        "prompt_tokens": sum(item["prompt_tokens"] for item in usage_log),
        "completion_tokens": sum(item["completion_tokens"] for item in usage_log),
        "total_tokens": sum(item["total_tokens"] for item in usage_log),
    }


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
    Generate a grounded answer with Groq from retrieved passages.

    Returns None when there are no passages, no Groq key, or the Groq call fails —
    the caller abstains. Otherwise returns the (possibly invalid) model result.
    """
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    if not passages:
        return None
    if not _api_key(settings):
        logger.error("OPENAI_API_KEY (Groq) is not set; cannot generate an answer")
        return None

    primary = select_citation_passage(passages, attribute, question=question)
    if primary is None:
        return None

    prompt_passages = order_passages_for_prompt(
        passages,
        primary,
        max_passages=int(settings.generation_max_passages),
    )
    usage_log: list[dict[str, int]] = []

    def _pack(text: str) -> GenerationResult:
        citation = pick_citation_for_answer(text, prompt_passages)
        last_updated = citation_date(citation)
        validation = validate_factual_answer(
            text,
            citation_passage=citation,
            citation_url=citation.source_url,
            last_updated=last_updated,
            catalog=catalog,
        )
        sentences = list(validation.sentences) if validation.sentences else split_sentences(text)
        return GenerationResult(
            text=text,
            sentences=sentences,
            citation_passage=citation,
            citation=citation.source_url,
            last_updated=last_updated,
            used_model=True,
            validation=validation,
            model_abstain=is_model_abstain(text),
            usage=_sum_usage(usage_log, settings.chat_model),
        )

    messages = build_messages(
        question=question,
        scheme_name=scheme_name,
        passages=prompt_passages,
        max_passage_chars=int(settings.generation_max_passage_chars),
    )
    try:
        first = _chat_complete(messages=messages, settings=settings, usage_log=usage_log)
    except Exception:
        logger.exception("Groq chat completion failed")
        return None

    result = _pack(first)
    if result.validation.ok or result.model_abstain:
        return result

    retry_messages = build_messages(
        question=question,
        scheme_name=scheme_name,
        passages=prompt_passages,
        max_passage_chars=int(settings.generation_max_passage_chars),
        retry_reason=result.validation.reason or "unsupported or invalid answer",
    )
    try:
        second = _chat_complete(messages=retry_messages, settings=settings, usage_log=usage_log)
    except Exception:
        logger.exception("Groq chat retry failed")
        return result

    return _pack(second)
