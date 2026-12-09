"""CLI for building native macOS `.dictionary` bundles from unencrypted dictionary sources."""

from __future__ import annotations

import argparse
import importlib.resources as importlib_resources
import json
import os
import plistlib
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional, Set
from xml.sax.saxutils import escape, quoteattr

from collins_macdict.baker import BakeStats, bake_entry_html
from collins_macdict.front_matter import extract_front_matter_from_bundle
from collins_macdict.graph import ContentEntry, LinkGraph, build_link_graph
from collins_macdict.source_io import (
    copy_all_media_fast,
    copy_selected_media,
    list_local_media,
    read_entries,
)

# Curated ~100-word smoke-test seed words covering dual-identity headwords,
# anchor jumps, multi-sense TOCs, illustrations, grammar tables, quotations,
# phrasal verbs, inflections, and broken-redirect edge cases.
SMOKE_SEED_WORDS: List[str] = [
    "a bed of roses", "rose", "rise", "slow", "slow-", "warm up", "warm",
    "go", "went", "go about", "go on", "go out", "go off", "go through",
    "fancy", "set", "take", "make", "work", "run", "ahead", "apart",
    "abacus", "abalone", "abbey", "accordion", "ostrich", "anchor", "compass",
    "dumbbell",
    "abandon", "abandoned", "abandonment", "abbreviate", "ability", "abuse",
    "accept", "accident", "achieve", "act", "advice", "affect",
    "abroad", "love", "time", "freedom", "truth",
    "A", "24-7", "any", "because", "between", "can", "could", "each", "either",
    "abide", "abide by", "ablaze", "on fire", "emergency room", "A & E",
    "leave of absence", "absence", "narrow",
    "a bad patch", "patch", "abdication", "abdicate", "a barrel of laughs",
    "barrel", "A bird in the hand", "bird", "a bad word to say about", "bad",
    "lead", "minute", "wind", "bow", "tear", "leave", "strand", "ditch",
    "move", "travel", "want", "desire", "bright", "light", "play", "book",
    "apple", "water", "heart", "mind", "eye", "hand", "head", "life", "way", "-way",
    "apple-pie order", "apple of someone's eye", "fulfil", "kiss", "VAT",
]

OFFICIAL_DDK_SEARCH_PATHS: List[Path] = [
    Path("/Developer/Extras/Dictionary Development Kit"),
    Path("/Applications/Xcode.app/Contents/Developer/Extras/Dictionary Development Kit"),
    Path("/Library/Developer/CommandLineTools/Extras/Dictionary Development Kit"),
]


def default_css_text() -> str:
    return (
        importlib_resources.files("collins_macdict.assets")
        .joinpath("DefaultStyle.css")
        .read_text(encoding="utf-8")
    )


def resolve_ddk_dir(explicit_ddk: Optional[Path]) -> Path:
    """Resolve user-provided or standard Apple Developer DDK installation path."""
    if explicit_ddk is not None:
        if (explicit_ddk / "bin" / "build_dict.sh").is_file():
            return explicit_ddk
        raise FileNotFoundError(
            f"Apple Dictionary Development Kit not found at: {explicit_ddk}\n"
            "Download 'Additional Tools for Xcode' from Apple Developer "
            "(https://developer.apple.com/download/all/) and pass --ddk "
            "'/path/to/Dictionary Development Kit'."
        )
    for candidate in OFFICIAL_DDK_SEARCH_PATHS:
        if (candidate / "bin" / "build_dict.sh").is_file():
            return candidate
    raise FileNotFoundError(
        "Apple Dictionary Development Kit not found in standard locations.\n"
        "Download 'Additional Tools for Xcode' from Apple Developer "
        "(https://developer.apple.com/download/all/) and pass --ddk "
        "'/path/to/Dictionary Development Kit'."
    )


