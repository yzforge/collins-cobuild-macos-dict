# collins-cobuild-macos-dict

> **非官方工具与商标/版权声明**
> - 本项目为独立开发的**非官方**开源格式转换与排版工具，与 **HarperCollins Publishers** 无任何关联、赞助、背书或授权关系。`Collins` 与 `COBUILD` 为 HarperCollins Publishers 的注册商标；`macOS`、`Xcode` 为 Apple Inc. 的注册商标。
> - 本仓库的 **MIT 许可证仅适用于本仓库内原创的 Python 代码与 CSS 样式表**，不授予任何第三方词典正文、例句、发音、插图、附页文档或编译成品（`.dictionary`）的使用或再分发许可。
> - 本仓库**不包含**任何词典数据、媒体资源、官方说明文档、Apple DDK 二进制文件或任何加密/解密算法——仅接受用户本地合法获取的**未加密明文导出**（`.jsonl` 或 `</>` 分隔的 `.txt`）与本地媒体目录。请勿将编译产物上传至 GitHub Releases 或公开分发。

面向 macOS 原生「词典」App（`Dictionary.app`）的词典 XML/HTML 清洗、索引图构建与原生化样式管线，可同时产出 **完整音图版** 与 **轻量文字版** `.dictionary`。

---

## 核心特性

- **纯明文输入、零解密代码**：仅读取未加密的标准 `.jsonl` 或 `</>` 分隔的 `.txt` 明文源文件与本地媒体目录，Python 唯一依赖为 `lxml`（BSD 许可，与 MIT 完全兼容）。
- **双版本一键构建**：同一套管线支持产出完整版（含本地音频与插图）与轻量文字版（零音图、紧凑体积），独立 `Bundle ID` 互不冲突。
- **零 XSL / 零 JS 纯静态烘焙**：
  - 语法搭配表（`grammarInfo`）转为原生 `<details open>` 零 JS 折叠卡片；
  - 发音使用紧凑原生 `<audio controls preload="none">`，兼容现代 macOS WebKit；
  - 自动清理依赖 JS 绘图的 Trends 折线图与空 VisualThesaurus 占位。
- **高可靠索引图与锚点修复**：
  - 显式隔离正文词表与 `@@@LINK=` 重定向表，防止双身份词头（如 `rose` / `slow` / `went` / `warm up`）互相覆盖导致跨词条错跳或重定向越界；
  - 将跨词条锚点规范化为 `x-dictionary:r:<entry_id>:<bundle_id>#xpointer(//*[@id='...'])`，并同步修复词条内目录锚点（`#part_*` / `#cobuild_*`）与语法表义项引用；
  - 完整保留 `form_inflected` 词形文本并补全 `<d:index>`。
- **贴近 macOS 原生视觉**：
  - 全部选择器严格收进 `.collinsbody`，杜绝污染「全部」合并视图 UI；
  - 原生系统字体与相对缩放（支持 `⌘+` / `⌘-`）、Apple 语义色 + 浅/深色双媒体查询（`prefers-dark-interface` & `prefers-color-scheme: dark`）；
  - 专属三指轻拍 / Force Touch 查词浮窗（`html.apple_client-panel`）精简排版；
  - 仅针对中文释义与中文例句纯文本节点做安全的标点与中英混排间距规范化，绝不触碰英文正文与 HTML 标签。
- **全量自动化审计**：每次构建输出 `audit_report.json`，核验词条数、索引数、锚点命中率与本地媒体缺漏数。

---

## 让 AI 帮你一键构建（推荐）

如果不熟悉终端命令，先自行准备好：
1. 你本地合法获取且已导出为**未加密明文**（`.jsonl` 或 `</>` 分隔 `.txt`）的词典源文件，放入 `data/entries.txt`（完整版另将本地 `mp3/`、`img/` 放入 `data/media/`）；
2. 从 Apple Developer 官方下载的 `Dictionary Development Kit`（位于 *Additional Tools for Xcode*）。

然后用 Claude Code、Cursor、Codex、Antigravity 等 AI 编程助手打开本仓库，**直接复制发送下面提示词**：

```text
请阅读仓库里的 README.md 和 AGENTS.md，帮我在当前 Mac 上完成本地词典的构建与安装：
1. 检查本机环境（macOS 版本、Apple Silicon 下的 Rosetta 2、Xcode Command Line Tools、Python >= 3.10）；
2. 创建 .venv 并执行 pip install -e .，跑通全部单元测试；
3. 检查我本地的 data/entries.txt（或 .jsonl）、data/media/ 以及 Apple Developer 官方 DDK 路径是否就位（如缺失请停下来提示我自行准备，不要从网上下载词典数据或第三方 DDK 镜像）；
4. 先用 --sample --compile 跑一次约 100 词的冒烟构建，确认 audit_report.json 无媒体缺漏与锚点异常后，再执行全量完整版与轻量文字版构建；
5. 全量构建通过后，用 cp -cR 安装到 ~/Library/Dictionaries/ 并重启「词典」App，最后告诉我如何在词典设置中启用并抽查验收。
```

