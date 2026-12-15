# Third-Party Notices

## Upstream project

- **Teslajia/Ai4PDF v1.1.8** — GNU Affero General Public License v3 (`AGPL-3.0-only`), https://github.com/Teslajia/Ai4PDF.

## Python dependencies

The runtime dependencies are declared in `requirements.txt` and the optional desktop dependencies in `requirements-desktop.txt`.

- **Flask** — BSD-3-Clause.
- **PyMuPDF / MuPDF** — AGPL-3.0 / commercial dual license. Binary distributions under the AGPL-3.0 must include or provide the corresponding source archives as required by that license.
- **requests** — Apache-2.0.
- **Pillow** — MIT-CMU / HPND.
- **waitress** (optional desktop packaging dependency) — ZPL-2.1.
- **pystray** (optional desktop packaging dependency) — LGPL-3.0.

## JavaScript dependencies

JavaScript dependencies are declared in `package.json`.

- **pdfjs-dist** — Apache-2.0.
- **katex** — MIT.
- **marked** — MIT.
- **dompurify** — MPL-2.0 OR Apache-2.0.

## External runtime dependencies

These dependencies are not bundled in this repository. Users install and run them separately.

- **Ollama** — MIT.
- **translategemma:12b** — Google Gemma Terms of Use; install separately with `ollama pull translategemma:12b`.
