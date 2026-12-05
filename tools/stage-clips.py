#!/usr/bin/env python3
"""Copy clips listed in clips.json into _site/clips, or print their paths."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path


def listed() -> list[str]:
    data = json.loads(Path("clips.json").read_text()) if Path("clips.json").exists() else {}
    out: list[str] = []
    for item in data.get("clips") or []:
        src = item if isinstance(item, str) else (item or {}).get("src") or ""
        if src.startswith("clips/") and Path(src).is_file():
            out.append(src)
    return out


def main() -> int:
    if sys.argv[1:] == ["--paths"]:
        print("\n".join(listed()))
        return 0
    Path("_site/clips").mkdir(parents=True, exist_ok=True)
    copied = []
    for src in listed():
        shutil.copy2(src, Path("_site") / src)
        copied.append(src)
    print("staged clips:", ", ".join(copied) or "(none)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
