"""Local embedding helpers (BGE-small default; MiniLM optional fallback)."""

from __future__ import annotations

from functools import lru_cache

from sentence_transformers import SentenceTransformer

from app.config import Settings, get_settings

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache
def get_embedder(model_id: str | None = None) -> SentenceTransformer:
    settings = get_settings()
    model_name = model_id or settings.embedding_model
    return SentenceTransformer(model_name)


def uses_bge_query_prefix(model_id: str | None = None) -> bool:
    settings = get_settings()
    name = (model_id or settings.embedding_model).lower()
    return "bge" in name and settings.bge_query_prefix


def embed_documents(texts: list[str], *, settings: Settings | None = None) -> list[list[float]]:
    settings = settings or get_settings()
    model = get_embedder(settings.embedding_model)
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [vector.tolist() for vector in vectors]


def embed_query(text: str, *, settings: Settings | None = None) -> list[float]:
    settings = settings or get_settings()
    model = get_embedder(settings.embedding_model)
    payload = text
    if uses_bge_query_prefix(settings.embedding_model):
        payload = f"{BGE_QUERY_PREFIX}{text}"
    vector = model.encode(payload, normalize_embeddings=True, show_progress_bar=False)
    return vector.tolist()
