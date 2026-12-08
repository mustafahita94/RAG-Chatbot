"""Build static UI for Vercel: copy index.html and inject API_BASE_URL."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE = PROJECT_ROOT / "app" / "ui" / "index.html"
OUT_DIR = PROJECT_ROOT / "frontend" / "dist"
OUT_FILE = OUT_DIR / "index.html"
PLACEHOLDER = "__API_BASE_URL__"


def main() -> int:
    if not SOURCE.is_file():
        print(f"error: missing UI source at {SOURCE}", file=sys.stderr)
        return 1

    api_base = (os.environ.get("API_BASE_URL") or "").strip().rstrip("/")
    html = SOURCE.read_text(encoding="utf-8")
    if PLACEHOLDER not in html:
        print(f"error: placeholder {PLACEHOLDER!r} not found in {SOURCE}", file=sys.stderr)
        return 1

    assignment = f'var API_BASE_URL = "{PLACEHOLDER}";'
    if assignment not in html:
        print(f"error: expected assignment {assignment!r} not found", file=sys.stderr)
        return 1
    html = html.replace(assignment, f'var API_BASE_URL = "{api_base}";', 1)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(html, encoding="utf-8")

    target = api_base + "/api/ask" if api_base else "/api/ask (same-origin)"
    print(f"Wrote {OUT_FILE}")
    print(f"API ask endpoint: {target}")
    if not api_base:
        print(
            "warning: API_BASE_URL is empty — Vercel UI will call relative /api/ask "
            "(set API_BASE_URL to the Railway URL for split deploy).",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
