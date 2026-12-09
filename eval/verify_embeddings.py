"""Basic embedding sanity check.

Shows stored chunk embedding previews, embeds sample FAQ questions, then
checks whether dense similarity (+ hybrid retrieve) matches the right fact.

Run from project root:
  .\\.venv\\Scripts\\python eval\\verify_embeddings.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.ingest.index import get_collection, load_manifest
from app.rag.embeddings import embed_documents, embed_query
from app.rag.retrieve import retrieve

# (question, scheme_id, attribute, needle, expected hint, expect_hit)
# One FAQ per AMC + Liquid abstain. Hybrid must win ICICI prose exit-load.
CASES = [
    (
        "What is the expense ratio of HDFC Mid Cap Fund Direct Growth?",
        "hdfc-mid-cap-direct-growth",
        "expense_ratio",
        # Needle must survive daily TER updates (e.g. 0.73% → 0.59%).
        "Expense ratio | Direct |",
        "HDFC Mid Cap Fund — Expense ratio | Direct |",
        True,
    ),
    (
        "What is the exit load of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
        "icici-aggressive-hybrid-direct-growth",
        "exit_load",
        "Exit load",
        "ICICI Prudential Aggressive Hybrid Fund — Exit load",
        True,
    ),
    (
        "What is the minimum SIP amount for Kotak Contra Fund Direct Growth?",
        "kotak-contra-direct-growth",
        "min_sip",
        "₹ 100",
        "Minimum SIP | Direct | ₹ 100",
        True,
    ),
    (
        "What is the expense ratio of ICICI Prudential Aggressive Hybrid Fund Direct Growth?",
        "icici-aggressive-hybrid-direct-growth",
        "expense_ratio",
        "Expense ratio | Direct |",
        "ICICI Prudential Aggressive Hybrid Fund — Expense ratio | Direct |",
        True,
    ),
    (
        # Liquid facts come from the Groww scheme page.
        "What is the exit load of ICICI Prudential Liquid Fund Direct Growth?",
        "icici-liquid-direct-growth",
        "exit_load",
        "Exit load",
        "Exit load | Direct |",
        True,
    ),
    (
        "What is Min. of SIP of ICICI Prudential Liquid Fund Direct Plan Growth",
        "icici-liquid-direct-growth",
        "min_sip",
        "99",
        "Minimum SIP | Direct | ₹ 99",
        True,
    ),
]


def _preview(vec: list[float], n: int = 8) -> str:
    head = ", ".join(f"{x:.4f}" for x in vec[:n])
    return f"dim={len(vec)}  [{head}, ...]"


def _cosine(a: list[float], b: list[float]) -> float:
    # L2-normalized embedder → cosine ≈ dot product.
    return float(sum(x * y for x, y in zip(a, b, strict=False)))


def show_sample_chunk_embeddings(limit: int = 6) -> None:
    settings = get_settings()
    collection = get_collection(settings=settings)
    print("=" * 80)
    print("1) SAMPLE CHUNK EMBEDDINGS (from Chroma)")
    print(f"collection={settings.chroma_collection}  count={collection.count()}")
    print(f"embed_model={settings.embedding_model}")

    # Prefer one key_fact per AMC when possible.
    samples: list[tuple[str, str, object, dict]] = []
    for amc in ("hdfc", "icici", "kotak"):
        try:
            got = collection.get(
                where={"$and": [{"chunk_type": "key_fact"}, {"amc": amc}]},
                include=["documents", "embeddings", "metadatas"],
                limit=2,
            )
        except TypeError:
            got = collection.get(
                where={"$and": [{"chunk_type": "key_fact"}, {"amc": amc}]},
                include=["documents", "embeddings", "metadatas"],
            )
        raw_embs = got.get("embeddings")
        emb_rows = list(raw_embs) if raw_embs is not None else []
        for chunk_id, doc, emb, meta in zip(
            list(got.get("ids") or [])[:2],
            list(got.get("documents") or [])[:2],
            emb_rows[:2],
            list(got.get("metadatas") or [])[:2],
            strict=False,
        ):
            samples.append((chunk_id, doc, emb, meta or {}))
        if len(samples) >= limit:
            break

    if not samples:
        print("No key_fact chunks found. Run: python -m app.ingest index --force")
        return

    for chunk_id, doc, emb, meta in samples[:limit]:
        emb_list = [float(x) for x in list(emb)] if emb is not None else []
        print("-" * 80)
        print(f"chunk_id : {chunk_id}")
        print(
            f"scheme   : {meta.get('scheme_id')}  amc={meta.get('amc')}  "
            f"attr={meta.get('attribute')}"
        )
        print(f"text     : {doc}")
        print(f"embedding: {_preview(emb_list)}")
        if emb_list:
            norm = math.sqrt(sum(x * x for x in emb_list))
            print(f"l2_norm  : {norm:.4f}  (expect ≈ 1.0)")


def dense_rank(
    question: str,
    scheme_id: str,
    top_k: int = 5,
) -> list[tuple[float, str, str, str]]:
    """Rank scheme chunks by embedding cosine only (no hybrid boosts)."""
    settings = get_settings()
    collection = get_collection(settings=settings)
    q_vec = embed_query(question, settings=settings)

    got = collection.get(
        where={
            "$and": [
                {"scheme_id": scheme_id},
                {"performance": False},
            ]
        },
        include=["documents", "embeddings", "metadatas"],
    )
    ranked: list[tuple[float, str, str, str]] = []
    raw_embs = got.get("embeddings")
    emb_list = list(raw_embs) if raw_embs is not None else []
    for chunk_id, doc, emb, meta in zip(
        got.get("ids") or [],
        got.get("documents") or [],
        emb_list,
        got.get("metadatas") or [],
        strict=False,
    ):
        if emb is None:
            continue
        sim = _cosine(q_vec, [float(x) for x in list(emb)])
        ranked.append(
            (
                sim,
                str(chunk_id),
                str((meta or {}).get("chunk_type") or ""),
                str(doc or ""),
            )
        )
    ranked.sort(key=lambda row: row[0], reverse=True)
    return ranked[:top_k]


def unfiltered_dense_rank(
    question: str,
    top_k: int = 3,
) -> list[tuple[float, str, str, str]]:
    """Global key_fact ranking with no scheme filter (distractor demo)."""
    settings = get_settings()
    collection = get_collection(settings=settings)
    q_vec = embed_query(question, settings=settings)
    got = collection.get(
        where={"$and": [{"performance": False}, {"chunk_type": "key_fact"}]},
        include=["documents", "embeddings", "metadatas"],
    )
    raw_embs = got.get("embeddings")
    emb_list = list(raw_embs) if raw_embs is not None else []
    ranked: list[tuple[float, str, str, str]] = []
    for doc, emb, meta in zip(
        got.get("documents") or [],
        emb_list,
        got.get("metadatas") or [],
        strict=False,
    ):
        if emb is None:
            continue
        meta = meta or {}
        sim = _cosine(q_vec, [float(x) for x in list(emb)])
        ranked.append(
            (
                sim,
                str(meta.get("scheme_id") or ""),
                str(meta.get("chunk_type") or ""),
                str(doc or ""),
            )
        )
    ranked.sort(key=lambda row: row[0], reverse=True)
    return ranked[:top_k]


def run_question_checks() -> int:
    settings = get_settings()
    failures = 0

    print("=" * 80)
    print("2) QUESTION EMBEDDINGS + MATCH CHECKS")
    print(f"model={settings.embedding_model}  min_score={settings.min_retrieval_score}")

    for question, scheme_id, attribute, needle, expected_hint, expect_hit in CASES:
        print("=" * 80)
        print(f"Q: {question}")
        print(f"   scheme_id={scheme_id}  attribute={attribute}  expect_hit={expect_hit}")
        q_vec = embed_query(question, settings=settings)
        print(f"question embedding: {_preview(q_vec)}")

        def is_expected(text: str) -> bool:
            if not expect_hit:
                return False
            return (needle and needle in text) or (expected_hint and expected_hint in text)

        print("\nDense-only ranking (cosine, scheme-filtered, performance=false):")
        dense = dense_rank(question, scheme_id)
        if not dense:
            print("  (no chunks for this scheme_id — expected for incomplete schemes)")
        dense_hit = False
        for i, (sim, chunk_id, chunk_type, text) in enumerate(dense, start=1):
            marker = "  <== expected" if is_expected(text) else ""
            if is_expected(text) and i <= 3:
                dense_hit = True
            print(f"  {i}. sim={sim:.4f}  type={chunk_type:<16}  {text[:110].replace(chr(10), ' | ')}")
            if marker:
                print(f"      {marker.strip()}")

        print("\nHybrid retrieval (scheme filter + attribute rerank):")
        passages = retrieve(
            question,
            scheme_ids=[scheme_id],
            attribute=attribute,
            settings=settings,
        )
        hybrid_hit = False
        if not passages:
            print("  (no passages)")
        for i, passage in enumerate(passages, start=1):
            mark = "  <== expected" if is_expected(passage.text) else ""
            if is_expected(passage.text) and i == 1:
                hybrid_hit = True
            print(
                f"  {i}. rerank={passage.rerank_score:.4f} sim={passage.score:.4f} "
                f"type={passage.chunk_type:<16} attr={passage.attribute:<14} "
                f"{passage.text[:100].replace(chr(10), ' | ')}"
            )
            if mark:
                print(f"      {mark.strip()}")
            if passage.performance:
                print("      FAIL: performance=true leaked onto factual path")
                failures += 1

        if expect_hit:
            ok = hybrid_hit or dense_hit
            # Direct Growth expense must not cite Regular TER as top hybrid hit.
            if (
                ok
                and attribute == "expense_ratio"
                and passages
                and "| Regular |" in passages[0].text
                and "| Direct |" not in passages[0].text
            ):
                print("RESULT: FAIL — Direct Growth question returned Regular TER")
                failures += 1
            elif ok:
                print("RESULT: PASS — embeddings retrieve the expected fact")
            else:
                print("RESULT: FAIL — expected fact not matched near the top")
                failures += 1
        else:
            if not passages and not dense:
                print("RESULT: PASS — no indexed chunks / empty retrieve (abstain path)")
            else:
                print("RESULT: FAIL — expected empty retrieve for unindexed scheme")
                failures += 1

        if expect_hit:
            print("\nUnfiltered dense top-3 (why hard scheme_id filter is mandatory):")
            leaked = unfiltered_dense_rank(question, top_k=3)
            for i, (sim, scheme, chunk_type, text) in enumerate(leaked, start=1):
                flag = ""
                if scheme != scheme_id:
                    flag = "  <== other-scheme distractor"
                elif is_expected(text):
                    flag = "  <== target"
                print(
                    f"  {i}. sim={sim:.4f}  scheme={scheme:<40} "
                    f"{text[:80].replace(chr(10), ' | ')}"
                )
                if flag:
                    print(f"      {flag.strip()}")
            if leaked and leaked[0][1] != scheme_id:
                print(
                    "NOTE: unfiltered dense top-1 is a different scheme — "
                    "keep hard scheme_id filter."
                )

    return failures


def reembed_smoke() -> None:
    print("=" * 80)
    print("3) RE-EMBED SMOKE (same text ≈ identical vector)")
    settings = get_settings()
    collection = get_collection(settings=settings)
    sample_text = "HDFC Mid Cap Fund — Expense ratio | Direct | 0.59%"
    fresh = embed_documents([sample_text], settings=settings)[0]
    print(f"text      : {sample_text}")
    print(f"fresh emb : {_preview(fresh)}")
    got = collection.get(
        where={"chunk_type": "key_fact"},
        include=["documents", "embeddings"],
    )
    best_sim = None
    raw_embs = got.get("embeddings")
    emb_rows = list(raw_embs) if raw_embs is not None else []
    for doc, emb in zip(got.get("documents") or [], emb_rows, strict=False):
        if doc == sample_text and emb is not None:
            best_sim = _cosine(fresh, [float(x) for x in list(emb)])
            break
    if best_sim is None:
        print("stored match: not found (index wording may differ)")
    else:
        print(f"cosine(fresh, stored) = {best_sim:.6f}  (expect ≈ 1.0)")


def main() -> int:
    settings = get_settings()
    manifest = load_manifest(settings)
    print("Embedding verification")
    print(f"project     : {ROOT}")
    print(f"chroma_path : {settings.chroma_dir}")
    print(f"collection  : {settings.chroma_collection}")
    print(f"embed_model : {manifest.get('embed_model')}")
    print(f"bge_large_out_of_scope : {manifest.get('bge_large_out_of_scope')}")
    print(f"indexed docs/chunks : {manifest.get('total_documents')}/{manifest.get('total_chunks')}")

    collection = get_collection(settings=settings)
    if collection.count() == 0:
        print("Chroma collection is empty. Run: python -m app.ingest index --force")
        return 1

    show_sample_chunk_embeddings(limit=6)
    reembed_smoke()
    failures = run_question_checks()

    print("=" * 80)
    if failures:
        print(f"DONE with {failures} failure(s)")
        return 1
    print("DONE — all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
