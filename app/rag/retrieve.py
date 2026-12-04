"""Scheme-filtered dense retrieval + attribute-aware (and Direct-plan) rerank.

Pipeline order (do not reorder) — Phase 3 work 2:
  1) resolve scheme_id / shared (+ statement AMC) before any vector search
  2) hard-filter Chroma on scheme_id + performance=false (never on attribute)
  3) dense query with BGE query prefix, candidate_k >= 8
  4) attribute-aware + Direct-plan rerank (matching atomic key_fact beats bundle)
  5) abstain (empty list) when known-attribute FAQs lack a strong match
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from typing import Any

from app.catalog import SchemeCatalog, get_catalog
from app.config import Settings, get_settings
from app.ingest.index import get_collection
from app.rag.embeddings import embed_query

# Measured: prose exit-load only enters dense ~rank 6; smaller k fails closed.
MIN_CANDIDATE_K = 8

# Attribute match on atomic key_fact must clear ~0.04–0.05 dense gaps (ICICI prose exit load).
ATTR_KEY_FACT_BOOST = 0.45
KEY_FACT_BOOST = 0.18
ATTR_OTHER_BOOST = 0.20
BUNDLE_ATTR_BOOST = 0.12
BUNDLE_BOOST = 0.06
SECTION_BOOST = 0.02
# Direct vs Regular TER dense Δ ≈ 0.003 — light plan preference is enough.
DIRECT_PLAN_BOOST = 0.03
REGULAR_PLAN_PENALTY = 0.03

ATTRIBUTE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(expense\s*ratio|\bter\b|total expense)\b", re.I), "expense_ratio"),
    (re.compile(r"\b(exit\s*load)\b", re.I), "exit_load"),
    # Covers "min SIP", "Min. of SIP", "minimum of SIP", "SIP amount", application amount.
    (
        re.compile(
            r"\b("
            r"min(?:imum|\.)?\s*(?:of\s+)?sip|"
            r"sip\s*amount|"
            r"application\s+amount|"
            r"min(?:imum)?\s+(?:investment|subscription)"
            r")\b",
            re.I,
        ),
        "min_sip",
    ),
    (re.compile(r"\b(riskometer|risk\s*o?\s*meter)\b", re.I), "riskometer"),
    (re.compile(r"\b(benchmark)\b", re.I), "benchmark"),
    (re.compile(r"\b(elss|lock[\s-]?in)\b", re.I), "elss_lock_in"),
    (re.compile(r"\b(statement|capital\s*gains?)\b", re.I), "statement_download"),
    # Live / current NAV is an explicit non-goal — detect so ask can abstain (not answer TER).
    (
        re.compile(
            r"(?i)\b("
            r"nav\b|"
            r"net\s+asset\s+value|"
            r"current\s+(?:price|nav)|"
            r"today'?s?\s+nav|"
            r"nav\s+as\s+of\s+today"
            r")"
        ),
        "nav",
    ),
)

ATTRIBUTE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "expense_ratio": ("expense ratio", "expense", "(ter)", " ter "),
    "exit_load": ("exit load", "exit"),
    "min_sip": (
        "minimum sip",
        "min sip",
        "sip",
        "application amount",
        "fresh subscription",
    ),
    "riskometer": ("riskometer",),
    "benchmark": ("benchmark",),
    "elss_lock_in": ("elss", "lock-in", "lock in", "3 year", "three year"),
    "statement_download": ("statement", "capital gain", "capital gains"),
    "nav": ("nav", "net asset value", "as on", "rs."),
}

ATTRIBUTE_LABELS_IN_TEXT: dict[str, tuple[str, ...]] = {
    "expense_ratio": ("expense ratio", "ter"),
    "exit_load": ("exit load",),
    "min_sip": ("minimum sip", "min sip", "application amount", "fresh subscription"),
    "riskometer": ("riskometer",),
    "benchmark": ("benchmark",),
    "elss_lock_in": ("elss", "lock-in", "lock in"),
    "statement_download": ("statement", "capital gain"),
    "nav": ("nav", "net asset value"),
}

_AMC_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bhdfc\b", re.I), "hdfc"),
    (re.compile(r"\b(icici|prudential)\b", re.I), "icici"),
    (re.compile(r"\bkotak\b", re.I), "kotak"),
)

_REGULAR_PLAN = re.compile(r"\bregular\b", re.I)
_DIRECT_IN_TEXT = re.compile(r"\|\s*direct\s*\|", re.I)
_REGULAR_IN_TEXT = re.compile(r"\|\s*regular\s*\|", re.I)


@dataclass
class RetrievedPassage:
    chunk_id: str
    text: str
    source_url: str
    scheme_id: str
    chunk_type: str
    attribute: str
    doc_type: str
    doc_id: str
    as_of: str
    fetched_at: str
    performance: bool
    distance: float
    score: float
    rerank_score: float
    plan: str = ""
    amc: str = ""


def detect_attribute(question: str) -> str | None:
    for pattern, name in ATTRIBUTE_PATTERNS:
        if pattern.search(question):
            return name
    return None


def detect_retrieval_amc(
    question: str,
    catalog: SchemeCatalog | None = None,
) -> str | None:
    """Resolve AMC for statement routing (scheme mention or explicit AMC token)."""
    catalog = catalog or get_catalog()
    hits = catalog.detect_schemes(question)
    if len(hits) == 1:
        scheme = catalog.get_scheme(hits[0])
        if scheme is not None and scheme.amc:
            return scheme.amc.lower()

    found: list[str] = []
    for pattern, amc in _AMC_PATTERNS:
        if pattern.search(question) and amc not in found:
            found.append(amc)
    if len(found) == 1:
        return found[0]
    return None


def detect_retrieval_scheme_ids(question: str, catalog: SchemeCatalog | None = None) -> list[str]:
    """
    Return scheme_ids to hard-filter on.
    - one catalog scheme → that id
    - ELSS / statements → [] (Groww-only corpus; abstain)
    - multiple schemes → empty (caller should refuse upstream)
    - unknown / none → empty (caller should abstain)

    Never search the full collection for scheme FAQs.
    """
    catalog = catalog or get_catalog()
    attribute = detect_attribute(question)
    lowered = question.lower()

    # Shared topics are out of the Groww-only corpus → abstain (no Chroma).
    if attribute == "elss_lock_in" or any(
        token in lowered for token in ("elss", "lock-in", "lock in")
    ):
        return []

    if attribute == "statement_download" or any(
        token in lowered for token in ("statement", "capital gains", "capital gain")
    ):
        return []

    hits = catalog.detect_schemes(question)
    if len(hits) > 1:
        return []
    if len(hits) == 1:
        return hits
    return []


def prefers_direct_plan(question: str) -> bool:
    """Default product scope is Direct Growth unless the user asks for Regular."""
    return not bool(_REGULAR_PLAN.search(question or ""))


def _chunk_plan(metadata: dict[str, Any], document: str) -> str:
    plan = str(metadata.get("plan") or "").strip().lower()
    if plan in {"direct", "regular"}:
        return plan
    if _DIRECT_IN_TEXT.search(document):
        return "direct"
    if _REGULAR_IN_TEXT.search(document):
        return "regular"
    return plan


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _bundle_covers_attribute(text: str, attribute: str | None) -> bool:
    if not attribute:
        return False
    lowered = f" {text.lower()} "
    for label in ATTRIBUTE_LABELS_IN_TEXT.get(attribute, ()):
        if label.lower() in lowered:
            return True
    return False


def _keyword_overlap(question: str, passage: str, attribute: str | None) -> float:
    q = _tokenize(question)
    p = _tokenize(passage)
    if not q or not p:
        return 0.0
    overlap = len(q & p) / max(len(q), 1)
    bonus = 0.0
    if attribute:
        lowered = f" {passage.lower()} "
        for word in ATTRIBUTE_KEYWORDS.get(attribute, ()):
            if word.lower() in lowered:
                bonus += 0.03
    return overlap + bonus


def _rerank_score(
    *,
    distance: float,
    metadata: dict[str, Any],
    question: str,
    attribute: str | None,
    document: str,
    prefer_direct: bool,
) -> float:
    """
    Boost hierarchy from embedding research:
      matching atomic key_fact  >  other key_fact / attr match  >  bundle  >  narrative
    Plus light Direct-plan preference so Direct TER beats near-tied Regular.
    Bundles must not beat a matching atomic key_fact.
    """
    similarity = max(0.0, 1.0 - float(distance))
    score = similarity

    chunk_type = str(metadata.get("chunk_type") or "")
    chunk_attr = str(metadata.get("attribute") or "")
    doc_type = str(metadata.get("doc_type") or "")
    plan = _chunk_plan(metadata, document)
    attr_match = bool(attribute and chunk_attr == attribute)
    bundle_match = chunk_type == "key_fact_bundle" and _bundle_covers_attribute(document, attribute)

    # Largest boost: atomic key_fact with matching attribute (~0.45 clears prose gaps).
    if chunk_type == "key_fact" and attr_match:
        score += ATTR_KEY_FACT_BOOST
    # Medium: key_fact without attr match, or non-key_fact with attr metadata match.
    elif chunk_type == "key_fact":
        score += KEY_FACT_BOOST
    elif attr_match:
        score += ATTR_OTHER_BOOST
    # Smaller: bundle that mentions the attribute (fallback only).
    elif bundle_match:
        score += BUNDLE_ATTR_BOOST
    elif chunk_type == "key_fact_bundle":
        score += BUNDLE_BOOST
    elif chunk_type == "section_pack":
        score += SECTION_BOOST

    if doc_type in {"scheme_page", "factsheet"}:
        score += 0.04
    elif doc_type == "nav_table":
        # AMFI NAVAll — prefer over monthly factsheet NAV when asking for NAV.
        score += 0.06 if attribute == "nav" else 0.03
    elif doc_type in {"category_page", "investor_services", "education"}:
        score += 0.02

    if attribute == "nav" and str(metadata.get("extraction") or "") == "amfi_navall":
        score += 0.05

    # Direct Growth default: break Direct vs Regular ties (measured Δ ≈ 0.003).
    if prefer_direct:
        if plan == "direct" or (chunk_type == "key_fact" and _DIRECT_IN_TEXT.search(document)):
            score += DIRECT_PLAN_BOOST
        elif plan == "regular" or (chunk_type == "key_fact" and _REGULAR_IN_TEXT.search(document)):
            score -= REGULAR_PLAN_PENALTY

    # Tie-break only.
    score += 0.08 * _keyword_overlap(question, document, attribute)
    return score


def _has_strong_attribute_support(
    passages: list[RetrievedPassage],
    *,
    attribute: str,
    floor: float,
) -> bool:
    for passage in passages:
        if passage.score < floor:
            continue
        if passage.chunk_type == "key_fact" and passage.attribute == attribute:
            return True
        if passage.chunk_type == "key_fact_bundle" and _bundle_covers_attribute(passage.text, attribute):
            return True
    return False


def retrieve(
    question: str,
    *,
    scheme_ids: list[str] | None = None,
    attribute: str | None = None,
    amc: str | None = None,
    top_k: int | None = None,
    candidate_k: int | None = None,
    settings: Settings | None = None,
    catalog: SchemeCatalog | None = None,
) -> list[RetrievedPassage]:
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    attribute = attribute if attribute is not None else detect_attribute(question)
    scheme_ids = scheme_ids if scheme_ids is not None else detect_retrieval_scheme_ids(question, catalog)

    # Never search the full collection for scheme FAQs.
    if not scheme_ids:
        return []

    # Statement path: require a resolvable AMC and hard-filter shared docs by amc.
    if attribute == "statement_download" or (
        scheme_ids == ["shared"]
        and any(token in question.lower() for token in ("statement", "capital gains", "capital gain"))
    ):
        amc = amc if amc is not None else detect_retrieval_amc(question, catalog)
        if not amc:
            return []

    top_k = top_k or settings.retrieval_top_k
    # Floor at 8 so prose key_facts that lose dense (rank ~6) still reach rerank.
    configured_k = candidate_k if candidate_k is not None else settings.retrieval_candidate_k
    candidate_k = max(int(configured_k), MIN_CANDIDATE_K)

    collection = get_collection(settings=settings)
    if collection.count() == 0:
        return []

    query_vec = embed_query(question, settings=settings)
    prefer_direct = prefers_direct_plan(question)

    and_clauses: list[dict[str, Any]] = [
        {"performance": False},
    ]
    if len(scheme_ids) == 1:
        and_clauses.insert(0, {"scheme_id": scheme_ids[0]})
    else:
        and_clauses.insert(0, {"scheme_id": {"$in": scheme_ids}})
    if amc:
        and_clauses.append({"amc": amc.lower()})

    where: dict[str, Any] = {"$and": and_clauses}

    result = collection.query(
        query_embeddings=[query_vec],
        n_results=min(candidate_k, max(collection.count(), 1)),
        where=where,
        include=["documents", "metadatas", "distances"],
    )

    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    ids = (result.get("ids") or [[]])[0]

    scored: list[RetrievedPassage] = []
    coarse_floor = float(settings.min_retrieval_score)

    for chunk_id, document, metadata, distance in zip(ids, documents, metadatas, distances, strict=False):
        metadata = dict(metadata or {})
        if bool(metadata.get("performance")):
            continue

        distance_f = float(distance)
        similarity = max(0.0, 1.0 - distance_f)
        document_text = str(document or "")
        plan = _chunk_plan(metadata, document_text)

        # Coarse floor: keep MIN_RETRIEVAL_SCORE soft; correctness uses attribute floor below.
        if similarity < coarse_floor:
            chunk_type = str(metadata.get("chunk_type") or "")
            chunk_attr = str(metadata.get("attribute") or "")
            allow_soft = chunk_type in {"key_fact", "key_fact_bundle"} and (
                not attribute
                or chunk_attr == attribute
                or (chunk_type == "key_fact_bundle" and _bundle_covers_attribute(document_text, attribute))
            )
            if not allow_soft:
                continue

        rerank = _rerank_score(
            distance=distance_f,
            metadata=metadata,
            question=question,
            attribute=attribute,
            document=document_text,
            prefer_direct=prefer_direct,
        )

        scored.append(
            RetrievedPassage(
                chunk_id=str(chunk_id),
                text=document_text,
                source_url=str(metadata.get("source_url") or ""),
                scheme_id=str(metadata.get("scheme_id") or ""),
                chunk_type=str(metadata.get("chunk_type") or ""),
                attribute=str(metadata.get("attribute") or ""),
                doc_type=str(metadata.get("doc_type") or ""),
                doc_id=str(metadata.get("doc_id") or ""),
                as_of=str(metadata.get("as_of") or ""),
                fetched_at=str(metadata.get("fetched_at") or ""),
                performance=False,
                distance=distance_f,
                score=similarity,
                rerank_score=rerank,
                plan=plan,
                amc=str(metadata.get("amc") or ""),
            )
        )

    scored.sort(key=lambda item: item.rerank_score, reverse=True)
    top = scored[:top_k]

    # Known-attribute FAQs: require a matching key_fact/bundle above the practical floor (~0.70).
    # Shared education/services pages often lack atomic key_facts — allow section packs there.
    if attribute and attribute not in {"statement_download", "elss_lock_in"}:
        if not _has_strong_attribute_support(
            top,
            attribute=attribute,
            floor=float(settings.attribute_min_similarity),
        ):
            # Also inspect full scored list before giving up — top_k might be all siblings.
            if not _has_strong_attribute_support(
                scored,
                attribute=attribute,
                floor=float(settings.attribute_min_similarity),
            ):
                return []
            # Promote attribute-matching candidates into the returned window.
            matched = [
                item
                for item in scored
                if item.score >= float(settings.attribute_min_similarity)
                and (
                    (item.chunk_type == "key_fact" and item.attribute == attribute)
                    or (
                        item.chunk_type == "key_fact_bundle"
                        and _bundle_covers_attribute(item.text, attribute)
                    )
                )
            ]
            rest = [item for item in scored if item not in matched]
            top = (matched + rest)[:top_k]

    return top


# Per-AMC regression anchors (Phase 3 exit gate). Liquid has no vectors → empty.
EXAMPLE_QUESTIONS: tuple[tuple[str, str, str, str, bool], ...] = (
    (
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        "hdfc-mid-cap-direct-growth",
        "expense_ratio",
        "0.73",
        True,
    ),
    (
        "What is the exit load of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
        "icici-aggressive-hybrid-direct-growth",
        "exit_load",
        "Exit load",
        True,
    ),
    (
        "What is the minimum SIP amount for Kotak Contra Fund Direct Growth?",
        "kotak-contra-direct-growth",
        "min_sip",
        "100",
        True,
    ),
    (
        "What is the exit load of ICICI Prudential Liquid Fund Direct Growth?",
        "icici-liquid-direct-growth",
        "exit_load",
        "",
        False,
    ),
)


def debug_example_questions() -> int:
    catalog = get_catalog()
    allowlist = catalog.allowlist_hosts
    failures = 0

    for question, scheme_id, attribute, needle, expect_hit in EXAMPLE_QUESTIONS:
        print("=" * 80)
        print(question)
        print(f"scheme={scheme_id} attribute={attribute} expect_hit={expect_hit}")
        passages = retrieve(question, scheme_ids=[scheme_id], attribute=attribute)

        if not expect_hit:
            if passages:
                print("FAIL: expected empty retrieve for unindexed scheme")
                failures += 1
            else:
                print("PASS: empty retrieve (abstain path)")
            continue

        if not passages:
            print("FAIL: no passages")
            failures += 1
            continue

        for rank, passage in enumerate(passages, start=1):
            print(
                f"[{rank}] score={passage.rerank_score:.3f} sim={passage.score:.3f} "
                f"type={passage.chunk_type} attr={passage.attribute} "
                f"plan={passage.plan or '-'} scheme={passage.scheme_id} "
                f"perf={passage.performance}"
            )
            print(f"     url={passage.source_url}")
            print(f"     text={passage.text[:180].replace(chr(10), ' | ')}")

        top = passages[0]
        host_ok = any(
            top.source_url.startswith(f"https://{host}/") or top.source_url.startswith(f"http://{host}/")
            for host in allowlist
        )
        if top.performance:
            print("FAIL: performance chunk returned")
            failures += 1
        elif not host_ok:
            print("FAIL: source host not allowlisted")
            failures += 1
        elif top.scheme_id != scheme_id:
            print("FAIL: wrong scheme")
            failures += 1
        elif top.chunk_type != "key_fact" or top.attribute != attribute:
            print("FAIL: top hit is not the matching atomic key_fact")
            failures += 1
        elif needle and needle not in top.text.replace(",", ""):
            print("FAIL: expected needle missing from top key_fact")
            failures += 1
        elif attribute == "expense_ratio" and prefers_direct_plan(question):
            if top.plan == "regular" or ("| Regular |" in top.text and "| Direct |" not in top.text):
                print("FAIL: Direct Growth question returned Regular TER")
                failures += 1
            else:
                print("PASS")
        else:
            print("PASS")

    # Direct vs Regular near-tie: ICICI expense must prefer Direct.
    print("=" * 80)
    q = "What is the expense ratio of ICICI Prudential Aggressive Hybrid Fund Direct Growth?"
    print(q)
    print("Direct-plan preference check")
    passages = retrieve(
        q,
        scheme_ids=["icici-aggressive-hybrid-direct-growth"],
        attribute="expense_ratio",
    )
    if not passages:
        print("FAIL: no passages")
        failures += 1
    elif passages[0].attribute != "expense_ratio" or passages[0].chunk_type != "key_fact":
        print("FAIL: top is not expense key_fact")
        failures += 1
    elif "| Direct |" not in passages[0].text or "0.79%" not in passages[0].text:
        print(f"FAIL: expected Direct 0.79% TER, got: {passages[0].text[:120]}")
        failures += 1
    else:
        print(f"PASS: {passages[0].text[:100]}")

    # Cross-scheme: filtered Mid Cap expense must not return Multi/Small Cap.
    print("=" * 80)
    q = "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?"
    print("Cross-scheme distractor check (scheme filter on)")
    passages = retrieve(
        q,
        scheme_ids=["hdfc-mid-cap-direct-growth"],
        attribute="expense_ratio",
    )
    bad = [p for p in passages if p.scheme_id != "hdfc-mid-cap-direct-growth"]
    if bad:
        print(f"FAIL: leaked schemes {[p.scheme_id for p in bad]}")
        failures += 1
    elif not passages:
        print("FAIL: no passages")
        failures += 1
    else:
        print(f"PASS: only scheme={passages[0].scheme_id}")

    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retrieve passages for FAQ questions")
    parser.add_argument("question", nargs="?", help="Single question to retrieve")
    parser.add_argument("--scheme-id", action="append", dest="scheme_ids")
    parser.add_argument("--examples", action="store_true", help="Run per-AMC regression examples")
    args = parser.parse_args(argv)

    if args.examples or not args.question:
        return debug_example_questions()

    passages = retrieve(args.question, scheme_ids=args.scheme_ids)
    if not passages:
        print("No passages under threshold / filters.")
        return 1
    for rank, passage in enumerate(passages, start=1):
        print(json.dumps({"rank": rank, **asdict(passage)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
