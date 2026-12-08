# Render API — FastAPI + Chroma + local bge-small embeddings
# Free tier: bake deploy/chroma into the image (no persistent disk on Free).
FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CHROMA_PATH=/app/data/chroma \
    HF_HOME=/app/.cache/huggingface \
    SERVE_UI=false \
    CORS_ORIGIN_REGEX=https://.*\.vercel\.app

# System deps sometimes needed by chromadb / tokenizers
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# CPU torch first so sentence-transformers does not pull a CUDA wheel
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY corpus/scheme_catalog.yaml corpus/source_allowlist.yaml ./corpus/
# Committed deploy snapshot (sync from local data/chroma after eval)
COPY deploy/chroma ./data/chroma

# Fail the image build early if the baked index is missing/incomplete
RUN test -f /app/data/chroma/chroma.sqlite3 \
    && test -f /app/data/chroma/index_manifest.json \
    || (echo "error: deploy/chroma is incomplete — run: python scripts/sync_chroma_deploy.py" && exit 1)

# Warm the embedder into the image so first ask after spin-up skips HF download
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-en-v1.5')"

EXPOSE 8000

# Render injects PORT; shell form required for expansion
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
