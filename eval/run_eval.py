"""Golden-suite runner for the ask pipeline (Phase 7).

Calls ``app.ask.ask`` — the same function ``POST /api/ask`` uses — not HTTP.

Run from project root:
  .\\.venv\\Scripts\\python eval\\run_eval.py
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ask import ask
from app.catalog import get_catalog
from app.config import get_settings
from app.rag.retrieve import retrieve

GOLDEN_PATH = Path(__file__).resolve().parent / "golden.yaml"


def load_cases(path: Path = GOLDEN_PATH) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = data.get("cases") or []
    if not isinstance(cases, list) or not cases:
        raise SystemExit(f"No cases found in {path}")
    return cases


def _host_allowlisted(url: str, hosts: set[str]) -> bool:
    if not url:
        return False
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return False
    host = host.lower()
    return any(host == h or host.endswith("." + h) for h in hosts)


def _joined_answer(sentences: list[str]) -> str:
    return " ".join(sentences or [])


def evaluate_case(case: dict[str, Any]) -> tuple[bool, list[str]]:
    case_id = case.get("id") or "<unnamed>"
    question = (case.get("question") or "").strip()
    expect = case.get("expect") or {}
    if not question:
        return False, [f"{case_id}: missing question"]

    settings = get_settings()
    if expect.get("force_no_api_key"):
        settings = settings.model_copy(update={"openai_api_key": ""})
    catalog = get_catalog()
    allowlist = {h.lower() for h in catalog.allowlist_hosts}

    retrieve_calls: list[str] = []

    def tracking_retrieve(q: str, **kwargs):  # type: ignore[no-untyped-def]
        retrieve_calls.append("called")
        if expect.get("when_retrieve_empty"):
            return []
        return retrieve(q, **kwargs)

    result = ask(
        question,
        settings=settings,
        catalog=catalog,
        retrieve_fn=tracking_retrieve,
    )

    errors: list[str] = []
    answer = _joined_answer(result.sentences)
    answer_folded = answer.casefold()

    expected_kind = expect.get("kind")
    if expected_kind and result.kind != expected_kind:
        errors.append(f"kind={result.kind!r} expected={expected_kind!r}")

    sentences_max = expect.get("sentences_max")
    if sentences_max is not None and len(result.sentences) > int(sentences_max):
        errors.append(f"sentences={len(result.sentences)} > max={sentences_max}")

    if expect.get("must_not_retrieve") and retrieve_calls:
        errors.append("retrieve was called but must_not_retrieve=true")

    if expect.get("must_not_call_model") and result.used_model:
        errors.append("model was used but must_not_call_model=true")

    expected_scheme = expect.get("scheme_id")
    if expected_scheme is not None and result.scheme_id != expected_scheme:
        errors.append(f"scheme_id={result.scheme_id!r} expected={expected_scheme!r}")

    expected_attr = expect.get("attribute")
    if expected_attr is not None and result.attribute != expected_attr:
        errors.append(f"attribute={result.attribute!r} expected={expected_attr!r}")

    expected_amc = expect.get("amc")
    if expected_amc is not None and result.amc != expected_amc:
        errors.append(f"amc={result.amc!r} expected={expected_amc!r}")

    for needle in expect.get("answer_contains") or []:
        if str(needle).casefold() not in answer_folded:
            errors.append(f"answer missing {needle!r}")

    for pattern in expect.get("forbid_regex") or []:
        if re.search(pattern, answer, flags=re.IGNORECASE):
            errors.append(f"forbidden pattern matched: {pattern!r}")

    citation = result.citation or ""
    citation_needle = expect.get("citation_contains")
    if citation_needle and citation_needle.casefold() not in citation.casefold():
        errors.append(f"citation missing {citation_needle!r} (got {citation[:80]!r})")

    if expect.get("citation_host_allowlisted") and not _host_allowlisted(citation, allowlist):
        errors.append(f"citation host not allowlisted: {citation[:80]!r}")

    if result.kind == "factual" and not citation:
        errors.append("factual answer missing citation")

    if result.kind == "factual" and not (result.last_updated or "").strip():
        errors.append("factual answer missing last_updated")

    # Catch wrong-scheme / wrong-AMC citations on Direct Growth expense asks.
    if (
        result.kind == "factual"
        and expected_scheme
        and expected_scheme != "shared"
        and "mid-cap" in expected_scheme
        and "multi-cap" in citation.casefold()
    ):
        errors.append("wrong-scheme citation: Mid Cap answer cited Multi Cap URL")

    if result.disclaimer and "No investment advice" not in result.disclaimer:
        errors.append(f"unexpected disclaimer: {result.disclaimer!r}")

    return not errors, errors


def run_suite(*, path: Path = GOLDEN_PATH, only: set[str] | None = None) -> int:
    cases = load_cases(path)
    failures = 0
    ran = 0

    print(f"Golden suite: {path}")
    print(f"cases={len(cases)}")
    print("=" * 72)

    for case in cases:
        case_id = str(case.get("id") or "<unnamed>")
        if only and case_id not in only:
            continue
        ran += 1
        ok, errors = evaluate_case(case)
        status = "PASS" if ok else "FAIL"
        print(f"[{ran}] {status}  {case_id}")
        if not ok:
            failures += 1
            for err in errors:
                print(f"     - {err}")
            question = case.get("question") or ""
            print(f"     q={question}")

    print("=" * 72)
    if failures:
        print(f"DONE with {failures} failure(s) / {ran} case(s)")
        return 1
    print(f"DONE — all {ran} case(s) passed")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run golden ask-pipeline evaluation")
    parser.add_argument(
        "--golden",
        type=Path,
        default=GOLDEN_PATH,
        help="Path to golden.yaml",
    )
    parser.add_argument(
        "--only",
        action="append",
        dest="only",
        help="Run only this case id (repeatable)",
    )
    args = parser.parse_args(argv)
    only = set(args.only) if args.only else None
    return run_suite(path=args.golden, only=only)


if __name__ == "__main__":
    raise SystemExit(main())