def select_smoke_subset(graph: LinkGraph) -> LinkGraph:
    """Create a self-contained ~100-entry sub-graph for smoke testing."""
    selected: List[ContentEntry] = []
    seen_ids: Set[str] = set()
    for word in SMOKE_SEED_WORDS:
        e = (
            graph.by_exact.get(word)
            or graph.by_lower.get(word.lower())
            or graph.pure_redirect_target.get(word.lower())
        )
        if e is not None and e.entry_id not in seen_ids:
            selected.append(e)
            seen_ids.add(e.entry_id)

    by_exact = {e.title: e for e in selected}
    by_lower: Dict[str, ContentEntry] = {}
    for e in selected:
        klow = e.title.lower()
        if klow not in by_lower or e.title == klow:
            by_lower[klow] = e
    pure_redirect_target = {
        k: v for k, v in graph.pure_redirect_target.items() if v.entry_id in seen_ids
    }
    stats = dict(graph.stats)
    stats["content_entries"] = len(selected)
    stats["total_indexes"] = sum(len(e.indexes) for e in selected)
    return LinkGraph(
        entries=selected,
        by_exact=by_exact,
        by_lower=by_lower,
        pure_redirect_target=pure_redirect_target,
        stats=stats,
    )


def build_profile_config(
    *,
    edition: str,
    sample: bool,
    bundle_id_prefix: str,
    version: str,
) -> Dict[str, str]:
    prefix = bundle_id_prefix.rstrip(".")
    if sample and edition == "full":
        return {
            "dict_name": "CollinsCOBUILD_V230_Smoke_Full",
            "bundle_id": f"{prefix}.smoke.full",
            "display_name": "柯林斯 V2.30 冒烟测试（完整版）",
            "short_name": "柯林斯冒烟完整",
            "version": version,
        }
    if sample and edition == "lite":
        return {
            "dict_name": "CollinsCOBUILD_V230_Smoke_Lite",
            "bundle_id": f"{prefix}.smoke.lite",
            "display_name": "柯林斯 V2.30 冒烟测试（文字版）",
            "short_name": "柯林斯冒烟文字",
            "version": version,
        }
    if edition == "full":
        return {
            "dict_name": "CollinsCOBUILD_V230_Full",
            "bundle_id": f"{prefix}.full",
            "display_name": "柯林斯 COBUILD 双解 V2.30",
            "short_name": "柯林斯 V2.30",
            "version": version,
        }
    return {
        "dict_name": "CollinsCOBUILD_V230_Lite",
        "bundle_id": f"{prefix}.lite",
        "display_name": "柯林斯 COBUILD 双解 V2.30（文字版）",
        "short_name": "柯林斯 V2.30 文字",
        "version": version,
    }


def write_info_plist(
    plist_path: Path,
    *,
    bundle_id: str,
    display_name: str,
    short_name: str,
    version: str,
    has_front_matter: bool,
) -> None:
    """Generate clean macOS 15+ Info.plist (zero XSL, System Appearance, DCSElementXPath)."""
    plist_data = {
        "CFBundleDevelopmentRegion": "English",
        "CFBundleDisplayName": display_name,
        "CFBundleIdentifier": bundle_id,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": short_name,
        "CFBundleShortVersionString": version,
        "DCSDictionaryCopyright": (
            "Converted locally from user-supplied dictionary data using "
            "collins-cobuild-macos-dict. Do not redistribute copyrighted content."
        ),
        "DCSDictionaryManufacturerName": "collins-cobuild-macos-dict (unofficial tool)",
        "DCSDictionaryUseSystemAppearance": True,
        "DictionaryType": "Bilingual",
        "IndexLanguages": ["en", "zh-Hans"],
        "DCSDictionaryLanguages": [
            {
                "DCSDictionaryDescriptionLanguage": "zh_CN",
                "DCSDictionaryIndexLanguage": "en",
            },
        ],
        "DCSElementXPath": {
            "definitions": "(//div[contains(@class,'collins_en_cn')]/div[contains(@class,'caption')])[1]",
            "pos": "(//span[@class='st'])[1]",
            "pronunciation": "(//span[contains(@class,'pron') and contains(@class,'type_uk')])[1]",
        },
    }
    if has_front_matter:
        plist_data["DCSDictionaryFrontMatterReferenceID"] = "front_back_matter"

    with plist_path.open("wb") as f:
        plistlib.dump(plist_data, f, fmt=plistlib.FMT_XML)


