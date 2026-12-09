"""Safe Chinese-only text node punctuation & CJK-Latin spacing normalizer.

Only ever applied to text nodes inside Chinese definition (.def_cn) and Chinese
example translation (<p>) containers—never to English prose or XML markup.
"""

from __future__ import annotations

import re
from lxml import etree

_CJK = r"\u4e00-\u9fff\u3400-\u4dbf"

# Punctuation & spacing rules applied strictly to Chinese text segments.
_RULES = [
    # Remove stray spaces immediately before Chinese/ASCII punctuation inside CN text
    (re.compile(r"\s+([，。；：！？、）】》])"), r"\1"),
    # Half-width punctuation in Chinese context -> full-width
    # Protect decimals/numbers like 3,000 or 12:30
    (re.compile(r"(?<!\d),\s*(?!\d)"), "，"),
    (re.compile(rf"(?<=[{_CJK}])\s*,\s*"), "，"),
    (re.compile(rf"\s*,\s*(?=[{_CJK}])"), "，"),
    (re.compile(r"\s*;\s*"), "；"),
    (re.compile(r"(?<!\d):\s*(?!\d)"), "："),
    (re.compile(r"\s*\?\s*"), "？"),
    (re.compile(r"\s*!\s*"), "！"),
    # Parentheses around Chinese text
    (re.compile(rf"\s*\(\s*([^()]*[{_CJK}][^()]*)\s*\)\s*"), r"（\1）"),
    # Trailing ASCII period after CJK character -> Chinese full stop
    (re.compile(rf"([{_CJK}])\.(?!\.)"), r"\1。"),
    # CJK <-> Latin/digit spacing (subtle single space, Apple-style)
    (re.compile(rf"([{_CJK}])([A-Za-z0-9])"), r"\1 \2"),
    (re.compile(rf"([A-Za-z0-9%])([{_CJK}])"), r"\1 \2"),
    # Collapse accidental multi-spaces
    (re.compile(r"[ \t]{2,}"), " "),
    # Clean trailing semicolons often left by V2.30 def_cn (e.g. "粉红色葡萄酒;")
    (re.compile(r"[；;]+\s*$"), ""),
]

_HAS_CJK_RE = re.compile(rf"[{_CJK}]")


def normalize_cn_text(text: str, *, strip_trailing_semicolon: bool = False) -> str:
    """Normalize punctuation and CJK-Latin spacing in a Chinese text string."""
    if not text or not _HAS_CJK_RE.search(text):
        return text
    out = text
    for idx, (pattern, repl) in enumerate(_RULES):
        if idx == len(_RULES) - 1 and not strip_trailing_semicolon:
            continue
        out = pattern.sub(repl, out)
    return out


def normalize_cn_element(el: etree._Element, *, is_def_cn: bool = False) -> None:
    """Safely normalize text inside a Chinese DOM element without breaking tags.

    Because V2.30 splits Chinese translations across `<span class="chinese-text">`
    and raw English words (e.g. `<p>a <span class="chinese-text">或</span> an</p>`),
    we normalize individual text/tail slots and boundary spacing cleanly.
    """
    # Collect all text slots in document order: (node, attr_name)
    slots: list[tuple[etree._Element, str]] = []

    def _walk(node: etree._Element) -> None:
        if node.text:
            slots.append((node, "text"))
        for child in node:
            _walk(child)
            if child.tail:
                slots.append((child, "tail"))

    _walk(el)
    if not slots:
        return

    last_idx = len(slots) - 1
    for i, (node, attr) in enumerate(slots):
        val = getattr(node, attr)
        if not val:
            continue
        # Preserve leading/trailing single space across inline element boundaries
        lead = " " if val[0].isspace() else ""
        trail = " " if val[-1].isspace() else ""
        core = val.strip()
        if not core:
            continue
        if _HAS_CJK_RE.search(core):
            core = normalize_cn_text(
                core, strip_trailing_semicolon=(is_def_cn and i == last_idx)
            )
        else:
            # Pure punctuation between <span class="chinese-text"> chunks, e.g. ";"
            if core == ";":
                core = "" if (is_def_cn and i == last_idx) else "；"
                lead = ""
                trail = ""
            elif core == ",":
                core = "，"
                lead = ""
                trail = ""
        setattr(node, attr, f"{lead}{core}{trail}" if core else "")

    # Strip outer whitespace of the container itself
    if el.text:
        el.text = el.text.lstrip()
    # Trim trailing whitespace on the final slot
    last_node, last_attr = slots[-1]
    last_val = getattr(last_node, last_attr)
    if last_val:
        setattr(last_node, last_attr, last_val.rstrip())
