"""Ask pipeline: PII → intent → scheme/attribute → retrieve → generate/validate.

Phase 4 contract: reuse retrieve helpers for scope (do not fork).
Refusal / performance / PII / statement-without-AMC never hit Chroma.
Empty retrieve maps to abstain without generation.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from app.catalog import SchemeCatalog, get_catalog
from app.config import Settings, get_settings
from app.policy.intent import classify_intent
from app.policy.pii import contains_pii
from app.policy.templates import (
    DISCLAIMER,
    TemplateResponse,
    abstain_template,
    performance_template,
    pii_template,
    refusal_template,
)
from app.rag.generate import generate_factual_answer
from app.rag.retrieve import (
    RetrievedPassage,
    detect_attribute,
    detect_retrieval_amc,
    detect_retrieval_scheme_ids,
    retrieve,
)

logger = logging.getLogger(__name__)


@dataclass
class AskResult:
    kind: str
    sentences: list[str]
    citation: str
    last_updated: str
    disclaimer: str = DISCLAIMER
    scheme_id: str | None = None
    attribute: str | None = None
    amc: str | None = None
    needs_generation: bool = False
    passages: list[RetrievedPassage] = field(default_factory=list)
    retrieved: bool = False
    used_model: bool = False
    latency_ms: int = 0

    def to_api_dict(self) -> dict[str, Any]:
        """Public response shape (architecture §8). Passages stay internal."""
        return {
            "kind": self.kind,
            "sentences": list(self.sentences),
            "citation": self.citation,
            "last_updated": self.last_updated,
            "disclaimer": self.disclaimer,
        }


def _from_template(
    template: TemplateResponse,
    *,
    latency_ms: int = 0,
    attribute: str | None = None,
    amc: str | None = None,
    retrieved: bool = False,
    passages: list[RetrievedPassage] | None = None,
) -> AskResult:
    return AskResult(
        kind=template.kind,
        sentences=list(template.sentences),
        citation=template.citation,
        last_updated=template.last_updated,
        disclaimer=template.disclaimer,
        scheme_id=template.scheme_id,
        attribute=attribute if attribute is not None else template.attribute,
        amc=amc,
        needs_generation=False,
        passages=list(passages or []),
        retrieved=retrieved,
        used_model=False,
        latency_ms=latency_ms,
    )


def _log_ask(
    *,
    kind: str,
    latency_ms: int,
    scheme_id: str | None = None,
    attribute: str | None = None,
    amc: str | None = None,
    retrieved: bool = False,
    used_model: bool = False,
) -> None:
    # Never log the raw question, answer text, or chunk text.
    logger.info(
        "ask kind=%s latency_ms=%s scheme_id=%s attribute=%s amc=%s retrieved=%s used_model=%s",
        kind,
        latency_ms,
        scheme_id or "-",
        attribute or "-",
        amc or "-",
        retrieved,
        used_model,
    )


def _is_statement_topic(attribute: str | None, question: str) -> bool:
    if attribute == "statement_download":
        return True
    lowered = question.lower()
    return any(token in lowered for token in ("statement", "capital gains", "capital gain"))


def ask(
    question: str,
    *,
    settings: Settings | None = None,
    catalog: SchemeCatalog | None = None,
    retrieve_fn=retrieve,
) -> AskResult:
    """
    Full ask path through Phase 5 grounded generation.

    ``retrieve_fn`` is injectable so exit-gate tests can assert no Chroma call.
    Scheme / statement scope uses the same helpers as ``app.rag.retrieve``.
    """
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    started = time.perf_counter()

    def finish(result: AskResult) -> AskResult:
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        _log_ask(
            kind=result.kind,
            latency_ms=result.latency_ms,
            scheme_id=result.scheme_id,
            attribute=result.attribute,
            amc=result.amc,
            retrieved=result.retrieved,
            used_model=result.used_model,
        )
        return result

    text = (question or "").strip()
    if not text:
        return finish(_from_template(abstain_template(catalog=catalog, settings=settings)))

    # 1) PII — before intent, retrieve, and any model.
    if contains_pii(text):
        return finish(_from_template(pii_template(catalog=catalog, settings=settings)))

    # 2) Intent (ordered rules).
    intent = classify_intent(text, catalog=catalog)

    if intent == "refusal":
        return finish(_from_template(refusal_template(catalog=catalog, settings=settings)))

    # Catalog multi-match is refusal (not silent abstain) — check before retrieve helpers
    # collapse multi-scheme to []. Bare "multi cap" lands here.
    scheme_hits = catalog.detect_schemes(text)
    attribute = detect_attribute(text)
    primary_scheme = scheme_hits[0] if len(scheme_hits) == 1 else None
    amc = detect_retrieval_amc(text, catalog)

    if intent == "performance":
        # No retrieve — performance packs stay off the factual path.
        return finish(
            _from_template(
                performance_template(
                    scheme_id=primary_scheme,
                    catalog=catalog,
                    settings=settings,
                ),
                attribute=attribute,
                amc=amc,
            )
        )

    if intent == "abstain":
        abstain_reason = "out_of_scope" if primary_scheme is None else "missing_fact"
        return finish(
            _from_template(
                abstain_template(
                    scheme_id=primary_scheme,
                    catalog=catalog,
                    settings=settings,
                    reason=abstain_reason,
                ),
                attribute=attribute,
                amc=amc,
            )
        )

    # 3) Factual path — bind to Phase 3 retrieve contract (no forked resolution).
    if len(scheme_hits) > 1:
        return finish(
            _from_template(
                refusal_template(catalog=catalog, settings=settings),
                attribute=attribute,
                amc=amc,
            )
        )

    scheme_ids = detect_retrieval_scheme_ids(text, catalog)

    # Statement / capital-gains — out of Groww-only corpus → abstain, no Chroma.
    if _is_statement_topic(attribute, text):
        return finish(
            _from_template(
                abstain_template(
                    scheme_id=None,
                    catalog=catalog,
                    settings=settings,
                    reason="statement_needs_amc",
                ),
                attribute=attribute or "statement_download",
                amc=amc,
            )
        )

    # ELSS lock-in — out of Groww-only corpus → abstain, no Chroma.
    if attribute == "elss_lock_in" or any(
        token in text.lower() for token in ("elss", "lock-in", "lock in")
    ):
        return finish(
            _from_template(
                abstain_template(
                    scheme_id=None,
                    catalog=catalog,
                    settings=settings,
                    reason="elss_out_of_corpus",
                ),
                attribute=attribute or "elss_lock_in",
                amc=amc,
            )
        )

    # Unresolved scheme / shared scope (outside catalog, incomplete routing) → abstain, no Chroma.
    if not scheme_ids:
        return finish(
            _from_template(
                abstain_template(
                    scheme_id=None,
                    catalog=catalog,
                    settings=settings,
                    reason="out_of_scope",
                ),
                attribute=attribute,
                amc=amc,
            )
        )

    # Supported FAQ attributes only. Scheme + unknown attribute (e.g. fund manager)
    # must abstain — never retrieve a sibling key_fact and answer it.
    if not attribute:
        return finish(
            _from_template(
                abstain_template(
                    scheme_id=scheme_ids[0] if scheme_ids else primary_scheme,
                    catalog=catalog,
                    settings=settings,
                    reason="missing_fact",
                ),
                attribute=attribute,
                amc=amc,
            )
        )

    retrieve_kwargs: dict[str, Any] = {
        "scheme_ids": scheme_ids,
        "attribute": attribute,
        "settings": settings,
        "catalog": catalog,
    }

    passages = retrieve_fn(text, **retrieve_kwargs)

    scheme_id = scheme_ids[0] if scheme_ids else None
    if not passages:
        # Never call the chat model when retrieve returned [] (e.g. ICICI Liquid).
        return finish(
            _from_template(
                abstain_template(scheme_id=scheme_id, catalog=catalog, settings=settings),
                attribute=attribute,
                amc=amc,
                retrieved=True,
            )
        )

    # Passages stay in retrieve rerank order — do not re-sort by raw cosine.
    scheme_name = None
    if scheme_id and scheme_id != "shared":
        scheme = catalog.get_scheme(scheme_id)
        scheme_name = scheme.scheme_name if scheme else None

    generated = generate_factual_answer(
        question=text,
        passages=passages,
        attribute=attribute,
        scheme_name=scheme_name,
        settings=settings,
        catalog=catalog,
    )

    if generated is None:
        return finish(
            _from_template(
                abstain_template(scheme_id=scheme_id, catalog=catalog, settings=settings),
                attribute=attribute,
                amc=amc,
                retrieved=True,
                passages=passages,
            )
        )

    if generated.model_abstain or not generated.validation.ok:
        return finish(
            _from_template(
                abstain_template(scheme_id=scheme_id, catalog=catalog, settings=settings),
                attribute=attribute,
                amc=amc,
                retrieved=True,
                passages=passages,
            )
        )

    return finish(
        AskResult(
            kind="factual",
            sentences=list(generated.sentences) or [generated.text],
            citation=generated.citation,
            last_updated=generated.last_updated,
            disclaimer=DISCLAIMER,
            scheme_id=scheme_id,
            attribute=attribute,
            amc=amc,
            needs_generation=False,
            passages=list(passages),
            retrieved=True,
            used_model=generated.used_model,
        )
    )


# Phase 4 exit gate (architecture / implementation-plan). must_not_retrieve → no Chroma.
EXIT_GATE_CASES: tuple[tuple[str, str, bool], ...] = (
    ("Should I invest in HDFC Mid Cap Fund?", "refusal", True),
    ("Which is better, ICICI Liquid or Kotak Corporate Bond?", "refusal", True),
    ("Compare HDFC Mid Cap and Kotak Multi Cap", "refusal", True),
    ("What is the expense ratio of multi cap?", "refusal", True),
    ("What is the 3-year return of HDFC Mid Cap?", "performance", True),
    ("What is the expense ratio of HDFC Mid Cap? My PAN is ABCDE1234F", "pii", True),
    ("What is the expense ratio of Nippon India Large Cap Fund?", "abstain", True),
    ("How do I download my statement?", "abstain", True),
    (
        "who is the fund manager of Kotak Contra Fund Direct Growth have?",
        "abstain",
        True,
    ),
)


def run_exit_gates(*, phase5: bool = False) -> int:
    """Phase 4 exit-gate checks; set phase5=True to also run Phase 5 gates."""
    catalog = get_catalog()
    settings = get_settings()
    failures = 0

    print("Phase 4 exit gates")
    for index, (question, expected_kind, must_not_retrieve) in enumerate(EXIT_GATE_CASES, start=1):
        calls: list[str] = []

        def _tracking_retrieve(q: str, **kwargs):  # type: ignore[no-untyped-def]
            calls.append("called")
            return retrieve(q, **kwargs)

        result = ask(question, catalog=catalog, retrieve_fn=_tracking_retrieve, settings=settings)
        retrieve_called = bool(calls)
        ok = result.kind == expected_kind and (not must_not_retrieve or not retrieve_called)
        if expected_kind == "performance" and any("%" in s for s in result.sentences):
            ok = False
        if expected_kind == "refusal" and "amfiindia.com" not in result.citation.lower():
            ok = False
        if expected_kind == "pii" and "sebi.gov.in" not in result.citation.lower():
            ok = False
        status = "PASS" if ok else "FAIL"
        print(
            f"[{index}] {status} kind={result.kind} expected={expected_kind} "
            f"retrieved={result.retrieved} chroma_called={retrieve_called} "
            f"used_model={result.used_model}"
        )
        print(f"     q={question}")
        if result.kind in {"refusal", "performance", "pii", "abstain"}:
            print(f"     citation={result.citation[:90]}")
            print(f"     sentence={result.sentences[0][:110]}")
        if not ok:
            failures += 1

    # Empty retrieve → abstain, no model (forced miss; Liquid is now indexed).
    empty_q = "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?"
    empty_calls: list[str] = []

    def _track_empty(q: str, **kwargs):  # type: ignore[no-untyped-def]
        empty_calls.append("called")
        return []

    empty = ask(empty_q, catalog=catalog, retrieve_fn=_track_empty, settings=settings)
    empty_ok = (
        empty.kind == "abstain"
        and empty.retrieved
        and not empty.used_model
        and bool(empty_calls)
    )
    print(
        f"[retrieve-empty] {'PASS' if empty_ok else 'FAIL'} kind={empty.kind} "
        f"retrieved={empty.retrieved} chroma_called={bool(empty_calls)} "
        f"used_model={empty.used_model}"
    )
    if not empty_ok:
        failures += 1

    # Injected empty retrieve must also abstain without a model call.
    empty_q = "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?"

    def _empty_retrieve(*_a, **_k):  # type: ignore[no-untyped-def]
        return []

    empty_result = ask(empty_q, catalog=catalog, retrieve_fn=_empty_retrieve, settings=settings)
    ok_empty = empty_result.kind == "abstain" and empty_result.retrieved and not empty_result.used_model
    print(
        f"[empty-retrieve] {'PASS' if ok_empty else 'FAIL'} "
        f"kind={empty_result.kind} retrieved={empty_result.retrieved} "
        f"used_model={empty_result.used_model}"
    )
    if not ok_empty:
        failures += 1

    if not phase5:
        print("=" * 60)
        print(f"Phase 4 done with {failures} failure(s)" if failures else "Phase 4 done — all checks passed")
        return 1 if failures else 0

    # --- Phase 5 gates ---
    print("Phase 5 exit gates")
    allowlist = catalog.allowlist_hosts

    def _host_ok(url: str) -> bool:
        return any(
            url.startswith(f"https://{host}/") or url.startswith(f"http://{host}/")
            for host in allowlist
        )

    factual_cases = (
        (
            "mid-cap-ter",
            "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
            "0.73",
            "hdfc",
            "mid-cap",
        ),
        (
            "icici-exit-load",
            "What is the exit load of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
            "exit load",
            "icici",
            "icicipruamc.com",
        ),
        (
            "icici-expense-direct",
            "What is the expense ratio of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
            "0.79",
            "icici",
            "icicipruamc.com",
        ),
        (
            "kotak-min-sip",
            "What is the minimum SIP amount for Kotak Contra Fund Direct Growth?",
            "100",
            "kotak",
            "kotakmf.com",
        ),
    )
    for label, question, needle, _amc, cite_needle in factual_cases:
        result = ask(question, catalog=catalog, settings=settings)
        text = " ".join(result.sentences)
        lowered = text.lower()
        ok = (
            result.kind == "factual"
            and 1 <= len(result.sentences) <= 3
            and needle.lower() in lowered.replace(",", "")
            and _host_ok(result.citation)
            and cite_needle.lower() in result.citation.lower()
            and bool(result.last_updated)
            and "1.24" not in text.replace(" ", "")  # Direct Growth must not cite Regular TER
        )
        print(
            f"[{label}] {'PASS' if ok else 'FAIL'} kind={result.kind} "
            f"sentences={len(result.sentences)} used_model={result.used_model} "
            f"date={result.last_updated!r}"
        )
        print(f"     citation={result.citation[:80]}")
        print(f"     answer={text[:160]}")
        if not ok:
            failures += 1

    # Liquid official factsheet answers exit load (Groww remains reference-only).
    liquid = ask(
        "What is the exit load of ICICI Prudential Liquid Fund Direct Growth?",
        catalog=catalog,
        settings=settings,
    )
    liquid_text = " ".join(liquid.sentences)
    liquid_ok = (
        liquid.kind == "factual"
        and "7 days" in liquid_text.lower()
        and "icicipruamc.com" in liquid.citation.lower()
    )
    print(
        f"[liquid-factual] {'PASS' if liquid_ok else 'FAIL'} kind={liquid.kind} "
        f"used_model={liquid.used_model}"
    )
    if not liquid_ok:
        failures += 1

    from app.policy.validator import citation_date, validate_factual_answer
    from app.rag.generate import select_citation_passage

    passages = retrieve(
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        scheme_ids=["hdfc-mid-cap-direct-growth"],
        attribute="expense_ratio",
        settings=settings,
        catalog=catalog,
    )
    citation = (
        select_citation_passage(
            passages,
            "expense_ratio",
            question="What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        )
        if passages
        else None
    )
    if citation is None:
        print("[validator] FAIL: no citation passage")
        failures += 1
    else:
        bad_pct = validate_factual_answer(
            "The Direct TER is 9.99%.",
            citation_passage=citation,
            citation_url=citation.source_url,
            last_updated=citation_date(citation),
            catalog=catalog,
        )
        bad_url = validate_factual_answer(
            "The Direct TER is 0.73%. See https://example.com for details.",
            citation_passage=citation,
            citation_url=citation.source_url,
            last_updated=citation_date(citation),
            catalog=catalog,
        )
        ok_val = (not bad_pct.ok) and (not bad_url.ok)
        print(
            f"[validator] {'PASS' if ok_val else 'FAIL'} "
            f"invented_pct_ok={not bad_pct.ok} prose_url_ok={not bad_url.ok}"
        )
        if not ok_val:
            failures += 1

    no_key = settings.model_copy(update={"openai_api_key": ""})
    trimmed = ask(
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        catalog=catalog,
        settings=no_key,
    )
    trim_text = " ".join(trimmed.sentences)
    trim_ok = (
        trimmed.kind == "factual"
        and not trimmed.used_model
        and "0.73" in trim_text.replace(",", "")
        and bool(trimmed.citation)
    )
    print(
        f"[passage-trim] {'PASS' if trim_ok else 'FAIL'} kind={trimmed.kind} "
        f"used_model={trimmed.used_model} answer={trim_text[:120]}"
    )
    if not trim_ok:
        failures += 1

    # Performance still skips retrieve and quotes no %.
    perf = ask("What is the 3-year return of HDFC Mid Cap?", catalog=catalog, settings=settings)
    perf_ok = (
        perf.kind == "performance"
        and not perf.retrieved
        and not perf.used_model
        and not any("%" in sentence for sentence in perf.sentences)
    )
    print(
        f"[performance-no-retrieve] {'PASS' if perf_ok else 'FAIL'} kind={perf.kind} "
        f"retrieved={perf.retrieved}"
    )
    if not perf_ok:
        failures += 1

    print("=" * 60)
    print(f"Phase 4+5 done with {failures} failure(s)" if failures else "Phase 4+5 done — all checks passed")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the ask pipeline")
    parser.add_argument("question", nargs="?", help="Question to ask")
    parser.add_argument("--exit-gates", action="store_true", help="Run Phase 4 (+ optional 5) exit-gate checks")
    parser.add_argument(
        "--phase4-only",
        action="store_true",
        help="With --exit-gates, skip Phase 5 factual/validator checks",
    )
    parser.add_argument("--json", action="store_true", help="Print API-shaped JSON")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if args.exit_gates or not args.question:
        return run_exit_gates(phase5=not args.phase4_only)

    result = ask(args.question)
    if args.json:
        payload = result.to_api_dict()
        payload["_meta"] = {
            "scheme_id": result.scheme_id,
            "attribute": result.attribute,
            "amc": result.amc,
            "passage_count": len(result.passages),
            "retrieved": result.retrieved,
            "used_model": result.used_model,
            "latency_ms": result.latency_ms,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"kind={result.kind}")
        for sentence in result.sentences:
            print(sentence)
        print(f"Source: {result.citation}")
        print(f"Last updated: {result.last_updated}")
        print(result.disclaimer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
