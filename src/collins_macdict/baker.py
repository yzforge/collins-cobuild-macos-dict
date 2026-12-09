"""Clean lxml DOM baker: V2.30 MDX HTML -> native macOS Dictionary XHTML.

Supports two editions from one codebase:
- `full`: includes compact native `<audio controls preload="none">` and `<figure class="image">`.
- `lite`: pure text (omits `<audio>` and `<figure class="image">` while preserving
  all phonetics, inflected word forms, examples, grammar tables, and quotations).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote

from lxml import etree
from lxml import html as lhtml

from collins_macdict.cn_text import normalize_cn_element
from collins_macdict.graph import LinkGraph, resolve_cross_link

_HEAD_RE = re.compile(r"<head>.*?</head>", re.S | re.I)
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SOUND_RE = re.compile(r"^sound://COL(mp3/.+)$", re.I)
_IMG_RE = re.compile(r"^(?:file://|\.?)COLImg/([^?]+)", re.I)
_PART_NUM_RE = re.compile(r"^\s*(\d+)\.\s*")

_DROP_ID_PREFIXES = ("dict_tab_", "h3_", "menu_", "image-")
_STRIP_ATTRS = ("addr", "sid", "mid", "onclick", "onmouseover", "onmouseout", "language")


@dataclass
class BakeStats:
    entries_baked: int = 0
    xml_fallbacks: int = 0
    audio_converted: int = 0
    audio_stripped_lite: int = 0
    images_converted: int = 0
    images_stripped_lite: int = 0
    trends_stripped: int = 0
    visual_thesaurus_stripped: int = 0
    grammar_details_built: int = 0
    para_links_resolved: int = 0
    para_links_plain: int = 0
    link_kinds: Counter = field(default_factory=Counter)
    used_resources: Set[str] = field(default_factory=set)
    missing_anchors_samples: List[Tuple[str, str]] = field(default_factory=list)


def _classes(el: etree._Element) -> List[str]:
    return (el.get("class") or "").split()


def _has_class(el: etree._Element, cls: str) -> bool:
    return cls in _classes(el)


def _remove_el(el: etree._Element) -> None:
    parent = el.getparent()
    if parent is None:
        return
    # Preserve tail text before removing element
    if el.tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + el.tail
        else:
            parent.text = (parent.text or "") + el.tail
    parent.remove(el)


def _unwrap_el(el: etree._Element) -> None:
    """Remove wrapper element while preserving its text, children, and tail in order."""
    parent = el.getparent()
    if parent is None:
        return
    idx = parent.index(el)
    if el.text:
        if idx == 0:
            parent.text = (parent.text or "") + el.text
        else:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + el.text
    children = list(el)
    for child in children:
        parent.insert(idx, child)
        idx += 1
    if el.tail:
        if children:
            children[-1].tail = (children[-1].tail or "") + el.tail
        elif idx == 0:
            parent.text = (parent.text or "") + el.tail
        else:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + el.tail
    parent.remove(el)


def _convert_frequency(root: etree._Element) -> None:
    """Replace 5 red-dot divs with crisp native star rating (★★★★☆)."""
    for div in list(root.iter("div")):
        if not _has_class(div, "word-frequency-img"):
            continue
        spans = [c for c in div if c.tag == "span" and _has_class(c, "level")]
        if not spans:
            continue
        level = sum(1 for s in spans if _has_class(s, "roundRed"))
        level = max(0, min(5, level))
        title = div.get("title") or f"Collins frequency {level}/5"
        div.clear()
        div.set("class", "word-frequency-img")
        div.set("title", title)
        if level > 0:
            on_span = etree.SubElement(div, "span", {"class": "star-on"})
            on_span.text = "★" * level
        if level < 5:
            off_span = etree.SubElement(div, "span", {"class": "star-off"})
            off_span.text = "☆" * (5 - level)


def _convert_sound_links(
    root: etree._Element,
    *,
    edition: str,
    stats: BakeStats,
) -> None:
    """Convert `sound://COLmp3/...` anchors while strictly preserving child order."""
    for a in list(root.iter("a")):
        href = a.get("href") or ""
        m = _SOUND_RE.match(href)
        if not m:
            continue
        mp3_rel = m.group(1)

        # Strip icomoon speaker icon children (U+EA27)
        for child in list(a):
            if any(c.startswith("icon-speak") for c in _classes(child)):
                _remove_el(child)

        is_orth = _has_class(a, "orth")
        # Determine pron accent class if present
        accent_cls = ""
        for child in a:
            if _has_class(child, "type_uk"):
                accent_cls = " pron-uk"
                break
            if _has_class(child, "type_us"):
                accent_cls = " pron-us"
                break

        wrapper = etree.Element("span")
        if is_orth:
            wrapper.set("class", "orth")
            if a.get("title"):
                wrapper.set("title", a.get("title"))
        else:
            wrapper.set("class", f"pron-item{accent_cls}")

        # Preserve text & children in EXACT original order
        if a.text:
            clean_txt = a.text.replace("\uea27", "").strip()
            if clean_txt:
                wrapper.text = clean_txt

        for child in list(a):
            # Trim trailing whitespace inside phonetic spans
            if child.text:
                child.text = child.text.replace("\uea27", "")
            if len(child) == 0 and child.text:
                child.text = child.text.strip()
            elif len(child) > 0:
                if child.text:
                    child.text = child.text.lstrip()
                last = child[-1]
                if last.tail:
                    last.tail = last.tail.rstrip()
            wrapper.append(child)

        if edition == "full":
            stats.used_resources.add(mp3_rel)
            stats.audio_converted += 1
            audio_cls = "pron-audio form-audio" if is_orth else "pron-audio"
            audio = etree.SubElement(
                wrapper,
                "audio",
                {
                    "class": audio_cls,
                    "controls": "controls",
                    "preload": "none",
                    "src": mp3_rel,
                },
            )
            audio.text = ""
        else:
            stats.audio_stripped_lite += 1

        wrapper.tail = a.tail
        parent = a.getparent()
        if parent is not None:
            parent.replace(a, wrapper)

    # Remove any leftover orphan icomoon speaker spans
    for span in list(root.iter("span")):
        if any(c.startswith("icon-speak") for c in _classes(span)):
            _remove_el(span)

    # Mark first UK and first US pronunciation items inside each .word_entry > .pron
    for pron_wrap in root.xpath(".//div[contains(@class,'word_entry')]/span[contains(@class,'pron')]"):
        seen_uk = False
        seen_us = False
        for item in pron_wrap:
            if item.tag != "span":
                continue
            cls = _classes(item)
            if "pron-uk" in cls and not seen_uk:
                item.set("class", " ".join(cls + ["first-uk"]))
                seen_uk = True
            elif "pron-us" in cls and not seen_us:
                item.set("class", " ".join(cls + ["first-us"]))
                seen_us = True


def _convert_images(
    root: etree._Element,
    *,
    edition: str,
    stats: BakeStats,
) -> None:
    """Clean image blocks, strip JS modal duplicates, handle full vs lite."""
    # Always drop JS modal container `#image-show`
    for modal in list(root.xpath(".//*[@id='image-show']")):
        _remove_el(modal)

    for div in list(root.iter("div")):
        cls = _classes(div)
        if "collins_en_cn" in cls and "image" in cls:
            if edition == "lite":
                stats.images_stripped_lite += 1
                _remove_el(div)
                continue
            img = div.find(".//img")
            if img is None:
                _remove_el(div)
                continue
            src = img.get("src") or ""
            m = _IMG_RE.match(src)
            if not m:
                _remove_el(div)
                continue
            img_rel = f"img/{m.group(1)}"
            stats.used_resources.add(img_rel)
            stats.images_converted += 1

            cap_el = div.find(".//span[@class='image-text']")
            cap_text = (
                "".join(cap_el.itertext()).strip() if cap_el is not None else ""
            )

            fig = etree.Element("figure", {"class": "image"})
            new_img = etree.SubElement(
                fig,
                "img",
                {"src": img_rel, "alt": cap_text or "illustration"},
            )
            new_img.tail = ""
            if cap_text:
                fc = etree.SubElement(fig, "figcaption")
                fc.text = cap_text
            fig.tail = div.tail
            parent = div.getparent()
            if parent is not None:
                parent.replace(div, fig)

    # Rewrite any remaining img tags (e.g. inside grammarInfo)
    for img in list(root.iter("img")):
        src = img.get("src") or ""
        m = _IMG_RE.match(src)
        if m:
            if edition == "lite":
                stats.images_stripped_lite += 1
                _remove_el(img)
            else:
                img_rel = f"img/{m.group(1)}"
                img.set("src", img_rel)
                stats.used_resources.add(img_rel)
                stats.images_converted += 1


def _strip_trends_and_junk(root: etree._Element, stats: BakeStats) -> None:
    """Remove Trends, empty VisualThesaurus, Eudic/iPhone junk, tts_button, scripts."""
    for tag in ("script", "style", "link", "meta"):
        for el in list(root.iter(tag)):
            _remove_el(el)

    for el in list(root.iter()):
        if el.getparent() is None:
            continue
        cls = _classes(el)
        eid = el.get("id") or ""
        if eid == "debugiPhone" or "eudicbugworkround" in cls or "tts_button" in cls:
            _remove_el(el)
            continue
        if "trend" in cls and ("addon" in cls or "collins_en_cn" in cls):
            stats.trends_stripped += 1
            _remove_el(el)
            continue
        if "VisualThesaurus" in cls:
            stats.visual_thesaurus_stripped += 1
            _remove_el(el)
            continue
        if "cn_before" in cls:
            _remove_el(el)
            continue


def _convert_grammar_info(root: etree._Element, stats: BakeStats) -> None:
    """Convert JS-folded `grammarInfo` blocks into zero-JS native `<details open>`."""
    for div in list(root.iter("div")):
        if div.getparent() is None:
            continue
        cls = _classes(div)
        if "grammarInfo" not in cls:
            continue
        tables = div.findall(".//table")
        # Filter out empty tables
        tables = [t for t in tables if "".join(t.itertext()).strip()]
        if not tables:
            _remove_el(div)
            continue

        # Collect header labels
        label_texts: List[str] = []
        for sp in div.xpath(".//div[contains(@class,'caption')]//span[contains(@class,'text_blue')]"):
            txt = "".join(sp.itertext()).strip()
            if txt and txt not in label_texts:
                label_texts.append(txt)
        summary_text = " · ".join(label_texts) if label_texts else "Grammar & Usage"

        details = etree.Element("details", {"class": "grammarInfo", "open": "open"})
        summary = etree.SubElement(details, "summary")
        summary.text = summary_text
        body = etree.SubElement(details, "div", {"class": "gInfoBody"})
        for tbl in tables:
            tbl.tail = ""
            body.append(tbl)
        details.tail = div.tail
        parent = div.getparent()
        if parent is not None:
            parent.replace(div, details)
            stats.grammar_details_built += 1


def _normalize_anchors(root: etree._Element) -> Tuple[Set[str], Dict[Tuple[int, int], str]]:
    """Promote `<a name="...">` anchors to clean unique `id` attributes.

    Returns:
      - `valid_ids`: set of all `id` attributes present in this entry.
      - `sense_id_map`: `(word_block_idx, sense_num)` -> `id` for resolving `para="0,1"`.
    """
    # 1. Strip transient MDict IDs (dict_tab_3, h3_1, menu_1) that collide in multi-word pages
    for el in root.iter():
        eid = el.get("id")
        if eid and eid.startswith(_DROP_ID_PREFIXES):
            del el.attrib["id"]

    # 2. Promote <a class="anchor" name="X"> inside .caption or <a href="javascript:;" name="part_1"> inside <h3>
    for a in list(root.iter("a")):
        name = (a.get("name") or "").strip()
        href = (a.get("href") or "").strip()
        if not name or (href and not href.startswith("javascript:")):
            continue
        parent = a.getparent()
        if parent is None:
            continue

        if _has_class(parent, "caption") and not parent.get("id"):
            parent.set("id", name)
            _unwrap_el(a)
        elif parent.tag == "h3" and not parent.get("id"):
            parent.set("id", name)
            _unwrap_el(a)
        else:
            nxt = a.getnext()
            if (
                nxt is not None
                and nxt.tag == "div"
                and _has_class(nxt, "word_entry")
                and not nxt.get("id")
            ):
                nxt.set("id", name)
                _unwrap_el(a)
            else:
                # Keep as clean empty anchor span
                sp = etree.Element("span", {"id": name, "class": "entry-anchor"})
                sp.text = a.text
                for ch in list(a):
                    sp.append(ch)
                sp.tail = a.tail
                parent.replace(a, sp)

    # 3. Deduplicate any remaining duplicate IDs within the entry
    seen_ids: Set[str] = set()
    for el in root.iter():
        eid = el.get("id")
        if not eid:
            continue
        if eid in seen_ids:
            del el.attrib["id"]
        else:
            seen_ids.add(eid)

    # 4. Build (word_idx, sense_num) -> caption id map for `para="0,1"` links
    sense_id_map: Dict[Tuple[int, int], str] = {}
    word_blocks = root.xpath(".//div[contains(@class,'word_entry')]")
    # Also scan captions in order, resetting counter per word_entry block
    cur_word_idx = -1
    for el in root.iter():
        if el.tag == "div" and _has_class(el, "word_entry"):
            cur_word_idx += 1
        elif el.tag == "div" and _has_class(el, "caption"):
            cid = el.get("id")
            if not cid:
                continue
            widx = max(0, cur_word_idx)
            # Check explicit .num or trailing _N in cid
            num_el = el.find("span[@class='num']")
            snum = None
            if num_el is not None and (num_el.text or "").strip().isdigit():
                snum = int(num_el.text.strip())
            else:
                m = re.search(r"_(\d+)$", cid)
                if m:
                    snum = int(m.group(1))
            if snum is not None:
                sense_id_map.setdefault((widx, snum), cid)

    return seen_ids, sense_id_map


def _unfold_and_clean_classes(root: etree._Element) -> None:
    """Remove JS fold classes (`close`, `open`, `hidden`, `hide_cn`), clean `part_list`."""
    for el in root.iter():
        cls = _classes(el)
        if not cls:
            continue
        kept = [
            c
            for c in cls
            if c not in ("close", "open", "hidden", "hide_cn", "cn_after")
        ]
        if kept != cls:
            if kept:
                el.set("class", " ".join(kept))
            else:
                del el.attrib["class"]
        # Strip inline `display:block` / `font-weight:bold` clutter selectively
        if el.get("style") == "display:block":
            del el.attrib["style"]
        for attr in _STRIP_ATTRS:
            if attr in el.attrib:
                del el.attrib[attr]

    # Clean empty <ul> or empty .def_cn / .text_blue spans
    for ul in list(root.iter("ul")):
        if len(ul) == 0 and not (ul.text or "").strip():
            _remove_el(ul)
    for sp in list(root.iter("span")):
        if (
            (_has_class(sp, "def_cn") or _has_class(sp, "text_blue"))
            and len(sp) == 0
            and not (sp.text or "").strip()
        ):
            _remove_el(sp)

    # Clean part_list leading numbers into <span class="part-num">
    for li in root.xpath(".//div[contains(@class,'part_list')]//li"):
        if li.text:
            m = _PART_NUM_RE.match(li.text)
            if m:
                num_str = m.group(1)
                rest = li.text[m.end() :]
                li.text = ""
                num_sp = etree.Element("span", {"class": "part-num"})
                num_sp.text = f"{num_str}."
                num_sp.tail = " " + rest if rest else " "
                li.insert(0, num_sp)


def _rewrite_links(
    root: etree._Element,
    *,
    entry_title: str,
    valid_ids: Set[str],
    sense_id_map: Dict[Tuple[int, int], str],
    graph: LinkGraph,
    bundle_id: str,
    stats: BakeStats,
) -> None:
    """Rewrite all `entry://`, `javascript:` (including `para`), and external links."""
    for a in list(root.iter("a")):
        href = (a.get("href") or "").strip()
        para = (a.get("para") or "").strip()

        if href.startswith("javascript:"):
            if para:
                # Sense reference inside grammarInfo table, e.g. para="0,1"
                label = "".join(a.itertext()).strip()
                parts = para.split(",")
                target_id = None
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    target_id = sense_id_map.get((int(parts[0]), int(parts[1])))
                    if target_id is None:
                        target_id = sense_id_map.get((0, int(parts[1])))
                if target_id and target_id in valid_ids:
                    a.clear()
                    a.set("class", "sense-ref")
                    a.set("href", f"#xpointer(//*[@id='{target_id}'])")
                    a.text = label or parts[-1]
                    stats.para_links_resolved += 1
                else:
                    sp = etree.Element("span", {"class": "sense-ref"})
                    sp.text = label
                    sp.tail = a.tail
                    parent = a.getparent()
                    if parent is not None:
                        parent.replace(a, sp)
                    stats.para_links_plain += 1
            else:
                _unwrap_el(a)
            continue

        if href.startswith("entry://"):
            raw_target = unquote(href[len("entry://") :]).strip()
            if raw_target.startswith("#"):
                # Intra-entry anchor jump (part_list, tab_multiwords)
                anc = raw_target[1:]
                if anc in valid_ids:
                    safe_anc = anc.replace("'", "")
                    a.set("href", f"#xpointer(//*[@id='{safe_anc}'])")
                    stats.link_kinds["intra_anchor"] += 1
                else:
                    stats.link_kinds["intra_anchor_missing"] += 1
                    if len(stats.missing_anchors_samples) < 20:
                        stats.missing_anchors_samples.append((entry_title, raw_target))
                    _unwrap_el(a)
            else:
                if "#" in raw_target:
                    term, anc = raw_target.split("#", 1)
                else:
                    term, anc = raw_target, None
                new_href, kind = resolve_cross_link(graph, term, anc, bundle_id)
                a.set("href", new_href)
                stats.link_kinds[kind] += 1
                if kind == "r_entry_anchor_fallback" and len(stats.missing_anchors_samples) < 20:
                    stats.missing_anchors_samples.append((entry_title, raw_target))
            continue

        if href.startswith(("http://", "https://")):
            # Keep clean external link or convert known Collins URL if present
            stats.link_kinds["external_http"] += 1


def _normalize_chinese_nodes(root: etree._Element) -> None:
    """Apply safe Chinese punctuation/spacing rules ONLY to Chinese DOM nodes."""
    # 1. Chinese definitions (.def_cn)
    for el in root.xpath(".//span[contains(@class,'def_cn')]"):
        normalize_cn_element(el, is_def_cn=True)

    # 2. Bilingual example sentences: <li> with <p> (EN) + <p> (CN)
    for li in root.xpath(".//div[contains(@class,'example') or contains(@class,'note')]//li"):
        ps = [c for c in li if c.tag == "p"]
        if len(ps) >= 2:
            if not ps[0].get("class"):
                ps[0].set("class", "ex-en")
            ps[1].set("class", "ex-cn")
            normalize_cn_element(ps[1], is_def_cn=False)
        elif len(ps) == 1 and not ps[0].get("class"):
            ps[0].set("class", "ex-en")

    # 3. Chinese text inside part_list and part_main h3
    for el in root.xpath(".//div[contains(@class,'part_list')]//a | .//div[contains(@class,'part_main')]/h3"):
        for sp in el.xpath(".//span[contains(@class,'chinese-text')]"):
            normalize_cn_element(sp, is_def_cn=False)


def bake_entry_html(
    raw_html: str,
    *,
    entry_title: str,
    graph: LinkGraph,
    bundle_id: str,
    edition: str,
    stats: BakeStats,
) -> str:
    """Transform one raw V2.30 MDX HTML entry into clean Apple Dictionary XHTML."""
    cleaned = _CTRL_CHAR_RE.sub("", _HEAD_RE.sub("", raw_html)).strip()
    if not cleaned:
        return '<div class="collinsbody"></div>'

    fragments = lhtml.fragments_fromstring(cleaned)
    if not isinstance(fragments, list):
        fragments = [fragments]

    # Wrap all top-level fragments inside a single container if needed
    root = etree.Element("div", {"class": "_entry_root"})
    for frag in fragments:
        if isinstance(frag, str):
            if frag.strip():
                sp = etree.SubElement(root, "span")
                sp.text = frag
        else:
            root.append(frag)

    _strip_trends_and_junk(root, stats)
    _convert_frequency(root)
    _convert_sound_links(root, edition=edition, stats=stats)
    _convert_images(root, edition=edition, stats=stats)
    _convert_grammar_info(root, stats)
    valid_ids, sense_id_map = _normalize_anchors(root)
    _unfold_and_clean_classes(root)
    _rewrite_links(
        root,
        entry_title=entry_title,
        valid_ids=valid_ids,
        sense_id_map=sense_id_map,
        graph=graph,
        bundle_id=bundle_id,
        stats=stats,
    )
    _normalize_chinese_nodes(root)

    # Ensure root content lives inside `.collinsbody`
    collins_divs = [c for c in root if c.tag == "div" and _has_class(c, "collinsbody")]
    if len(collins_divs) == 1 and len(root) == 1:
        out_el = collins_divs[0]
    else:
        out_el = etree.Element("div", {"class": "collinsbody"})
        for child in list(root):
            out_el.append(child)

    # Remove empty name attributes or invalid XML attribute names
    for el in out_el.iter():
        for k in list(el.attrib.keys()):
            if not re.match(r"^[A-Za-z_][A-Za-z0-9._:-]*$", k):
                del el.attrib[k]

    stats.entries_baked += 1
    return etree.tostring(out_el, encoding="unicode", method="xml")
