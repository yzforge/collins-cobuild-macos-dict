"""Unit tests for collins_macdict."""

from __future__ import annotations

import json
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from collins_macdict.baker import BakeStats, bake_entry_html
from collins_macdict.cli import build_parser, build_profile_config, default_css_text
from collins_macdict.cn_text import normalize_cn_text
from collins_macdict.front_matter import extract_front_matter_from_bundle
from collins_macdict.graph import build_link_graph, resolve_cross_link
from collins_macdict.source_io import copy_selected_media, list_local_media, read_entries


class SourceIoTests(unittest.TestCase):
    def test_reads_jsonl_and_plaintext_delimited_exports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            jsonl_path = tdir / "entries.jsonl"
            jsonl_path.write_text(
                json.dumps({"key": "rose", "html": "<div>flower</div>"}) + "\n"
                + json.dumps({"key": "roses", "html": "@@@LINK=rose"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                read_entries(jsonl_path),
                [("rose", "<div>flower</div>"), ("roses", "@@@LINK=rose")],
            )

            txt_path = tdir / "entries.txt"
            txt_path.write_text(
                "rose\n<div>flower</div>\n</>\nroses\n@@@LINK=rose\n</>\n",
                encoding="utf-8",
            )
            self.assertEqual(
                read_entries(txt_path),
                [("rose", "<div>flower</div>"), ("roses", "@@@LINK=rose")],
            )

    def test_lists_and_copies_local_media(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            media = tdir / "media"
            (media / "COLmp3").mkdir(parents=True)
            (media / "COLImg").mkdir(parents=True)
            (media / "COLmp3" / "a.mp3").write_bytes(b"mp3data")
            (media / "COLImg" / "b.jpg").write_bytes(b"jpgdata")

            avail = list_local_media(media)
            self.assertEqual(avail, {"mp3/a.mp3", "img/b.jpg"})

            dst = tdir / "out"
            res = copy_selected_media(media, dst, ["mp3/a.mp3", "img/missing.jpg"])
            self.assertEqual(res, {"copied": 1, "missing": 1})
            self.assertEqual((dst / "mp3" / "a.mp3").read_bytes(), b"mp3data")


class GraphResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.records = [
            (
                "a bed of roses",
                '<div class="collinsbody"><div class="caption">'
                '<a class="explain" href="entry://rose#rose_6">rose</a></div></div>',
            ),
            (
                "rose",
                '<div class="collinsbody"><div class="word_entry">'
                '<span class="word_key">rosé</span><span class="word_key">rose</span>'
                '<div class="form_inflected"><a class="orth" href="sound://COLmp3/1.mp3">'
                ' roses<span class="icon-speak-form">\uea27</span></a></div></div>'
                '<div class="caption"><a class="anchor" name="rose_6"></a>sense 6</div></div>',
            ),
            ("rose", "@@@LINK=rise"),
            ("roses", "@@@LINK=rose"),
            ("rise", '<div class="collinsbody"><div class="word_entry"><span class="word_key">rise</span></div></div>'),
            ("slow", '<div class="collinsbody"><div class="word_entry"><span class="word_key">slow</span></div></div>'),
            ("slow", "@@@LINK=slow-"),
            ("slow-", '<div class="collinsbody"><div class="word_entry"><span class="word_key">slow-</span></div></div>'),
            ("slower", "@@@LINK=slow"),
            ("vax", "@@@LINK=value added tax"),
            ("kiss-and-tell", "@@@LINK=kiss and tell"),
        ]
        self.graph = build_link_graph(self.records)

    def test_bed_of_roses_resolves_to_rose_not_rise(self) -> None:
        rose_id = self.graph.by_exact["rose"].entry_id
        rise_id = self.graph.by_exact["rise"].entry_id
        self.assertNotEqual(rose_id, rise_id)

        href, kind = resolve_cross_link(self.graph, "rose", "rose_6", "test.bundle")
        self.assertEqual(kind, "r_anchor")
        self.assertEqual(
            href,
            f"x-dictionary:r:{rose_id}:test.bundle#xpointer(//*[@id='rose_6'])",
        )

    def test_pure_redirect_stops_at_first_content_entry(self) -> None:
        self.assertEqual(self.graph.pure_redirect_target["slower"].title, "slow")
        self.assertEqual(self.graph.pure_redirect_target["roses"].title, "rose")

    def test_dual_key_indexes_both_primary_and_secondary(self) -> None:
        rose_entry = self.graph.by_exact["rose"]
        rise_entry = self.graph.by_exact["rise"]
        rose_idx = {(v, p) for v, _, p in rose_entry.indexes}
        rise_idx = {(v, p) for v, _, p in rise_entry.indexes}
        self.assertIn(("rose", 2), rose_idx)
        self.assertIn(("rosé", 2), rose_idx)
        self.assertIn(("roses", 1), rose_idx)
        self.assertIn(("rose", 1), rise_idx)

    def test_broken_redirects_skipped(self) -> None:
        self.assertEqual(self.graph.stats["skipped_broken_redirects"], 2)
        self.assertNotIn("vax", self.graph.pure_redirect_target)


class BakerTests(unittest.TestCase):
    SAMPLE_HTML = (
        '<head><link href="colcobuildstyle.css"/><script>alert(1)</script></head>'
        '<div class="collinsbody">'
        '<div class="word_entry"><span class="word_key">go</span>'
        '<div class="word-frequency-img" title="Extremely Common">'
        '<span class="level level1 roundRed"></span>'
        '<span class="level level2 roundRed"></span>'
        '<span class="level level3 roundRed"></span>'
        '<span class="level level4 roundRed"></span>'
        '<span class="level level5"></span></div>'
        '<span class="pron">'
        '<a href="sound://COLmp3/23942.mp3"><span class="pron type_uk">g<span class="hi rend-u">oʊ</span> </span>'
        '<span class="icon-speak-uk">\uea27</span></a>'
        '<a href="sound://COLmp3/en_us_go.mp3"><span class="pron type_us">goʊ </span>'
        '<span class="icon-speak-us">\uea27</span></a>'
        '</span>'
        '<div class="form_inflected"><span class="var">Word forms: </span>'
        '<span class="lbl type-gram">past tense</span> '
        '<a class="orth" href="sound://COLmp3/61533.mp3" title="past tense"> went'
        '<span class="icon-speak-form">\uea27</span></a></div></div>'
        '<div class="part_list"><ul><li>1. <a href="entry://#part_1">MOVING <span class="chinese-text">移动;离开</span></a></li></ul></div>'
        '<div class="part_main"><h3 class="close" id="h3_1" mid="1">'
        '<a href="javascript:;" name="part_1">MOVING</a></h3>'
        '<div class="collins_content hidden">'
        '<div class="collins_en_cn example"><div class="caption hide_cn">'
        '<a class="anchor" name="go_1"></a><span class="num">1</span>'
        '<span class="st">VERB</span>'
        '<span class="def_cn cn_before"><span class="chinese-text">去;走;</span></span>'
        'When you <b>go</b> somewhere. '
        '<span class="def_cn cn_after"><span class="chinese-text">去;走;</span></span>'
        '</div><ul><li><p>Let us <b>go</b>.<a class="tts_button"> </a></p>'
        '<p><span class="chinese-text">我们走吧,24小时!</span></p></li></ul></div>'
        '<div class="collins_en_cn image"><div class="caption caption-image">'
        '<span class="image-text">Image of <b>go</b></span></div>'
        '<img class="word-image-small" src="file://COLImg/go.jpg?version=3.1.121"/>'
        '<div id="image-show"><img id="word-image-full" src="file://COLImg/go.jpg"/></div></div>'
        '<div class="collins_en_cn grammarInfo addon folded">'
        '<div class="caption"><div class="cc_addon_text">'
        '<span class="text_blue Thesaurus">Thesaurus</span></div></div>'
        '<div class="gInfoContent"><div class="gInfoContainer">'
        '<table class="gInfoTable"><tr class="gInfoRow"><td class="gInfoCell">'
        '<a href="javascript:void(0)" para="0,1"><span>1</span></a></td></tr></table>'
        '</div></div></div>'
        '<div class="collins_en_cn addon trend folded"><div class="trendChart">x</div></div>'
        '</div></div></div>'
        '<span class="eudicbugworkround"> </span><div id="debugiPhone"></div>'
    )

    def _make_graph(self):
        return build_link_graph([("go", self.SAMPLE_HTML)])

    def test_full_edition_baking(self) -> None:
        graph = self._make_graph()
        stats = BakeStats()
        out = bake_entry_html(
            self.SAMPLE_HTML,
            entry_title="go",
            graph=graph,
            bundle_id="test.bundle",
            edition="full",
            stats=stats,
        )
        for forbidden in ("<script", "trend", "\uea27", "cn_before", "tts_button", "javascript:", "image-show", "eudicbugworkround"):
            self.assertNotIn(forbidden, out)
        self.assertIn("★★★★", out)
        self.assertLess(out.index("type_uk"), out.index('src="mp3/23942.mp3"'))
        self.assertIn("went", out)
        self.assertIn('src="mp3/61533.mp3"', out)
        self.assertEqual(out.count('src="img/go.jpg"'), 1)
        self.assertIn('id="part_1"', out)
        self.assertIn('href="#xpointer(//*[@id=\'part_1\'])"', out)
        self.assertIn('href="#xpointer(//*[@id=\'go_1\'])"', out)
        self.assertIn('<details class="grammarInfo" open="open">', out)
        self.assertIn("去；走", out)
        self.assertIn("我们走吧，24 小时！", out)

    def test_lite_edition_strips_audio_and_images_keeps_text(self) -> None:
        graph = self._make_graph()
        stats = BakeStats()
        out = bake_entry_html(
            self.SAMPLE_HTML,
            entry_title="go",
            graph=graph,
            bundle_id="test.bundle",
            edition="lite",
            stats=stats,
        )
        self.assertNotIn("<audio", out)
        self.assertNotIn("<img", out)
        self.assertEqual(len(stats.used_resources), 0)
        self.assertIn("went", out)


class ChineseNormalizerTests(unittest.TestCase):
    def test_preserves_english_and_numbers(self) -> None:
        self.assertEqual(
            normalize_cn_text("An abacus is a frame, used at 12:30 for 3,000 items."),
            "An abacus is a frame, used at 12:30 for 3,000 items.",
        )

    def test_normalizes_chinese_punctuation_and_spacing(self) -> None:
        self.assertEqual(
            normalize_cn_text("粉红色葡萄酒;", strip_trailing_semicolon=True),
            "粉红色葡萄酒",
        )
        self.assertEqual(
            normalize_cn_text("在12:30有3,000人参加(中文测试),真棒!"),
            "在 12:30 有 3,000 人参加（中文测试），真棒！",
        )


class StylesheetAndCliTests(unittest.TestCase):
    def test_bundled_css_is_strictly_scoped(self) -> None:
        css = default_css_text()
        no_comments = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        bare = re.findall(
            r"(?m)^(?:\*|body|ul|li|a|img|table|tr|td|th|div|p|span)\s*[,{:]",
            no_comments,
        )
        self.assertEqual(bare, [], f"Found unscoped selectors: {bare}")
        self.assertIn("@media (prefers-dark-interface)", css)
        self.assertIn("@media (prefers-color-scheme: dark)", css)
        self.assertIn("html.apple_client-panel", css)

    def test_cli_parser_and_profile_config(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "build",
                "--input",
                "data/entries.txt",
                "--edition",
                "lite",
                "--sample",
                "--bundle-id-prefix",
                "com.example.dict",
            ]
        )
        self.assertEqual(args.command, "build")
        self.assertEqual(args.edition, "lite")
        self.assertTrue(args.sample)

        cfg = build_profile_config(
            edition="lite",
            sample=False,
            bundle_id_prefix="com.example.dict",
            version="2.30.2",
        )
        self.assertEqual(cfg["bundle_id"], "com.example.dict.lite")
        self.assertEqual(cfg["version"], "2.30.2")

    def test_extract_front_matter_from_synthetic_body_data(self) -> None:
        sample_xml = '<d:entry id="front_back_matter" d:title="Front/Back Matter"><div>ok</div></d:entry>'
        payload = sample_xml.encode("utf-8")
        decomp = struct.pack("<I", len(payload)) + payload
        comp = zlib.compress(decomp)
        chunk = struct.pack("<II", len(comp) + 8, len(decomp)) + comp
        body_bytes = b"\x00" * 0x60 + struct.pack("<I", len(chunk)) + chunk

        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "test.dictionary"
            res = bundle / "Contents" / "Resources"
            res.mkdir(parents=True)
            (res / "Body.data").write_bytes(body_bytes)
            extracted = extract_front_matter_from_bundle(bundle)
            self.assertEqual(extracted, sample_xml)


if __name__ == "__main__":
    unittest.main()
