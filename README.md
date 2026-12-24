<div align="center">

<img src="static/favicon.svg" width="80" alt="Ai4PDF-Local logo">

# Ai4PDF-Local · 本地双栏论文阅读器

支持打开或拖入 PDF、DOCX 和 DOC。Word 文件由本机 Windows 桌面版 Microsoft Word 转成阅读用 PDF，保留原文件，沿用双栏翻译和批注功能。

[![License](https://img.shields.io/badge/License-AGPL--3.0--only-blue)](LICENSE)

**Ai4PDF-Local 1.1.8-local.1** 是 [Teslajia/Ai4PDF](https://github.com/Teslajia/Ai4PDF) `v1.1.8`（提交 `2fcb64f9d17df191cf338544d34c380d906c01d9`）的修改版，提供面向本地模型的双栏论文阅读与翻译工作流。

[本地阅读器手册](docs/LOCAL-READER.md) · [上游使用指南](docs/USAGE.zh-CN.md) · [第三方声明](THIRD_PARTY_NOTICES.md) · [更新记录](CHANGELOG.md) · [NOTICE](NOTICE)

</div>

## 相比上游的主要新增能力

- 在 8766 端口提供「左右对照」模式（`static/parallel.js`）：左侧原文、右侧段落译文，支持边读边翻与预取、独立滚动与点击定位、宽屏 55:45 可调分栏；其他端口保留原版界面。
- 通过 `local_model.py` 使用本地 `Ollama + translategemma:12b`，包含专用提示词和超长段落切分；仅通过本机回环地址通信，离线仍可阅读缓存，且无云端自动回退。
- 通过 `ref_filter.py` 修正 IEEE 页眉和首字下沉识别，并提供可按文档保存的参考文献过滤开关。
- 通过 `recovery.py` 以轻量 `.zh.json` 文件导出和恢复译文与阅读锚点。
- 提供 Windows 一键启停脚本：`start-local.cmd`、`start-local.ps1`、`stop-local.cmd`。

## 环境配置与快速开始

### 前置条件

- Windows 10/11 x64
- Python 3.11+，或 Anaconda / Miniconda
- Node.js 22+
- Chrome
- Ollama，并安装模型：

```powershell
ollama pull translategemma:12b
```

上游预编译安装包不包含本仓库的本地并行阅读器修改。

### 方案 A：Conda（推荐用于 `start-local.cmd`）

```powershell
conda env create -f environment.yml
conda activate ai4pdf-local
npm ci
```

### 方案 B：项目内 venv

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

### 启动与停止

双击 `start-local.cmd`，或运行：

```powershell
.\start-local.ps1
```

浏览器将打开 `http://127.0.0.1:8766/`。关闭网页不会停止服务；运行 `stop-local.cmd` 可停止阅读器，同时保留 Ollama。

## 运行测试

```powershell
pip install -r requirements-dev.txt
npm run check
node --check static/parallel.js
pytest tests -q
```

## 项目结构

| 路径 | 作用 |
| --- | --- |
| `app.py` | Flask 服务、文档接口与页面入口 |
| `local_model.py` | Ollama / TranslateGemma 本地翻译适配 |
| `recovery.py` | `.zh.json` 导出与恢复 |
| `ref_filter.py` | 页眉、首字下沉与参考文献过滤 |
| `layout.py` | 上游 PDF 布局分析 |
| `static/parallel.js`、`static/parallel.css` | 本地双栏阅读界面 |
| `docs/LOCAL-READER.md` | 本地版使用、恢复和维护说明 |
| `packaging/prepare_release.py` | 源码与许可材料打包 |

本项目保留上游的批注、手动版面调整、本地文档库、多语言界面、原文、双语对照和纯译文阅读能力。

## 开源协议与致谢

Ai4PDF-Local 使用 **[GNU AGPL-3.0-only](LICENSE)**。仓库保留上游版权与协议声明，详见 [NOTICE](NOTICE)；第三方组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

感谢 [Teslajia/Ai4PDF](https://github.com/Teslajia/Ai4PDF)、[PyMuPDF](https://github.com/pymupdf/PyMuPDF)、[PDF.js](https://github.com/mozilla/pdf.js)、[KaTeX](https://github.com/KaTeX/KaTeX)、[Ollama](https://ollama.com/) 与 [TranslateGemma](https://ai.google.dev/gemma/docs/translategemma)。