def load_front_matter_xml(path: Optional[Path]) -> Optional[str]:
    if path is None or not path.exists():
        return None
    raw = path.read_text(encoding="utf-8").strip()
    raw = raw.replace(
        ' xmlns:d="http://www.apple.com/DTDs/DictionaryService-1.0.rng"', ""
    )
    if 'class="collinsbody' not in raw and 'class="front-back-matter"' in raw:
        raw = raw.replace(
            'class="front-back-matter"',
            'class="collinsbody front-back-matter"',
            1,
        )
    return raw


def _copy_tree_fast(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    res = subprocess.run(["cp", "-cR", str(src), str(dst)], capture_output=True)
    if res.returncode != 0:
        shutil.copytree(src, dst)


def build_dictionary(
    *,
    input_path: Path,
    media_dir: Optional[Path],
    ddk_dir: Optional[Path],
    build_dir: Path,
    out_dir: Path,
    edition: str,
    sample: bool,
    compile_bundle: bool,
    bundle_id_prefix: str = "io.github.yzforge.ccald.v230",
    version: str = "2.30.1",
    front_matter_path: Optional[Path] = None,
    css_path: Optional[Path] = None,
) -> Dict[str, object]:
    """Generate DDK sources from unencrypted input and optionally compile `.dictionary`."""
    if not input_path.is_file():
        raise FileNotFoundError(f"Unencrypted input file not found: {input_path}")
    if edition == "full" and (media_dir is None or not media_dir.is_dir()):
        raise FileNotFoundError(
            f"Full edition requires an unpacked local --media-dir containing mp3/ and img/: {media_dir}"
        )
    resolved_ddk: Optional[Path] = resolve_ddk_dir(ddk_dir) if compile_bundle else None

    t0 = time.time()
    cfg = build_profile_config(
        edition=edition,
        sample=sample,
        bundle_id_prefix=bundle_id_prefix,
        version=version,
    )
    dict_name = cfg["dict_name"]
    bundle_id = cfg["bundle_id"]

    work_dir = build_dir / dict_name
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    other_res_dir = work_dir / "OtherResources"
    other_res_dir.mkdir(exist_ok=True)

    print(f"[{dict_name}] Reading unencrypted source: {input_path.name} ...", flush=True)
    records = read_entries(input_path)
    full_graph = build_link_graph(records)
    graph = select_smoke_subset(full_graph) if sample else full_graph
    print(
        f"[{dict_name}] Graph ready: {graph.stats['content_entries']} entries, "
        f"{graph.stats['total_indexes']} indexes ({time.time() - t0:.1f}s)",
        flush=True,
    )

    stats = BakeStats()
    xml_path = work_dir / f"{dict_name}.xml"
    front_matter = load_front_matter_xml(front_matter_path)

    with xml_path.open("w", encoding="utf-8") as out:
        out.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        out.write(
            '<d:dictionary xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:d="http://www.apple.com/DTDs/DictionaryService-1.0.rng">\n'
        )
        for idx, entry in enumerate(graph.entries, 1):
            baked_html = bake_entry_html(
                entry.raw_html,
                entry_title=entry.title,
                graph=graph,
                bundle_id=bundle_id,
                edition=edition,
                stats=stats,
            )
            title_attr = quoteattr(entry.title)
            out.write(f'<d:entry id="{entry.entry_id}" d:title={title_attr}>\n')
            for val, idx_title, prio in entry.indexes:
                out.write(
                    f"  <d:index d:value={quoteattr(val)} "
                    f'd:title={quoteattr(idx_title)} d:priority="{prio}"/>\n'
                )
            out.write(f'  <h1 class="entry-title">{escape(entry.title)}</h1>\n')
            out.write(baked_html + "\n")
            out.write("</d:entry>\n")
            if idx % 5000 == 0:
                print(
                    f"[{dict_name}] Baked {idx}/{len(graph.entries)} entries...",
                    flush=True,
                )

        if front_matter:
            out.write(front_matter + "\n")
        out.write("</d:dictionary>\n")

    print(f"[{dict_name}] Validating XML with xmllint ...", flush=True)
    subprocess.run(["xmllint", "--stream", "--noout", str(xml_path)], check=True)

    media_audit: Dict[str, object] = {
        "referenced": len(stats.used_resources),
        "missing_in_media_dir": 0,
    }
    if edition == "full" and media_dir is not None:
        available = list_local_media(media_dir)
        missing = sorted(r for r in stats.used_resources if r not in available)
        media_audit["missing_in_media_dir"] = len(missing)
        media_audit["missing_samples"] = missing[:10]
        if sample:
            media_audit.update(
                copy_selected_media(media_dir, other_res_dir, stats.used_resources)
            )

    css_dst = work_dir / f"{dict_name}.css"
    if css_path is not None:
        shutil.copyfile(css_path, css_dst)
    else:
        css_dst.write_text(default_css_text(), encoding="utf-8")

    plist_dst = work_dir / f"{dict_name}.plist"
    write_info_plist(
        plist_dst,
        bundle_id=bundle_id,
        display_name=cfg["display_name"],
        short_name=cfg["short_name"],
        version=cfg["version"],
        has_front_matter=front_matter is not None,
    )

    bundle_path: Optional[Path] = None
    if compile_bundle and resolved_ddk is not None:
        print(f"[{dict_name}] Compiling .dictionary via Apple DDK ...", flush=True)
        env = os.environ.copy()
        env["preserve_unused_ref_id_in_reference_index"] = "1"
        cmd = [
            str(resolved_ddk.resolve() / "bin" / "build_dict.sh"),
            "-v",
            "10.11",
            dict_name,
            f"{dict_name}.xml",
            f"{dict_name}.css",
            f"{dict_name}.plist",
        ]
        subprocess.run(cmd, cwd=work_dir, env=env, check=True)
        built_bundle = work_dir / "objects" / f"{dict_name}.dictionary"

        if edition == "full" and not sample and media_dir is not None:
            media_audit["bundle_media_counts"] = copy_all_media_fast(
                media_dir, built_bundle / "Contents" / "Resources"
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        final_dst = out_dir / f"{dict_name}.dictionary"
        _copy_tree_fast(built_bundle, final_dst)
        bundle_path = final_dst

    elapsed = round(time.time() - t0, 2)
    report: Dict[str, object] = {
        "dict_name": dict_name,
        "bundle_id": bundle_id,
        "display_name": cfg["display_name"],
        "version": cfg["version"],
        "edition": edition,
        "sample": sample,
        "elapsed_seconds": elapsed,
        "graph_stats": graph.stats,
        "bake_stats": {
            "entries_baked": stats.entries_baked,
            "audio_converted": stats.audio_converted,
            "audio_stripped_lite": stats.audio_stripped_lite,
            "images_converted": stats.images_converted,
            "images_stripped_lite": stats.images_stripped_lite,
            "trends_stripped": stats.trends_stripped,
            "visual_thesaurus_stripped": stats.visual_thesaurus_stripped,
            "grammar_details_built": stats.grammar_details_built,
            "para_links_resolved": stats.para_links_resolved,
            "para_links_plain": stats.para_links_plain,
            "link_kinds": dict(stats.link_kinds),
            "missing_anchors_samples": stats.missing_anchors_samples,
        },
        "media_audit": media_audit,
        "output_bundle": str(bundle_path) if bundle_path else None,
    }
    report_path = work_dir / "audit_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[{dict_name}] Done in {elapsed}s! Report: {report_path}", flush=True)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="collins-macdict",
        description=(
            "Unofficial converter & stylesheet pipeline that transforms authorized, "
            "unencrypted dictionary exports (.jsonl / .txt) into native macOS "
            "Dictionary.app bundles."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser(
        "build",
        help="Convert unencrypted source (.jsonl / .txt) and optionally compile .dictionary",
    )
    p_build.add_argument(
        "--input",
        type=Path,
        default=Path("data/entries.txt"),
        help="Path to unencrypted source export (.jsonl or </> delimited .txt)",
    )
    p_build.add_argument(
        "--media-dir",
        type=Path,
        default=Path("data/media"),
        help="Directory containing unpacked mp3/ and img/ assets (required for full edition)",
    )
    p_build.add_argument(
        "--ddk",
        type=Path,
        default=None,
        help="Path to official Apple Dictionary Development Kit (from Additional Tools for Xcode)",
    )
    p_build.add_argument(
        "--edition",
        choices=("full", "lite", "both"),
        default="both",
        help="Build full (audio+images), lite (text-only), or both (default: both)",
    )
    p_build.add_argument(
        "--sample",
        action="store_true",
        help="Build ~100-entry smoke dictionary instead of all entries",
    )
    p_build.add_argument(
        "--compile",
        action="store_true",
        help="Compile .dictionary via Apple DDK build_dict.sh",
    )
    p_build.add_argument(
        "--front-matter",
        type=Path,
        default=None,
        help="Optional path to local front_back_matter.xml",
    )
    p_build.add_argument(
        "--css",
        type=Path,
        default=None,
        help="Optional custom CSS override (defaults to bundled native DefaultStyle.css)",
    )
    p_build.add_argument(
        "--bundle-id-prefix",
        default="io.github.yzforge.ccald.v230",
        help="CFBundleIdentifier prefix (default: io.github.yzforge.ccald.v230)",
    )
    p_build.add_argument(
        "--version",
        default="2.30.1",
        help="CFBundleShortVersionString (increment to bust macOS Dictionary cache)",
    )
    p_build.add_argument(
        "--build-dir",
        type=Path,
        default=Path("build"),
        help="Intermediate build directory (default: build/)",
    )
    p_build.add_argument(
        "--out-dir",
        type=Path,
        default=Path("dist"),
        help="Final .dictionary output directory (default: dist/)",
    )

    p_fm = sub.add_parser(
        "extract-front-matter",
        help="Extract optional front_back_matter.xml from your own local .dictionary bundle",
    )
    p_fm.add_argument(
        "--from-dict",
        type=Path,
        required=True,
        help="Path to an existing local .dictionary bundle",
    )
    p_fm.add_argument(
        "--out",
        type=Path,
        default=Path("data/front_back_matter.xml"),
        help="Output XML path (default: data/front_back_matter.xml)",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "extract-front-matter":
        xml = extract_front_matter_from_bundle(args.from_dict)
        if xml is None:
            raise SystemExit(
                f"No front_back_matter entry found in {args.from_dict}"
            )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(xml, encoding="utf-8")
        print(f"Extracted front_back_matter ({len(xml)} chars) -> {args.out}")
        return

    editions = ["full", "lite"] if args.edition == "both" else [args.edition]
    for ed in editions:
        build_dictionary(
            input_path=args.input,
            media_dir=args.media_dir if ed == "full" else None,
            ddk_dir=args.ddk,
            build_dir=args.build_dir,
            out_dir=args.out_dir,
            edition=ed,
            sample=args.sample,
            compile_bundle=args.compile,
            bundle_id_prefix=args.bundle_id_prefix,
            version=args.version,
            front_matter_path=args.front_matter,
            css_path=args.css,
        )


if __name__ == "__main__":
    main()