> 仓库根目录已内置 [`AGENTS.md`](AGENTS.md)，主流 AI Agent 打开项目时会自动读取合规边界、构建命令与缓存刷新规则。

---

## 环境要求

- macOS（已在 **Apple Silicon + macOS 15.8.1** 验证通过）
- Apple Silicon 需安装 **Rosetta 2**（运行 Apple DDK 工具）：`softwareupdate --install-rosetta`
- **Xcode Command Line Tools**（提供 `xmllint`、`xsltproc`、`plutil`、`make`）：`xcode-select --install`
- **Apple Dictionary Development Kit（DDK）**：请登录 [Apple Developer Downloads](https://developer.apple.com/download/all/) 下载对应版本的 *Additional Tools for Xcode*，解压后通过 `--ddk "/path/to/Dictionary Development Kit"` 传入（或放至 `/Developer/Extras/Dictionary Development Kit` 由工具自动识别）
- Python `>= 3.10`

---

## 快速开始

### 1. 克隆项目并安装依赖

```sh
git clone https://github.com/yzforge/collins-cobuild-macos-dict.git
cd collins-cobuild-macos-dict

python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. 准备本地未加密输入数据

将你本地合法获取、未加密的明文词条文件放入 `data/`（`data/` 已写入 `.gitignore`）：

```text
data/
├── entries.txt          # 或 entries.jsonl（每行 {"key": "...", "html": "..."}）
└── media/               # 仅完整版需要
    ├── mp3/             # 或 COLmp3/
    └── img/             # 或 COLImg/
```

`.txt` 采用通用的 `</>` 分隔格式：

```text
abacus
<div class="collinsbody">...</div>
</>
```

**（可选）提取本地附页**：若你本地已有合法使用的旧版 `.dictionary`，可提取其中的 `front_back_matter.xml`（不提供也能正常构建）：

```sh
collins-macdict extract-front-matter \
  --from-dict /path/to/existing.dictionary \
  --out data/front_back_matter.xml
```

### 3. 先跑 ~100 词冒烟构建（推荐）

```sh
collins-macdict build \
  --input data/entries.txt \
  --media-dir data/media \
  --ddk "/path/to/Dictionary Development Kit" \
  --edition both \
  --sample \
  --compile
```

### 4. 全量构建完整版与轻量文字版

```sh
collins-macdict build \
  --input data/entries.txt \
  --media-dir data/media \
  --ddk "/path/to/Dictionary Development Kit" \
  --edition both \
  --compile
```

仅构建轻量文字版（不需要 `--media-dir`）：

```sh
collins-macdict build \
  --input data/entries.txt \
  --ddk "/path/to/Dictionary Development Kit" \
  --edition lite \
  --compile
```

构建完成后，成品位于 `dist/`，审计报告位于 `build/<DictName>/audit_report.json`。

---

## 本地安装与刷新缓存

```sh
cp -cR dist/CollinsCOBUILD_V230_Full.dictionary ~/Library/Dictionaries/
cp -cR dist/CollinsCOBUILD_V230_Lite.dictionary ~/Library/Dictionaries/
killall Dictionary 2>/dev/null; open -a Dictionary
```

打开「词典 → 设置（`⌘,`）」勾选启用即可。

> **提示**：修改样式或逻辑后若覆盖同 `Bundle ID` 词典，请递增 `--version`（例如 `--version 2.30.2`），强制 macOS `DictionaryServices` 刷新旧缓存。

---

## 常用 CLI 参数

```text
collins-macdict build
  --input PATH                未加密输入文件（.jsonl 或 </> 分隔 .txt）
  --media-dir PATH            本地媒体目录，含 mp3/ 与 img/（完整版必填）
  --ddk PATH                  Apple Developer 官方 Dictionary Development Kit 路径
  --edition full|lite|both    构建版本（默认 both）
  --sample                    仅构建 ~100 个覆盖边界场景的冒烟词条
  --compile                   调用 Apple DDK 编译 .dictionary
  --front-matter PATH         可选本地 Front/Back Matter XML 路径
  --css PATH                  可选自定义 CSS 覆盖内置 DefaultStyle.css
  --bundle-id-prefix PREFIX   自定义 CFBundleIdentifier 前缀（默认 io.github.yzforge.ccald.v230）
  --version VERSION           自定义 CFBundleShortVersionString
  --build-dir PATH            中间产物目录（默认 build/）
  --out-dir PATH              成品输出目录（默认 dist/）
```

---

## 运行单元测试

```sh
python -m unittest discover -s tests -v
```

---

## 致谢与参考

- 排版设计灵感与索引图思路致谢 [Placeless — 《柯林斯双解》for macOS](https://placeless.net/blog/macos-dictionaries)
- macOS 新版词典机制验证（CSS 作用域隔离、DDK `preserve_unused_ref_id_in_reference_index=1`）参考 [hinson/macdict-kit](https://github.com/hinson/macdict-kit)

## License

本仓库原创代码与样式表采用 [MIT License](LICENSE) 开源（不涵盖任何第三方词典内容或编译产物）。
