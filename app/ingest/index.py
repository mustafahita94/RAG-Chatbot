"""Embed chunks.json into persistent Chroma collection ``mf_facts``.

Default embedder is BAAI/bge-small-en-v1.5. Documents are embedded as raw
chunk text; queries (see ``app.rag.embeddings``) use the BGE instruction
prefix. bge-large is out of scope for v1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.models.Collection import Collection

from app.config import PROJECT_ROOT, Settings, get_settings
from app.ingest.fetch import raw_corpus_dir
from app.rag.embeddings import embed_documents

# Filter metadata persisted on every vector (Phase 3 work 1).
FILTER_METADATA_KEYS = (
    "scheme_id",
    "amc",
    "performance",
    "chunk_type",
    "attribute",
    "extraction",
    "doc_type",
    "source_url",
    "as_of",
    "fetched_at",
    "doc_id",
)


@dataclass
class IndexDocResult:
    doc_id: str
    action: str  # indexed | skipped_unchanged | skipped_missing | pruned
    chunk_count: int
    reason: str | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _chunks_fingerprint(chunks: list[dict[str, Any]], embed_model: str) -> str:
    payload = {
        "embed_model": embed_model,
        "chunks": [
            {
                "chunk_id": item.get("chunk_id"),
                "text": item.get("text"),
                "performance": item.get("performance"),
                "chunk_type": item.get("chunk_type"),
                "attribute": item.get("attribute"),
                "scheme_id": item.get("scheme_id"),
                "amc": item.get("amc"),
                "extraction": item.get("extraction"),
                "source_url": item.get("source_url"),
            }
            for item in chunks
        ],
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _meta_value(value: Any) -> str | int | float | bool:
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return str(value)


def _chunk_metadata(chunk: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Persist retrieval filter fields plus display helpers for citations."""
    return {
        "chunk_id": _meta_value(chunk.get("chunk_id")),
        "chunk_type": _meta_value(chunk.get("chunk_type")),
        "doc_id": _meta_value(chunk.get("doc_id")),
        "doc_type": _meta_value(chunk.get("doc_type")),
        # Shared / regulator docs use scheme_id "shared" for hard filters.
        "scheme_id": _meta_value(chunk.get("scheme_id") or "shared"),
        "scheme_name": _meta_value(chunk.get("scheme_name")),
        "plan": _meta_value(chunk.get("plan")),
        "option": _meta_value(chunk.get("option")),
        "amc": _meta_value(chunk.get("amc")),
        "section": _meta_value(chunk.get("section")),
        "source_url": _meta_value(chunk.get("source_url")),
        "as_of": _meta_value(chunk.get("as_of")),
        "fetched_at": _meta_value(chunk.get("fetched_at")),
        "performance": bool(chunk.get("performance")),
        "attribute": _meta_value(chunk.get("attribute")),
        "extraction": _meta_value(chunk.get("extraction")),
        "token_estimate": int(chunk.get("token_estimate") or 0),
    }


def get_chroma_client(settings: Settings | None = None) -> chromadb.PersistentClient:
    settings = settings or get_settings()
    settings.chroma_dir.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(settings.chroma_dir))


def get_collection(
    client: chromadb.PersistentClient | None = None,
    settings: Settings | None = None,
) -> Collection:
    settings = settings or get_settings()
    client = client or get_chroma_client(settings)
    return client.get_or_create_collection(
        name=settings.chroma_collection,
        metadata={
            "hnsw:space": "cosine",
            "embed_model": settings.embedding_model,
            "bge_large_out_of_scope": "true",
        },
    )


