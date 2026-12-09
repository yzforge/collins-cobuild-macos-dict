"""Extract optional Front/Back Matter entry XML from an existing Apple .dictionary."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Optional


def extract_front_matter_from_bundle(
    dict_bundle: Path,
    *,
    entry_id: str = "front_back_matter",
) -> Optional[str]:
    """Scan a compiled Apple `.dictionary` `Body.data` and return the matching `<d:entry>`."""
    candidates = [
        dict_bundle / "Contents" / "Resources" / "Body.data",
        dict_bundle / "Contents" / "Body.data",
        dict_bundle,  # allow passing Body.data directly
    ]
    body_path = next((p for p in candidates if p.is_file()), None)
    if body_path is None:
        raise FileNotFoundError(f"Could not find Body.data inside {dict_bundle}")

    data = body_path.read_bytes()
    needle = f'id="{entry_id}"'
    pos = 0x60
    while pos + 8 < len(data):
        bufsize = struct.unpack("<I", data[pos : pos + 4])[0]
        if bufsize == 0 or pos + 4 + bufsize > len(data):
            break
        chunk = data[pos + 4 : pos + 4 + bufsize]
        pos += 4 + bufsize
        try:
            decomp = zlib.decompress(chunk[8:])
        except zlib.error:
            try:
                decomp = zlib.decompress(chunk[4:])
            except zlib.error:
                continue
        q = 0
        while q + 4 <= len(decomp):
            elen = struct.unpack("<I", decomp[q : q + 4])[0]
            q += 4
            xml = decomp[q : q + elen].decode("utf-8", errors="replace")
            q += elen
            if needle in xml:
                return xml
    return None
