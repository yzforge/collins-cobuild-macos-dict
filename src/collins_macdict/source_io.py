"""Standard unencrypted source readers (JSONL & MDict plain-text `</>` format) and local media sync.

This module intentionally contains NO decryption or DRM-circumvention logic.
Users supply authorized, unencrypted plain-text exports (`.jsonl` or `.txt`) and
an optional directory of local media assets (`mp3/` / `img/`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple


def read_entries(path: Path) -> List[Tuple[str, str]]:
    """Read `(key, html_or_link)` pairs from an unencrypted `.jsonl` or `.txt` export.

    Supported formats:
    1. `.jsonl`: each line is a JSON object with `{"key": "...", "html": "..."}`
       (also accepts `{"word": ..., "defi": ...}` or `{"words": [...], "defi": ...}`).
    2. `.txt` (standard plain-text dictionary export):
       ```
       headword
       <html body...>
       </>
       ```
    """
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        return _read_jsonl(path)
    if suffix == ".txt":
        return _read_plaintext(path)
    raise ValueError(
        f"Unsupported input format '{path.suffix}'. "
        "Provide an unencrypted '.jsonl' or '.txt' (</> delimited) source file."
    )


def _read_jsonl(path: Path) -> List[Tuple[str, str]]:
    records: List[Tuple[str, str]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, 1):
            line = raw.strip()
            if not line:
                continue
            obj = json.loads(line)
            body = obj.get("html") if "html" in obj else obj.get("defi", "")
            if "key" in obj:
                records.append((str(obj["key"]), str(body)))
            elif "word" in obj:
                records.append((str(obj["word"]), str(body)))
            elif "words" in obj and obj["words"]:
                for w in obj["words"]:
                    records.append((str(w), str(body)))
            else:
                raise ValueError(f"{path}:{line_no}: missing 'key'/'word'/'words' field")
    return records


def _read_plaintext(path: Path) -> List[Tuple[str, str]]:
    records: List[Tuple[str, str]] = []
    headword: Optional[str] = None
    body_lines: List[str] = []

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            if line == "</>":
                if headword is not None:
                    records.append((headword, "\n".join(body_lines)))
                headword = None
                body_lines = []
                continue
            if headword is None:
                if line.strip():
                    headword = line.strip()
            else:
                body_lines.append(line)

    if headword is not None and body_lines:
        records.append((headword, "\n".join(body_lines)))
    return records


def _resolve_media_subdirs(media_dir: Path) -> Dict[str, Optional[Path]]:
    """Locate `mp3` (or `COLmp3`) and `img` (or `COLImg`) under `media_dir`."""
    found: Dict[str, Optional[Path]] = {"mp3": None, "img": None}
    if not media_dir.is_dir():
        return found
    for child in media_dir.iterdir():
        if not child.is_dir():
            continue
        low = child.name.lower()
        if low in ("mp3", "colmp3"):
            found["mp3"] = child
        elif low in ("img", "colimg"):
            found["img"] = child
    return found


def list_local_media(media_dir: Path) -> Set[str]:
    """Return normalized relative paths (`mp3/<name>`, `img/<name>`) present in `media_dir`."""
    subdirs = _resolve_media_subdirs(media_dir)
    available: Set[str] = set()
    for kind in ("mp3", "img"):
        sub = subdirs[kind]
        if sub is None:
            continue
        for item in sub.iterdir():
            if item.is_file():
                available.add(f"{kind}/{item.name}")
    return available


def copy_selected_media(
    media_dir: Path,
    dest_root: Path,
    relpaths: Iterable[str],
) -> Dict[str, int]:
    """Copy only the referenced media files (used for fast `--sample` smoke builds)."""
    subdirs = _resolve_media_subdirs(media_dir)
    copied = 0
    missing = 0
    for rel in relpaths:
        parts = rel.split("/", 1)
        if len(parts) != 2 or parts[0] not in ("mp3", "img"):
            continue
        kind, fname = parts
        src_dir = subdirs[kind]
        if src_dir is None:
            missing += 1
            continue
        src = src_dir / fname
        if not src.is_file():
            missing += 1
            continue
        dst = dest_root / kind / fname
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        copied += 1
    return {"copied": copied, "missing": missing}


def copy_all_media_fast(media_dir: Path, dest_resources: Path) -> Dict[str, int]:
    """Copy full `mp3/` and `img/` directories into bundle `Contents/Resources/` via APFS clonefile."""
    subdirs = _resolve_media_subdirs(media_dir)
    counts: Dict[str, int] = {}
    for kind in ("mp3", "img"):
        src = subdirs[kind]
        if src is None:
            counts[kind] = 0
            continue
        dst = dest_resources / kind
        if dst.exists():
            shutil.rmtree(dst)
        res = subprocess.run(["cp", "-cR", str(src), str(dst)], capture_output=True)
        if res.returncode != 0:
            shutil.copytree(src, dst)
        counts[kind] = sum(1 for p in dst.iterdir() if p.is_file())
    return counts
