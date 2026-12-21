"""Application settings loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime configuration for the FAQ assistant."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Groq OpenAI-compatible chat writes every factual answer; embeddings stay local.
    # Model: openai/gpt-oss-120b
    # Limits: 30 RPM / 1K RPD / 8K TPM / 200K TPD — keep prompts small.
    chat_model: str = "openai/gpt-oss-120b"
    openai_base_url: str = "https://api.groq.com/openai/v1"
    openai_api_key: str = ""
    chat_temperature: float = 0.0
    # gpt-oss is a reasoning model: reasoning tokens count toward max_tokens, so 80 returns
    # an empty answer. "low" effort + ~160 cap keeps answers short and under 8K TPM.
    chat_max_tokens: int = 160
    chat_reasoning_effort: str = "low"
    # Cap retrieved context sent to the model (primary passage first; key_facts are short).
    generation_max_passages: int = 4
    generation_max_passage_chars: int = 400

    chroma_path: str = "data/chroma"
    # Coarse cosine floor only. Correctness depends on scheme filter + attribute match.
    min_retrieval_score: float = 0.35
    # Practical floor for known-attribute FAQ key_facts inside a scheme (~0.70 from embedding research).
    attribute_min_similarity: float = 0.70

    # bge-large is out of scope for v1; MiniLM is an optional fallback only.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    bge_query_prefix: bool = True
    retrieval_candidate_k: int = 8
    retrieval_top_k: int = 4

    chroma_collection: str = "mf_facts"
    corpus_dir: Path = PROJECT_ROOT / "corpus"
    scheme_catalog_path: Path = PROJECT_ROOT / "corpus" / "scheme_catalog.yaml"
    source_allowlist_path: Path = PROJECT_ROOT / "corpus" / "source_allowlist.yaml"

    # Deployment (Vercel frontend + Render API)
    # Comma-separated exact origins, e.g. https://my-app.vercel.app
    cors_origins: str = ""
    # Regex for preview / wildcard hosts (default: any *.vercel.app)
    cors_origin_regex: str = r"https://.*\.vercel\.app"
    # When false, GET / returns a short API-only message (production on Render)
    serve_ui: bool = True

    @property
    def chroma_dir(self) -> Path:
        path = Path(self.chroma_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path

    @property
    def has_chat_credentials(self) -> bool:
        return bool((self.openai_api_key or "").strip())

    @property
    def cors_origin_list(self) -> list[str]:
        return [part.strip() for part in self.cors_origins.split(",") if part.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
