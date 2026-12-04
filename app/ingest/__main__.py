"""Unified ingest CLI: python -m app.ingest <fetch|parse|chunk|index|all>."""

from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ingest",
        description="Offline corpus ingest pipeline (fetch → parse → chunk → index)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    fetch_parser = sub.add_parser("fetch", help="Download allowlisted catalog documents")
    fetch_parser.add_argument("--doc-id", action="append", dest="doc_ids")
    fetch_parser.add_argument(
        "--amc",
        action="append",
        dest="amcs",
        choices=["hdfc", "icici", "kotak", "shared"],
    )
    fetch_parser.add_argument("--timeout", type=float, default=None)

    parse_parser = sub.add_parser("parse", help="Parse raw snapshots into parsed.json")
    parse_parser.add_argument("--doc-id", action="append", dest="doc_ids")

    chunk_parser = sub.add_parser("chunk", help="Chunk parsed.json into chunks.json")
    chunk_parser.add_argument("--doc-id", action="append", dest="doc_ids")

    index_parser = sub.add_parser("index", help="Embed chunks into Chroma mf_facts")
    index_parser.add_argument("--doc-id", action="append", dest="doc_ids")
    index_parser.add_argument("--force", action="store_true")

    all_parser = sub.add_parser("all", help="Run fetch → parse → chunk → index")
    all_parser.add_argument("--doc-id", action="append", dest="doc_ids")
    all_parser.add_argument("--timeout", type=float, default=None)
    all_parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Reuse existing corpus/raw snapshots",
    )
    all_parser.add_argument("--force-index", action="store_true")

    args = parser.parse_args(argv)
    doc_ids = set(args.doc_ids) if getattr(args, "doc_ids", None) else None

    if args.command == "fetch":
        from app.ingest.fetch import DEFAULT_TIMEOUT_SECONDS, fetch_all

        timeout = args.timeout if args.timeout is not None else DEFAULT_TIMEOUT_SECONDS
        amcs = set(args.amcs) if getattr(args, "amcs", None) else None
        report = fetch_all(doc_ids=doc_ids, amcs=amcs, timeout=timeout)
        print(
            f"Fetch complete: {report.ok_count} ok, {report.skip_count} skipped. "
            f"Report: {report.raw_dir}/_fetch_report.json"
        )
        return 0 if report.ok_count else 1

    if args.command == "parse":
        from app.ingest.parse import main as parse_main

        argv_parse: list[str] = []
        if doc_ids:
            for doc_id in sorted(doc_ids):
                argv_parse.extend(["--doc-id", doc_id])
        return parse_main(argv_parse)

    if args.command == "chunk":
        from app.ingest.chunk import main as chunk_main

        argv_chunk: list[str] = []
        if doc_ids:
            for doc_id in sorted(doc_ids):
                argv_chunk.extend(["--doc-id", doc_id])
        return chunk_main(argv_chunk)

    if args.command == "index":
        from app.catalog import get_catalog
        from app.ingest.index import build_index

        # Default to catalog documents only (Groww-only corpus).
        if doc_ids is None:
            doc_ids = {doc.doc_id for doc in get_catalog().iter_fetchable_documents()}
        results = build_index(doc_ids=doc_ids, force=args.force)
        return 0 if any(item.chunk_count for item in results) else 1

    if args.command == "all":
        from app.catalog import get_catalog
        from app.ingest.chunk import chunk_all
        from app.ingest.fetch import DEFAULT_TIMEOUT_SECONDS, fetch_all
        from app.ingest.index import build_index
        from app.ingest.parse import parse_all

        # Default to catalog documents only so stale AMC/AMFI raw dirs are not re-indexed.
        if doc_ids is None:
            catalog = get_catalog()
            doc_ids = {doc.doc_id for doc in catalog.iter_fetchable_documents()}

        if not args.skip_fetch:
            timeout = args.timeout if args.timeout is not None else DEFAULT_TIMEOUT_SECONDS
            report = fetch_all(doc_ids=doc_ids, timeout=timeout)
            print(
                f"Fetch complete: {report.ok_count} ok, {report.skip_count} skipped."
            )
            if report.ok_count == 0:
                return 1
        parsed = parse_all(doc_ids=doc_ids)
        print(f"Parse complete: {len(parsed)} document(s).")
        if not parsed:
            return 1
        chunked = chunk_all(doc_ids=doc_ids)
        ok = sum(1 for item in chunked if not item.skipped)
        print(
            f"Chunk complete: {ok} document(s), "
            f"{sum(item.chunk_count for item in chunked)} chunks."
        )
        if not ok:
            return 1
        indexed = build_index(doc_ids=doc_ids, force=args.force_index)
        return 0 if any(item.chunk_count for item in indexed) else 1

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
