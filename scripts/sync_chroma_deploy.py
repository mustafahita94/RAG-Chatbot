"""Copy a verified local Chroma index into deploy/chroma for Render image bake.

Usage (after eval is green):
  python scripts/sync_chroma_deploy.py

Render Free has no persistent disk — the Docker image COPYs deploy/chroma.
Keep data/chroma gitignored for local work; commit deploy/chroma after syncing.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE = PROJECT_ROOT / "data" / "chroma"
DEST = PROJECT_ROOT / "deploy" / "chroma"
REQUIRED = ("chroma.sqlite3", "index_manifest.json")


def main() -> int:
    if not SOURCE.is_dir():
        print(f"error: missing source index at {SOURCE}", file=sys.stderr)
        return 1

    for name in REQUIRED:
        if not (SOURCE / name).is_file():
            print(f"error: missing {SOURCE / name} — run ingest/index first", file=sys.stderr)
            return 1

    if DEST.exists():
        shutil.rmtree(DEST)
    shutil.copytree(
        SOURCE,
        DEST,
        ignore=shutil.ignore_patterns(".gitkeep"),
    )

    files = sorted(p.relative_to(DEST).as_posix() for p in DEST.rglob("*") if p.is_file())
    total = sum((DEST / rel).stat().st_size for rel in files)
    print(f"Synced {SOURCE} → {DEST}")
    print(f"Files: {len(files)} ({total} bytes)")
    for rel in files:
        print(f"  {rel}")
    print("Commit deploy/chroma/ before pushing for a Render rebuild.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
