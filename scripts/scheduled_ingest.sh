#!/usr/bin/env bash
# Daily offline ingest used by GitHub Actions (and runnable locally on Linux/macOS).
# Pipeline: fetch → parse → chunk → index
# Embedding verification is a separate CI step so a needle drift still keeps the index artifact.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python}"
if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PYTHON="$ROOT/.venv/bin/python"
elif [[ -x "$ROOT/.venv/Scripts/python.exe" ]]; then
  PYTHON="$ROOT/.venv/Scripts/python.exe"
fi

export PYTHONPATH="${ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

FORCE_INDEX="${FORCE_INDEX:-0}"
SKIP_FETCH="${SKIP_FETCH:-0}"

echo "== scheduled ingest: $(date -u +%Y-%m-%dT%H:%M:%SZ) =="
echo "Python: $($PYTHON --version 2>&1)"
echo "ROOT=$ROOT FORCE_INDEX=$FORCE_INDEX SKIP_FETCH=$SKIP_FETCH"

INGEST_ARGS=(all)
if [[ "$SKIP_FETCH" == "1" || "$SKIP_FETCH" == "true" ]]; then
  INGEST_ARGS+=(--skip-fetch)
fi
if [[ "$FORCE_INDEX" == "1" || "$FORCE_INDEX" == "true" ]]; then
  INGEST_ARGS+=(--force-index)
fi

echo "== app.ingest ${INGEST_ARGS[*]} =="
$PYTHON -m app.ingest "${INGEST_ARGS[@]}"

echo "Scheduled ingest finished OK."
