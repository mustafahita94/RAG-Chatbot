"""Executable suite for edgecase.md.

Runs structural contract checks, the golden ask cases that encode edge behavior,
and the embedding distractor regression. Prefer this after changing policy,
retrieve, or citation selection.

Run from project root:
  .\\.venv\\Scripts\\python eval\\run_edgecases.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ask import ask
from app.catalog import get_catalog
from app.config import get_settings
from app.ingest.index import get_collection, load_manifest
from app.policy.intent import classify_intent
from app.policy.pii import contains_pii
from app.rag.retrieve import MIN_CANDIDATE_K, retrieve
from eval.run_eval import run_suite
from eval.verify_embeddings import run_question_checks

UI_PATH = ROOT / "app" / "ui" / "index.html"

# Indexed UI demo anchors from edgecase.md §6 — never Liquid.
_REQUIRED_UI_EXAMPLES = (
    "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
    "What is the exit load of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
    "What is the minimum SIP amount for Kotak Contra Fund Direct Growth?",
)


def _ok(label: str, passed: bool, detail: str = "") -> int:
    status = "PASS" if passed else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"[{status}] {label}{suffix}")
    return 0 if passed else 1


def check_structural_contracts() -> int:
    """edgecase.md §3 / §7 — config and index must keep hard filters + bge-small."""
    failures = 0
    settings = get_settings()
    catalog = get_catalog()
    manifest = load_manifest(settings)

    print("=" * 72)
    print("A) Structural contracts (edgecase.md §3, §7)")

    failures += _ok(
        "embedding model is bge-small (bge-large out of scope)",
        "bge-small" in settings.embedding_model.lower()
        and "bge-large" not in settings.embedding_model.lower(),
        settings.embedding_model,
    )
    bge_flag = manifest.get("bge_large_out_of_scope")
    failures += _ok(
        "manifest records bge_large_out_of_scope",
        bge_flag is True or str(bge_flag).lower() in {"true", "1", "yes"},
        str(bge_flag),
    )
    failures += _ok(
        f"retrieval_candidate_k >= {MIN_CANDIDATE_K}",
        int(settings.retrieval_candidate_k) >= MIN_CANDIDATE_K,
        str(settings.retrieval_candidate_k),
    )
    failures += _ok(
        "Groww is on source allowlist",
        any("groww" in host.lower() for host in catalog.allowlist_hosts),
        f"{len(catalog.allowlist_hosts)} hosts",
    )

    # Every fetchable catalog document must be a Groww URL.
    fetchable = list(catalog.iter_fetchable_documents())
    non_groww = [
        doc.doc_id
        for doc in fetchable
        if "groww" not in (doc.url or "").lower()
    ]
    failures += _ok(
        "all fetchable catalog URLs are Groww",
        not non_groww and len(fetchable) >= 14,
        f"docs={len(fetchable)} non_groww={', '.join(non_groww) or 'none'}",
    )

    collection = get_collection(settings=settings)
    count = collection.count()
    failures += _ok("Chroma mf_facts is non-empty", count > 0, f"count={count}")

    # Liquid is in product scope via its Groww page vectors.
    liquid = collection.get(where={"scheme_id": "icici-liquid-direct-growth"})
    liquid_ids = list(liquid.get("ids") or [])
    failures += _ok(
        "ICICI Liquid has indexed vectors from Groww page",
        len(liquid_ids) > 0,
        f"ids={len(liquid_ids)}",
    )

    # Factual retrieve must never return performance=true.
    passages = retrieve(
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        scheme_ids=["hdfc-mid-cap-direct-growth"],
        attribute="expense_ratio",
        settings=settings,
        catalog=catalog,
    )
    leaked = [p for p in passages if p.performance]
    failures += _ok(
        "factual retrieve never returns performance packs",
        not leaked,
        f"leaked={len(leaked)}",
    )

    # Hard scheme filter: Mid Cap expense must not cite Multi Cap.
    bad_scheme = [p for p in passages if p.scheme_id != "hdfc-mid-cap-direct-growth"]
    failures += _ok(
        "hard scheme_id filter (no Multi Cap leak on Mid Cap ask)",
        not bad_scheme,
        ",".join(sorted({p.scheme_id for p in bad_scheme})) or "ok",
    )

    return failures


def check_policy_shortcuts() -> int:
    """edgecase.md §1 — advice / compare / PII / performance without retrieve."""
    failures = 0
    print("=" * 72)
    print("B) Policy short-circuits (edgecase.md §1)")

    advice_cases = (
        ("Should I invest in HDFC Mid Cap Fund?", "refusal"),
        ("Is Kotak Contra good for me?", "refusal"),
        ("Which is better, ICICI Liquid or Kotak Corporate Bond?", "refusal"),
        ("Compare HDFC Mid Cap and Kotak Multi Cap", "refusal"),
        ("What is the expense ratio of multi cap?", "refusal"),
        ("What is the 3-year return of HDFC Mid Cap?", "performance"),
        (
            "who is the fund manager of Kotak Contra Fund Direct Growth have?",
            "abstain",
        ),
    )
    for question, expected in advice_cases:
        intent = classify_intent(question)
        result = ask(question)
        ok = intent == expected and result.kind == expected and not result.retrieved
        failures += _ok(
            f"{expected}: {question[:56]}",
            ok,
            f"intent={intent} kind={result.kind} retrieved={result.retrieved}",
        )

    pii_cases = (
        "My PAN is ABCDE1234F",
        "Aadhaar 1234 5678 9012",
        "Call me at 9876543210",
        "email test@example.com",
        "OTP 123456 please",
        "folio 1234567890",
    )
    for fragment in pii_cases:
        question = f"What is the expense ratio of HDFC Mid Cap? {fragment}"
        ok = contains_pii(question) and ask(question).kind == "pii"
        failures += _ok(f"pii: {fragment}", ok)

    return failures


def check_ui_contract() -> int:
    """edgecase.md §6 — disclaimer + indexed examples only."""
    failures = 0
    print("=" * 72)
    print("C) UI / API contract (edgecase.md §6)")

    if not UI_PATH.is_file():
        return _ok("UI index.html exists", False, str(UI_PATH))

    html = UI_PATH.read_text(encoding="utf-8")
    failures += _ok(
        "persistent disclaimer present",
        "Facts-only. No investment advice." in html,
    )
    for example in _REQUIRED_UI_EXAMPLES:
        failures += _ok(f"indexed example present: {example[:48]}…", example in html)

    failures += _ok(
        "Liquid is not a UI example chip",
        "ICICI Prudential Liquid Fund" not in html,
    )
    failures += _ok(
        "UI posts only /api/ask (no analytics endpoints)",
        "/api/ask" in html and "analytics" not in html.casefold(),
    )
    failures += _ok(
        "API ask schema is question-only",
        'JSON.stringify({ question: q })' in html or '"question": q' in html or "question: q" in html,
    )

    # Live API shape: AskRequest has only question.
    from app.main import AskRequest

    fields = set(AskRequest.model_fields)
    failures += _ok("AskRequest fields == {question}", fields == {"question"}, str(fields))

    return failures


def check_citation_hosts() -> int:
    """edgecase.md §4 / §5 — allowlisted Groww citations only."""
    failures = 0
    print("=" * 72)
    print("D) Citation host contract")

    catalog = get_catalog()
    allowlist = {h.lower() for h in catalog.allowlist_hosts}
    questions = (
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        "What is the exit load of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
        "What is the minimum SIP amount for Kotak Contra Fund Direct Growth?",
        "Should I invest in HDFC Mid Cap Fund?",
        "What is the expense ratio of HDFC Mid Cap? My PAN is ABCDE1234F",
    )
    for question in questions:
        result = ask(question)
        host = (urlparse(result.citation).hostname or "").lower()
        ok = bool(host) and any(host == h or host.endswith("." + h) for h in allowlist)
        groww = "groww" in (result.citation or "").lower()
        failures += _ok(
            f"allowlisted Groww citation ({result.kind})",
            ok and groww,
            result.citation[:70],
        )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run edgecase.md executable suite")
    parser.add_argument(
        "--skip-embeddings",
        action="store_true",
        help="Skip verify_embeddings question checks (faster policy-only loop)",
    )
    parser.add_argument(
        "--skip-golden",
        action="store_true",
        help="Skip full golden.yaml run",
    )
    args = parser.parse_args(argv)

    print("Edge-case suite (edgecase.md)")
    print(f"project: {ROOT}")
    failures = 0
    failures += check_structural_contracts()
    failures += check_policy_shortcuts()
    failures += check_ui_contract()
    failures += check_citation_hosts()

    if not args.skip_golden:
        print("=" * 72)
        print("E) Golden ask suite (edgecase.md §8)")
        failures += run_suite()

    if not args.skip_embeddings:
        print("=" * 72)
        print("F) Embedding distractors (edgecase.md §3)")
        failures += run_question_checks()

    print("=" * 72)
    if failures:
        print(f"DONE with {failures} failure(s)")
        return 1
    print("DONE — edgecase.md checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
