"""Allowlisted offline fetcher for catalog documents (Groww-only corpus).

Saves successful snapshots under ``corpus/raw/<doc_id>/`` with meta.json.
Non-200 / empty / blocked responses are reported and skipped — no empty
fact placeholders are written.

Ingest order follows the catalog: scheme Groww pages, then shared Groww refusal/PII.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.catalog import (
    EXPECTED_AMCS,
    CatalogDocument,
    CatalogError,
    SchemeCatalog,
    assert_fetchable_url,
    get_catalog,
)
from app.config import PROJECT_ROOT, Settings, get_settings

# AMC / WAF sites often return 403 for sparse clients; use a normal browser profile.
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "application/pdf,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}
DEFAULT_TIMEOUT_SECONDS = 60.0

# Shared regulator / education docs (no AMC) come last after AMC scheme docs.
_AMC_FETCH_ORDER = {amc: index for index, amc in enumerate(EXPECTED_AMCS)}


@dataclass
class FetchRecord:
    doc_id: str
    doc_type: str
    scheme_id: str | None
    amc: str | None
    source_url: str
    http_status: int | None
    fetched_at: str | None
    content_hash: str | None
    content_type: str | None
    filename: str | None
    path: str | None
    ok: bool
    error: str | None = None


@dataclass
class FetchReport:
    fetched_at: str
    raw_dir: str
    succeeded: list[FetchRecord]
    skipped: list[FetchRecord]

    @property
    def ok_count(self) -> int:
        return len(self.succeeded)

    @property
    def skip_count(self) -> int:
        return len(self.skipped)


def raw_corpus_dir(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    return Path(settings.corpus_dir) / "raw"


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _guess_extension(url: str, content_type: str | None) -> str:
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype == "application/pdf" or urlparse(url).path.lower().endswith(".pdf"):
        return ".pdf"
    if ctype in {"text/html", "application/xhtml+xml"} or "html" in ctype:
        return ".html"
    if ctype in {"application/json", "text/json"}:
        return ".json"
    if ctype.startswith("text/"):
        return ".txt"
    path = urlparse(url).path.lower()
    for ext in (".pdf", ".html", ".htm", ".json", ".txt"):
        if path.endswith(ext):
            return ".html" if ext == ".htm" else ext
    return ".bin"


def _doc_dir(raw_dir: Path, doc_id: str) -> Path:
    return raw_dir / doc_id


def _fetch_sort_key(doc: CatalogDocument) -> tuple[int, str, str]:
    """HDFC → ICICI → Kotak scheme docs, then shared regulators."""
    amc = (doc.amc or "").lower()
    if amc in _AMC_FETCH_ORDER:
        return (_AMC_FETCH_ORDER[amc], doc.scheme_id or "", doc.doc_id)
    return (len(_AMC_FETCH_ORDER), doc.scheme_id or "shared", doc.doc_id)


def _write_success(
    *,
    raw_dir: Path,
    doc: CatalogDocument,
    body: bytes,
    content_type: str | None,
    http_status: int,
) -> FetchRecord:
    fetched_at = _utc_today()
    content_hash = _sha256(body)
    ext = _guess_extension(doc.url, content_type)
    filename = f"content{ext}"
    target_dir = _doc_dir(raw_dir, doc.doc_id)
    target_dir.mkdir(parents=True, exist_ok=True)

    content_path = target_dir / filename
    content_path.write_bytes(body)

    # Remove stale content.* files from a previous format (e.g. html → pdf).
    for stale in target_dir.glob("content.*"):
        if stale.name != filename:
            stale.unlink(missing_ok=True)

    meta = {
        "doc_id": doc.doc_id,
        "doc_type": doc.doc_type,
        "scheme_id": doc.scheme_id,
        "amc": doc.amc,
        "source_url": doc.url,
        "fetched_at": fetched_at,
        "fetched_at_iso": _utc_now_iso(),
        "content_hash": content_hash,
        "http_status": http_status,
        "content_type": content_type,
        "filename": filename,
        "byte_length": len(body),
    }
    (target_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return FetchRecord(
        doc_id=doc.doc_id,
        doc_type=doc.doc_type,
        scheme_id=doc.scheme_id,
        amc=doc.amc,
        source_url=doc.url,
        http_status=http_status,
        fetched_at=fetched_at,
        content_hash=content_hash,
        content_type=content_type,
        filename=filename,
        path=str(content_path.relative_to(PROJECT_ROOT)),
        ok=True,
    )


def _skip_record(
    doc: CatalogDocument,
    *,
    http_status: int | None,
    error: str,
) -> FetchRecord:
    return FetchRecord(
        doc_id=doc.doc_id,
        doc_type=doc.doc_type,
        scheme_id=doc.scheme_id,
        amc=doc.amc,
        source_url=doc.url,
        http_status=http_status,
        fetched_at=None,
        content_hash=None,
        content_type=None,
        filename=None,
        path=None,
        ok=False,
        error=error,
    )


def fetch_document(
    doc: CatalogDocument,
    *,
    raw_dir: Path,
    allowlist_hosts: frozenset[str],
    client: httpx.Client,
) -> FetchRecord:
    """Fetch one catalog document. Writes files only on HTTP 200 with non-empty body."""
    try:
        assert_fetchable_url(doc.url, allowlist_hosts)
    except CatalogError as exc:
        return _skip_record(doc, http_status=None, error=str(exc))

    try:
        # AMFI NAVAll.txt is ~1.5MB; allow a longer read than the default page timeout.
        request_timeout = client.timeout
        if doc.doc_id == "amfi-nav-all":
            request_timeout = httpx.Timeout(180.0, connect=30.0)
        response = client.get(doc.url, follow_redirects=True, timeout=request_timeout)
    except httpx.HTTPError as exc:
        return _skip_record(doc, http_status=None, error=f"request_error: {exc}")

    status = response.status_code
    if status != 200:
        return _skip_record(
            doc,
            http_status=status,
            error=f"non_200_status: {status}",
        )

    body = response.content
    if not body:
        return _skip_record(
            doc,
            http_status=status,
            error="empty_body",
        )

    # Final URL host after redirects must still be allowlisted.
    try:
        assert_fetchable_url(str(response.url), allowlist_hosts)
    except CatalogError as exc:
        return _skip_record(doc, http_status=status, error=f"redirect_blocked: {exc}")

    content_type = response.headers.get("content-type")
    return _write_success(
        raw_dir=raw_dir,
        doc=doc,
        body=body,
        content_type=content_type,
        http_status=status,
    )


def fetch_all(
    *,
    catalog: SchemeCatalog | None = None,
    settings: Settings | None = None,
    doc_ids: set[str] | None = None,
    amcs: set[str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> FetchReport:
    """Download every fetchable catalog document (or a filtered subset)."""
    settings = settings or get_settings()
    catalog = catalog or get_catalog()
    raw_dir = raw_corpus_dir(settings)
    raw_dir.mkdir(parents=True, exist_ok=True)

    documents = catalog.iter_fetchable_documents()
    if doc_ids is not None:
        documents = [doc for doc in documents if doc.doc_id in doc_ids]
    if amcs is not None:
        amc_keys = {item.strip().lower() for item in amcs}
        documents = [
            doc
            for doc in documents
            if (doc.amc or "").lower() in amc_keys
            or (doc.amc is None and "shared" in amc_keys)
        ]
    documents = sorted(documents, key=_fetch_sort_key)

    succeeded: list[FetchRecord] = []
    skipped: list[FetchRecord] = []

    with httpx.Client(headers=DEFAULT_HEADERS, timeout=timeout) as client:
        for doc in documents:
            record = fetch_document(
                doc,
                raw_dir=raw_dir,
                allowlist_hosts=catalog.allowlist_hosts,
                client=client,
            )
            if record.ok:
                succeeded.append(record)
                print(f"OK  {doc.doc_id}  {record.http_status}  {record.path}")
            else:
                skipped.append(record)
                print(
                    f"SKIP  {doc.doc_id}  status={record.http_status}  {record.error}",
                    file=sys.stderr,
                )

    report = FetchReport(
        fetched_at=_utc_now_iso(),
        raw_dir=str(raw_dir.relative_to(PROJECT_ROOT)),
        succeeded=succeeded,
        skipped=skipped,
    )
    _write_report(raw_dir, report)
    return report


def _write_report(raw_dir: Path, report: FetchReport) -> Path:
    payload = {
        "fetched_at": report.fetched_at,
        "raw_dir": report.raw_dir,
        "ok_count": report.ok_count,
        "skip_count": report.skip_count,
        "succeeded": [asdict(item) for item in report.succeeded],
        "skipped": [asdict(item) for item in report.skipped],
    }
    path = raw_dir / "_fetch_report.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch allowlisted catalog documents into corpus/raw/<doc_id>/",
    )
    parser.add_argument(
        "--doc-id",
        action="append",
        dest="doc_ids",
        help="Fetch only this doc_id (repeatable). Default: all catalog documents.",
    )
    parser.add_argument(
        "--amc",
        action="append",
        dest="amcs",
        choices=[*EXPECTED_AMCS, "shared"],
        help="Fetch only this AMC (or shared). Repeatable. Default: all.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Per-request timeout in seconds (default {DEFAULT_TIMEOUT_SECONDS}).",
    )
    args = parser.parse_args(argv)

    doc_ids = set(args.doc_ids) if args.doc_ids else None
    amcs = set(args.amcs) if args.amcs else None
    report = fetch_all(doc_ids=doc_ids, amcs=amcs, timeout=args.timeout)
    print(
        f"Fetch complete: {report.ok_count} ok, {report.skip_count} skipped. "
        f"Report: {report.raw_dir}/_fetch_report.json"
    )
    # Non-zero only if everything failed; partial success is acceptable.
    if report.ok_count == 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