def load_manifest(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    path = settings.chroma_dir / "index_manifest.json"
    if not path.is_file():
        return {
            "embed_model": settings.embedding_model,
            "collection": settings.chroma_collection,
            "bge_large_out_of_scope": True,
            "documents": {},
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(manifest: dict[str, Any], settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    settings.chroma_dir.mkdir(parents=True, exist_ok=True)
    path = settings.chroma_dir / "index_manifest.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _delete_doc_chunks(collection: Collection, doc_id: str) -> None:
    try:
        existing = collection.get(where={"doc_id": doc_id})
    except Exception:  # noqa: BLE001 - Chroma versions differ on empty where
        return
    ids = existing.get("ids") or []
    if ids:
        collection.delete(ids=ids)


def index_document(
    doc_dir: Path,
    *,
    collection: Collection,
    settings: Settings,
    manifest: dict[str, Any],
    force: bool = False,
) -> IndexDocResult:
    doc_id = doc_dir.name
    chunks_path = doc_dir / "chunks.json"
    if not chunks_path.is_file():
        # Thin shells / deferred twins: absence of chunks is the correct state
        # (e.g. icici-liquid-direct-growth). Drop any stale vectors for this doc.
        if doc_id in (manifest.get("documents") or {}):
            _delete_doc_chunks(collection, doc_id)
            del manifest["documents"][doc_id]
            return IndexDocResult(
                doc_id=doc_id,
                action="pruned",
                chunk_count=0,
                reason="no chunks.json (removed stale vectors)",
            )
        return IndexDocResult(doc_id=doc_id, action="skipped_missing", chunk_count=0, reason="no chunks.json")

    payload = json.loads(chunks_path.read_text(encoding="utf-8"))
    chunks = [item for item in (payload.get("chunks") or []) if str(item.get("text") or "").strip()]
    if not chunks:
        if doc_id in (manifest.get("documents") or {}):
            _delete_doc_chunks(collection, doc_id)
            del manifest["documents"][doc_id]
            return IndexDocResult(
                doc_id=doc_id,
                action="pruned",
                chunk_count=0,
                reason="empty chunks (removed stale vectors)",
            )
        return IndexDocResult(doc_id=doc_id, action="skipped_missing", chunk_count=0, reason="empty chunks")

    fingerprint = _chunks_fingerprint(chunks, settings.embedding_model)
    prior = (manifest.get("documents") or {}).get(doc_id) or {}
    if (
        not force
        and prior.get("fingerprint") == fingerprint
        and prior.get("embed_model") == settings.embedding_model
        and manifest.get("collection") == settings.chroma_collection
    ):
        return IndexDocResult(doc_id=doc_id, action="skipped_unchanged", chunk_count=len(chunks))

    texts = [str(item["text"]) for item in chunks]
    embeddings = embed_documents(texts, settings=settings)
    ids = [str(item["chunk_id"]) for item in chunks]
    metadatas = [_chunk_metadata(item) for item in chunks]

    _delete_doc_chunks(collection, doc_id)
    collection.upsert(ids=ids, documents=texts, embeddings=embeddings, metadatas=metadatas)

    manifest.setdefault("documents", {})[doc_id] = {
        "doc_id": doc_id,
        "chunk_count": len(chunks),
        "fingerprint": fingerprint,
        "embed_model": settings.embedding_model,
        "indexed_at": _utc_now_iso(),
        "source_urls": sorted(
            {
                str(item.get("source_url"))
                for item in chunks
                if item.get("source_url")
            }
        ),
        "amcs": sorted(
            {
                str(item.get("amc"))
                for item in chunks
                if item.get("amc")
            }
        ),
        "scheme_ids": sorted(
            {
                str(item.get("scheme_id") or "shared")
                for item in chunks
            }
        ),
    }
    return IndexDocResult(doc_id=doc_id, action="indexed", chunk_count=len(chunks))


def build_index(
    *,
    settings: Settings | None = None,
    doc_ids: set[str] | None = None,
    force: bool = False,
) -> list[IndexDocResult]:
    settings = settings or get_settings()
    raw_dir = raw_corpus_dir(settings)
    client = get_chroma_client(settings)
    collection = get_collection(client, settings)
    manifest = load_manifest(settings)

    # Fresh manifest when switching collection name (hdfc_facts → mf_facts)
    # or when the operator forces a full rebuild after Phase 2 re-chunk.
    prior_collection = manifest.get("collection")
    if prior_collection and prior_collection != settings.chroma_collection:
        print(
            f"Collection rename: {prior_collection} → {settings.chroma_collection}; "
            "rebuilding document entries.",
            file=sys.stderr,
        )
        manifest["documents"] = {}
        force = True

    manifest["embed_model"] = settings.embedding_model
    manifest["collection"] = settings.chroma_collection
    manifest["bge_large_out_of_scope"] = True
    manifest["updated_at"] = _utc_now_iso()
    manifest["notes"] = {
        "default_embed_model": "BAAI/bge-small-en-v1.5",
        "bge_large_out_of_scope": True,
        "filter_metadata": list(FILTER_METADATA_KEYS),
        "document_embed": "raw chunk text (no BGE query prefix)",
        "query_embed": "BGE query instruction prefix applied at retrieve time",
    }

    results: list[IndexDocResult] = []
    doc_dirs = sorted(path for path in raw_dir.iterdir() if path.is_dir())
    if doc_ids is not None:
        doc_dirs = [path for path in doc_dirs if path.name in doc_ids]

    seen_doc_ids: set[str] = set()
    for doc_dir in doc_dirs:
        seen_doc_ids.add(doc_dir.name)
        result = index_document(
            doc_dir,
            collection=collection,
            settings=settings,
            manifest=manifest,
            force=force,
        )
        results.append(result)
        if result.action == "indexed":
            print(f"OK  indexed {result.doc_id}  chunks={result.chunk_count}")
        elif result.action == "skipped_unchanged":
            print(f"SKIP unchanged {result.doc_id}  chunks={result.chunk_count}")
        elif result.action == "pruned":
            print(f"PRUNE {result.doc_id}  {result.reason}", file=sys.stderr)
        else:
            print(f"SKIP {result.doc_id}  {result.reason}", file=sys.stderr)

    # Drop manifest entries for docs no longer under corpus/raw (full scan only).
    if doc_ids is None:
        stale = [doc_id for doc_id in list(manifest.get("documents") or {}) if doc_id not in seen_doc_ids]
        for doc_id in stale:
            _delete_doc_chunks(collection, doc_id)
            del manifest["documents"][doc_id]
            results.append(
                IndexDocResult(
                    doc_id=doc_id,
                    action="pruned",
                    chunk_count=0,
                    reason="doc dir removed",
                )
            )
            print(f"PRUNE {doc_id}  doc dir removed", file=sys.stderr)

    total_chunks = sum(
        int((manifest.get("documents") or {}).get(doc_id, {}).get("chunk_count") or 0)
        for doc_id in (manifest.get("documents") or {})
    )
    manifest["total_documents"] = len(manifest.get("documents") or {})
    manifest["total_chunks"] = total_chunks

    manifest_path = save_manifest(manifest, settings)
    indexed = sum(1 for item in results if item.action == "indexed")
    unchanged = sum(1 for item in results if item.action == "skipped_unchanged")
    pruned = sum(1 for item in results if item.action == "pruned")
    print(
        f"Index complete: {indexed} indexed, {unchanged} unchanged, {pruned} pruned. "
        f"Collection={settings.chroma_collection} vectors≈{total_chunks} "
        f"model={settings.embedding_model} "
        f"manifest={manifest_path.relative_to(PROJECT_ROOT)}"
    )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Embed chunks into Chroma mf_facts")
    parser.add_argument("--doc-id", action="append", dest="doc_ids")
    parser.add_argument("--force", action="store_true", help="Re-embed even if fingerprint matches")
    args = parser.parse_args(argv)
    doc_ids = set(args.doc_ids) if args.doc_ids else None
    results = build_index(doc_ids=doc_ids, force=args.force)
    ok = any(item.action in {"indexed", "skipped_unchanged"} and item.chunk_count for item in results)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
