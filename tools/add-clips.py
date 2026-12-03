#!/usr/bin/env python3
"""Add NightOut clips quickly from a local inbox folder.

Download new videos from the private Google Drive folder
  NightOut clips
  https://drive.google.com/drive/folders/1NH81RqHc32RzRosfSRG5YIrnvhrfm56p
into a local folder, then run:

  python3 tools/add-clips.py /path/to/inbox

Optional:
  --site DIR   Site root (default: the nightout-site directory that contains tools/)
  --keep N     How many clips to keep (default: 4)
  --seconds N  Max length in seconds (default: 15)

What it does:
  - Picks the newest video files in the inbox (mp4, mov, m4v, webm, mkv, avi, 3gp)
  - Auto-detects vertical vs horizontal (including phone rotation tags)
  - Center-crops to 16:9, scales to 960x540, H.264, no audio, faststart
  - Trims each clip to at most 15 seconds
  - Writes clips/tonight-1.mp4 as the newest, shifts older clips down, keeps 4
  - Updates clips.json so the page picks them up without editing HTML

clips.json may list a clip as a path string, or as an object:
  { "src": "clips/tonight-2.mp4", "sponsored": true, "venue": "Venue name", "sponsorId": "venue-id" }
Sponsored clips stay unlocked on the page and show a "Sponsored · venue" tag.
This script keeps those flags when a clip is shifted down the row. To mark a
clip as sponsored, edit clips.json after running this (or add the fields
before you run it). Featured tonight cards live in sponsors.json, not here.

It prints the files that changed so they can be pushed with the GitHub
connector. It does not push, and it does not touch events.json, sponsors.json,
or raw-clip*. Inbox files are left in place (Drive is the upload inbox).
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".3gp", ".m4v"}
FF_VF = "scale=960:540:force_original_aspect_ratio=increase:flags=lanczos,crop=960:540,format=yuv420p"


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, **kw)


def ffprobe(path: Path) -> dict:
    raw = run(
        [
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_streams", "-show_format", str(path),
        ],
        capture_output=True, text=True,
    ).stdout
    return json.loads(raw)


def display_size(info: dict) -> tuple[int, int, str]:
    streams = [s for s in info.get("streams") or [] if s.get("codec_type") == "video"]
    if not streams:
        die(f"no video stream in {path_name(info)}")
    s = streams[0]
    w, h = int(s["width"]), int(s["height"])
    rot = 0
    tags = s.get("tags") or {}
    if tags.get("rotate"):
        try:
            rot = int(float(tags["rotate"]))
        except ValueError:
            rot = 0
    for side in s.get("side_data_list") or []:
        if "rotation" in side:
            try:
                rot = int(float(side["rotation"]))
            except ValueError:
                pass
    if abs(rot) % 180 == 90:
        w, h = h, w
    kind = "vertical" if h > w else "horizontal"
    return w, h, kind


def path_name(info: dict) -> str:
    return (info.get("format") or {}).get("filename", "input")


def duration(info: dict) -> float:
    fmt = info.get("format") or {}
    try:
        return float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0


def encode(src: Path, dest: Path, max_seconds: float) -> dict:
    info = ffprobe(src)
    w, h, kind = display_size(info)
    dur = duration(info)
    trim = min(dur, max_seconds) if dur else max_seconds
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-t", f"{trim:.3f}",
        "-an", "-vf", FF_VF,
        "-c:v", "libx264", "-preset", "slow", "-crf", "23",
        "-movflags", "+faststart",
        str(dest),
    ]
    run(cmd)
    out = ffprobe(dest)
    ow, oh, _ = display_size(out)
    od = duration(out)
    audio = [s for s in out.get("streams") or [] if s.get("codec_type") == "audio"]
    if (ow, oh) != (960, 540):
        die(f"encode produced {ow}x{oh}, expected 960x540")
    if audio:
        die(f"encode still has audio: {dest}")
    return {
        "src": src,
        "dest": dest,
        "kind": kind,
        "src_size": f"{w}x{h}",
        "duration": od,
        "bytes": dest.stat().st_size,
    }


def list_inbox(inbox: Path) -> list[Path]:
    files = [
        p for p in inbox.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXT and not p.name.startswith(".")
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def clip_src(item) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return str(item.get("src") or item.get("clip") or "")
    return ""


def clip_meta(item) -> dict:
    if not isinstance(item, dict):
        return {}
    return {k: v for k, v in item.items() if k not in ("src", "clip") and v not in (None, "")}


def load_playlist(site: Path) -> list[tuple[Path, dict]]:
    clips_dir = site / "clips"
    manifest = site / "clips.json"
    items: list[tuple[Path, dict]] = []
    seen: set[Path] = set()
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text())
            for item in data.get("clips") or []:
                rel = clip_src(item)
                if rel.startswith("./"):
                    rel = rel[2:]
                if not rel:
                    continue
                path = site / rel
                if path.exists() and path not in seen:
                    seen.add(path)
                    items.append((path, clip_meta(item)))
        except json.JSONDecodeError:
            pass
    if not items and clips_dir.exists():
        items = [(path, {}) for path in sorted(clips_dir.glob("tonight-*.mp4"))]
    return items


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inbox", type=Path, help="Local folder of videos downloaded from the NightOut clips Drive folder")
    ap.add_argument("--site", type=Path, default=root, help="Site root that contains clips/ and clips.json")
    ap.add_argument("--keep", type=int, default=4, help="How many clips to keep (default 4)")
    ap.add_argument("--seconds", type=float, default=15, help="Max clip length in seconds (default 15)")
    args = ap.parse_args()

    inbox = args.inbox.expanduser().resolve()
    site = args.site.expanduser().resolve()
    if not inbox.is_dir():
        die(f"inbox folder not found: {inbox}")
    if args.keep < 1:
        die("--keep must be at least 1")

    incoming = list_inbox(inbox)
    if not incoming:
        die(f"no video files in {inbox}")

    incoming = incoming[: args.keep]
    clips_dir = site / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    print(f"inbox: {inbox}")
    print(f"site:  {site}")
    print(f"new videos ({len(incoming)}), newest first:")
    for p in incoming:
        print(f"  {p.name}")

    staged_new: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="nightout-encode-") as td:
        tmp = Path(td)
        for i, src in enumerate(incoming, 1):
            dest = tmp / f"new-{i:02d}.mp4"
            print(f"encoding {src.name} …")
            meta = encode(src, dest, args.seconds)
            print(
                f"  {meta['kind']} {meta['src_size']} → 960x540, "
                f"{meta['duration']:.2f}s, {meta['bytes']} bytes"
            )
            staged_new.append(meta)

        existing = load_playlist(site)
        # If an existing file is also being replaced as a new encode, keep the new one only.
        incoming_names = {p.name for p in incoming}
        existing = [(path, meta) for path, meta in existing if path.name not in incoming_names]

        # Build final source list: newest encodes first, then previous playlist, cap at keep.
        # Copy everything into a stage folder, then swap into tonight-N.mp4.
        # Each entry is (src_path, note, extra clips.json fields to preserve).
        final_sources: list[tuple[Path, str, dict]] = []
        for meta in staged_new:
            final_sources.append((meta["dest"], f"new from {meta['src'].name} ({meta['kind']} {meta['src_size']})", {}))
        for old, extra in existing:
            rel = old.relative_to(site) if site in old.parents else old
            final_sources.append((old, f"shifted from {rel}", extra))
        final_sources = final_sources[: args.keep]

        stage = tmp / "out"
        stage.mkdir()
        written: list[Path] = []
        notes: list[str] = []
        preserved: list[dict] = []
        for i, (src, note, extra) in enumerate(final_sources, 1):
            dest = stage / f"tonight-{i}.mp4"
            shutil.copy2(src, dest)
            written.append(dest)
            notes.append(f"clips/tonight-{i}.mp4  ({note})")
            preserved.append(extra)

        # Replace live tonight-*.mp4 with the staged set.
        for old in clips_dir.glob("tonight-*.mp4"):
            old.unlink()
        for dest in written:
            shutil.copy2(dest, clips_dir / dest.name)

    playlist = []
    for i, extra in enumerate(preserved, 1):
        src = f"clips/tonight-{i}.mp4"
        if extra:
            entry = {"src": src}
            entry.update(extra)
            playlist.append(entry)
        else:
            playlist.append(src)
    manifest = site / "clips.json"
    manifest.write_text(json.dumps({"clips": playlist}, indent=2) + "\n")

    print()
    print("FILES CHANGED (push these with the GitHub connector; do not push inbox or raw-clip*):")
    for line in notes:
        print(f"  {line}")
    print("  clips.json")
    print()
    print("Page reads clips.json, so index.html does not need an edit for a new clip.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
