"""FastAPI entrypoint — Phase 6 ask API + Stitch-based single-page UI."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.ask import ask
from app.config import get_settings

UI_DIR = Path(__file__).resolve().parent / "ui"
INDEX_HTML = UI_DIR / "index.html"

app = FastAPI(
    title="Facts-Only Mutual Fund FAQ Assistant",
    description=(
        "Facts-only FAQ for 14 Direct Growth schemes across HDFC, "
        "ICICI Prudential, and Kotak — official sources only. No investment advice."
    ),
    version="0.6.0",
)


def _configure_cors() -> None:
    settings = get_settings()
    origins = settings.cors_origin_list
    origin_regex = (settings.cors_origin_regex or "").strip() or None
    if not origins and not origin_regex:
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or [],
        allow_origin_regex=origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )


_configure_cors()


class AskRequest(BaseModel):
    """Public ask body — question only (architecture §10)."""

    question: str = Field(..., min_length=1)


class AskResponse(BaseModel):
    """Public ask response (architecture §8)."""

    kind: str
    sentences: list[str]
    citation: str
    last_updated: str
    disclaimer: str
    # Groq token usage for this ask; null when the model was not called.
    usage: dict[str, int | str] | None = None


@app.on_event("startup")
def _configure_logging() -> None:
    # Ask path already logs kind/latency/scheme_id — never the raw question.
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(levelname)s %(name)s: %(message)s",
        )


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check used by the Phase 0 exit gate / Render health check."""
    settings = get_settings()
    return {
        "status": "ok",
        "chroma_path": str(settings.chroma_dir),
        "chat_model": settings.chat_model,
        "serve_ui": str(settings.serve_ui).lower(),
    }


@app.get("/", response_model=None)
def home() -> FileResponse | JSONResponse:
    """Serve the single-page UI, or an API-only stub when SERVE_UI=false."""
    settings = get_settings()
    if not settings.serve_ui:
        return JSONResponse(
            {
                "service": "facts-only-mf-faq",
                "message": "API only. Use POST /api/ask. UI is hosted separately.",
                "health": "/health",
            }
        )
    if not INDEX_HTML.is_file():
        raise HTTPException(status_code=500, detail="UI not found")
    return FileResponse(INDEX_HTML, media_type="text/html; charset=utf-8")


@app.post("/api/ask", response_model=AskResponse)
def api_ask(body: AskRequest) -> AskResponse:
    """Full ask pipeline — same function Phase 7 eval will call."""
    result = ask(body.question)
    return AskResponse(**result.to_api_dict())
