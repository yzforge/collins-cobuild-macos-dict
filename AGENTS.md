# AGENTS.md

Operational guide for AI coding agents working in `collins-cobuild-macos-dict`.

## Scope & Compliance Guardrails (Must Follow)

- **Unofficial tool**: Independent open-source format converter & stylesheet pipeline; unaffiliated with HarperCollins Publishers or Apple Inc.
- **No copyrighted data or downloads**: Never download copyrighted dictionary files, media, or prebuilt `.dictionary` bundles from the internet on the user's behalf, and never download Apple DDK from unauthorized third-party mirrors.
- **Unencrypted input only**: This repository intentionally contains **no decryption / circumvention code**. Users must supply authorized, unencrypted plain-text exports (`.jsonl` or `</>` delimited `.txt`), an optional local `--media-dir`, and their own official Apple DDK path (from Apple Developer *Additional Tools for Xcode*).
- **Never commit or publish**: `*.mdx`, `*.mdd`, `*.dictionary/`, `data/`, `build/`, `dist/`, `tools/`, `colcobuildstyle*.css`, or `front_back_matter.xml`. Never upload compiled `.dictionary` bundles to GitHub Releases.

## Standard Workflow for Local Build

1. **Preflight checks (macOS)**:
   - Verify `sw_vers`, `python3 --version` (`>= 3.10`), `xmllint`, `xsltproc`, `plutil`, `make`.
   - On Apple Silicon (`uname -m == arm64`), verify Rosetta 2 works via `arch -x86_64 uname -m`.
2. **Environment setup & unit tests**:
   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -e .
   .venv/bin/python -m unittest discover -s tests -v
   ```
3. **Verify user-supplied local inputs**:
   - Unencrypted input file: `data/entries.txt` or `data/entries.jsonl`
   - Local media directory (full edition only): `data/media/` containing `mp3/` and `img/`
   - Official Apple DDK directory (via `--ddk "/path/to/Dictionary Development Kit"` or `/Developer/Extras/Dictionary Development Kit`)
   - If any of these are missing, stop and ask the user to supply their local paths.
4. **Smoke build (~100 curated entries)**:
   ```sh
   .venv/bin/collins-macdict build \
     --input data/entries.txt \
     --media-dir data/media \
     --ddk "/path/to/Dictionary Development Kit" \
     --edition both --sample --compile
   ```
   Check `build/CollinsCOBUILD_V230_Smoke_Full/audit_report.json`: confirm `media_audit.missing_in_media_dir == 0` and `missing_anchors_samples == []`.
5. **Full build**:
   ```sh
   .venv/bin/collins-macdict build \
     --input data/entries.txt \
     --media-dir data/media \
     --ddk "/path/to/Dictionary Development Kit" \
     --edition both --compile
   ```
6. **Local install & restart Dictionary.app**:
   ```sh
   cp -cR dist/CollinsCOBUILD_V230_Full.dictionary ~/Library/Dictionaries/
   cp -cR dist/CollinsCOBUILD_V230_Lite.dictionary ~/Library/Dictionaries/
   killall Dictionary 2>/dev/null || true
   open -a Dictionary
   ```

## Engineering Invariants

- **DDK flags**: compile with `-v 10.11` and `preserve_unused_ref_id_in_reference_index=1`.
- **Cache busting**: increment `--version` whenever rebuilding with the same `CFBundleIdentifier`.
- **Dual-identity headwords (`graph.py`)**: content entries always win cross-reference resolution over `@@@LINK=` redirects, and redirect chains stop at the first content entry.
- **CSS scoping (`src/collins_macdict/assets/DefaultStyle.css`)**: keep all rules scoped under `.collinsbody` (or `h1.entry-title`) so macOS Dictionary's "All" combined view is never polluted. Keep both `prefers-dark-interface` and `prefers-color-scheme: dark`, plus `html.apple_client-panel` rules.
- **Zero JS / Zero XSL**: output pure static XHTML (`<details open>`, `<audio controls preload="none">`).
