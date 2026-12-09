"""Deterministic entry ID assignment, redirect graph, and index resolution.

Key invariants that eliminate Placeless V2.00's `a bed of roses -> rise` bug:
1. Content entries and `@@@LINK=` redirects are stored separately.
   Cross-references (`entry://rose#rose_6`) ALWAYS resolve against content
   entries first; a `@@@LINK=` record on a dual key (e.g. `rose` -> `rise`)
   NEVER overwrites `rose`'s canonical entry_id.
2. Redirect chain resolution stops immediately upon reaching ANY content entry
   (so `slower -> slow` stops at `slow` instead of overshooting to `slow-`, and
   `roses -> rose` stops at `rose` instead of overshooting to `rise`).
3. Dual keys (e.g. `rose` = flower + `@@@LINK=rise`) keep their primary index
   on their own content entry (higher priority) and add a secondary index on
   the redirect target (`rise`) so searching `rose` surfaces both cleanly.
4. Inflected forms from `.form_inflected .orth` (e.g. `goes`, `going`, `went`,
   `gone`) are added as explicit `<d:index>` keys on the parent entry.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple


# Explicit patches for known V2.30 broken @@@LINK= typos.
# `kiss-and-tell -> kiss and tell` is missing in MDX; if `kiss-and-tell` has no
# target we skip cleanly. `vax -> value added tax` is a typo for `VAT` (skip).
SKIP_BROKEN_REDIRECTS: Set[Tuple[str, str]] = {
    ("vax", "value added tax"),
    ("kiss-and-tell", "kiss and tell"),
}

_ANCHOR_RE = re.compile(r'(?:name|id)="([^"]+)"')
_WORD_KEY_RE = re.compile(r'<span class="word_key">(.*?)</span>', re.S)
_FORM_INFLECTED_RE = re.compile(
    r'<div class="form_inflected">(.*?)</div>', re.S
)
_ORTH_LINK_RE = re.compile(
    r'class="orth"[^>]*>(.*?)</(?:a|span)>', re.S
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


@dataclass
class ContentEntry:
    entry_id: str
    title: str
    raw_html: str
    anchors: Set[str] = field(default_factory=set)
    # Ordered list of (d:value, d:title, d:priority) tuples
    indexes: List[Tuple[str, str, int]] = field(default_factory=list)
    _seen_idx: Set[str] = field(default_factory=set, repr=False)

    def add_index(self, value: str, title: Optional[str] = None, priority: int = 1) -> None:
        v = value.strip()
        if not v:
            return
        t = (title or self.title).strip()
        key = v.lower()
        if key in self._seen_idx:
            return
        self._seen_idx.add(key)
        self.indexes.append((v, t, priority))


@dataclass
class LinkGraph:
    entries: List[ContentEntry]
    # Exact key -> ContentEntry (first content entry for that key)
    by_exact: Dict[str, ContentEntry]
    # Lowercased key -> ContentEntry (prefers exact lowercase key if present)
    by_lower: Dict[str, ContentEntry]
    # Pure redirect key (lowercased) -> resolved target ContentEntry
    pure_redirect_target: Dict[str, ContentEntry]
    # Stats for automated audit
    stats: Dict[str, int]


def _extract_orths(raw_html: str) -> List[str]:
    orths: List[str] = []
    for block in _FORM_INFLECTED_RE.findall(raw_html):
        for inner in _ORTH_LINK_RE.findall(block):
            # Strip nested tags (e.g. <span class="icon-speak-form"></span>)
            clean = _TAG_STRIP_RE.sub("", inner)
            clean = clean.replace("\uea27", "")
            clean = html.unescape(clean).strip(" ,;")
            if clean:
                orths.append(clean)
    return orths


def _extract_word_keys(raw_html: str) -> List[str]:
    keys: List[str] = []
    for inner in _WORD_KEY_RE.findall(raw_html):
        clean = html.unescape(_TAG_STRIP_RE.sub("", inner)).strip()
        if clean:
            keys.append(clean)
    return keys


def build_link_graph(
    records: List[Tuple[str, str]],
) -> LinkGraph:
    """Build deterministic entry registry, redirect targets, and `<d:index>` map."""
    entries: List[ContentEntry] = []
    by_exact: Dict[str, ContentEntry] = {}
    by_lower: Dict[str, ContentEntry] = {}
    # raw redirects: source_key -> list of target_keys
    redirects: Dict[str, List[str]] = {}
    redirects_lower: Dict[str, List[str]] = {}

    skipped_broken_redirects = 0
    duplicate_content_merged = 0

    for key, val in records:
        stripped = val.strip()
        if stripped.startswith("@@@LINK="):
            tgt = stripped[len("@@@LINK=") :].strip()
            if (key.lower(), tgt.lower()) in SKIP_BROKEN_REDIRECTS:
                skipped_broken_redirects += 1
                continue
            redirects.setdefault(key, []).append(tgt)
            redirects_lower.setdefault(key.lower(), []).append(tgt)
            continue

        # Content entry
        if key in by_exact:
            # Rare duplicate content for exact same key: merge HTML cleanly
            existing = by_exact[key]
            existing.raw_html += "\n" + val
            existing.anchors.update(_ANCHOR_RE.findall(val))
            duplicate_content_merged += 1
            continue

        eid = f"e_{len(entries) + 1:05d}"
        anchors = set(_ANCHOR_RE.findall(val))
        entry = ContentEntry(entry_id=eid, title=key, raw_html=val, anchors=anchors)
        # Primary headword index (priority=2)
        entry.add_index(key, key, priority=2)
        # Multi-headword keys on the same page (e.g. rosé on rose page)
        for wk in _extract_word_keys(val):
            if wk.lower() != key.lower():
                entry.add_index(wk, wk, priority=2)
        # Inflected word forms (priority=1)
        for orth in _extract_orths(val):
            if orth.lower() != key.lower():
                entry.add_index(orth, key, priority=1)

        entries.append(entry)
        by_exact[key] = entry
        klow = key.lower()
        # Prefer an exact lowercase headword if both "Rose" and "rose" exist
        if klow not in by_lower or key == klow:
            by_lower[klow] = entry

    def _lookup_content(term: str) -> Optional[ContentEntry]:
        if term in by_exact:
            return by_exact[term]
        return by_lower.get(term.lower())

    def _resolve_target(start_target: str) -> Optional[ContentEntry]:
        """Follow @@@LINK= chain starting from `start_target`, stopping at FIRST content entry."""
        cur = start_target
        visited: Set[str] = set()
        while True:
            hit = _lookup_content(cur)
            if hit is not None:
                return hit
            clow = cur.lower()
            if clow in visited:
                return None
            visited.add(clow)
            next_targets = redirects.get(cur) or redirects_lower.get(clow)
            if not next_targets:
                return None
            cur = next_targets[0]

    pure_redirect_target: Dict[str, ContentEntry] = {}
    pure_redirect_resolved = 0
    pure_redirect_unresolved = 0
    dual_redirects_indexed = 0

    for src_key, tgts in redirects.items():
        is_dual = _lookup_content(src_key) is not None
        for tgt in tgts:
            target_entry = _resolve_target(tgt)
            if target_entry is None:
                if not is_dual:
                    pure_redirect_unresolved += 1
                continue
            if is_dual:
                # Dual key (e.g. `rose` -> `rise`): DO NOT overwrite `rose`'s own entry.
                # Only add secondary lookup index on `rise` if target differs.
                own = _lookup_content(src_key)
                if own is not None and target_entry.entry_id != own.entry_id:
                    target_entry.add_index(
                        src_key, f"{target_entry.title} ({src_key})", priority=1
                    )
                    dual_redirects_indexed += 1
            else:
                # Pure redirect (e.g. `slower` -> `slow`, `warm-up` -> `warm up`)
                target_entry.add_index(src_key, target_entry.title, priority=1)
                pure_redirect_target.setdefault(src_key.lower(), target_entry)
                pure_redirect_resolved += 1

    total_indexes = sum(len(e.indexes) for e in entries)
    stats = {
        "content_entries": len(entries),
        "duplicate_content_merged": duplicate_content_merged,
        "pure_redirects_resolved": pure_redirect_resolved,
        "pure_redirects_unresolved": pure_redirect_unresolved,
        "dual_redirects_indexed": dual_redirects_indexed,
        "skipped_broken_redirects": skipped_broken_redirects,
        "total_indexes": total_indexes,
    }
    return LinkGraph(
        entries=entries,
        by_exact=by_exact,
        by_lower=by_lower,
        pure_redirect_target=pure_redirect_target,
        stats=stats,
    )


def resolve_cross_link(
    graph: LinkGraph,
    term: str,
    anchor: Optional[str],
    bundle_id: str,
) -> Tuple[str, str]:
    """Resolve an `entry://term[#anchor]` link into an Apple `x-dictionary:` URL.

    Returns `(href, resolution_kind)` where `resolution_kind` is one of:
      - 'r_anchor': exact entry_id + verified xpointer anchor
      - 'r_entry_anchor_fallback': entry_id matched, anchor missing -> entry top
      - 'r_entry': exact entry_id (no anchor)
      - 'd_fallback': target not in dictionary -> `x-dictionary:d:<term>`
    """
    clean_term = html.unescape(term).strip()
    target = (
        graph.by_exact.get(clean_term)
        or graph.by_lower.get(clean_term.lower())
        or graph.pure_redirect_target.get(clean_term.lower())
    )
    if target is None:
        return f"x-dictionary:d:{clean_term}", "d_fallback"

    base = f"x-dictionary:r:{target.entry_id}:{bundle_id}"
    if anchor:
        clean_anchor = html.unescape(anchor).strip()
        if clean_anchor in target.anchors:
            safe_anchor = clean_anchor.replace("'", "")
            return f"{base}#xpointer(//*[@id='{safe_anchor}'])", "r_anchor"
        return base, "r_entry_anchor_fallback"
    return base, "r_entry"
