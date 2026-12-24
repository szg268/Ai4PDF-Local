"""Render a temporary Word copy with the local Windows desktop application."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import zipfile


_WORD_LOCK = threading.Lock()
_EXPORT = r"""
$ErrorActionPreference = 'Stop'
$word = $null
$doc = $null
$discard = 0
try {
    try { $word = New-Object -ComObject Word.Application }
    catch { exit 2 }
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $links = $word.Options.UpdateLinksAtOpen
    $word.Options.UpdateLinksAtOpen = $false
    $source = (Get-Item -LiteralPath $env:AI4PDF_WORD_SOURCE).FullName
    # Read-only, no conversion dialog, no recent-file entry or password prompt.
    $doc = $word.Documents.Open($source, $false, $true, $false, 'no-password')
    $doc.ExportAsFixedFormat($env:AI4PDF_WORD_PDF, 17)
} finally {
    if ($null -ne $word) {
        try {
            if ($null -ne $links) { $word.Options.UpdateLinksAtOpen = $links }
            if ($null -ne $doc) { $doc.Close([ref]$discard) }
        } finally { $word.Quit([ref]$discard) }
    }
}
"""


def _validate(content, suffix):
    if suffix == '.doc':
        if not content.startswith(bytes.fromhex('D0CF11E0A1B11AE1')):
            raise ValueError('无法识别旧版 Word 文档，请用 Word 另存为 DOCX 后导入。')
        return
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
            if not {'[Content_Types].xml', 'word/document.xml'} <= names:
                raise ValueError('文件不是有效的 DOCX 文档。')
            if any(name.lower().endswith('vbaproject.bin') for name in names):
                raise ValueError('请先另存为不含宏的 DOCX 文档。')
    except zipfile.BadZipFile:
        raise ValueError('DOCX 文件损坏或已加密，请先用 Word 打开并另存为无密码文档。') from None


def word_to_pdf(content, suffix):
    _validate(content, suffix)
    unavailable = '导入 Word 文档需要 Windows 桌面版 Microsoft Word，也可先另存为 PDF 再导入。'
    if os.name != 'nt':
        raise ValueError(unavailable)
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    with _WORD_LOCK, tempfile.TemporaryDirectory(prefix='ai4pdf-word-') as folder:
        source = Path(folder) / ('source' + suffix)
        output = Path(folder) / 'reading.pdf'
        source.write_bytes(content)
        try:
            result = subprocess.run(
                [str(shell), '-NoProfile', '-NonInteractive', '-Command', _EXPORT],
                env=dict(os.environ, AI4PDF_WORD_SOURCE=str(source), AI4PDF_WORD_PDF=str(output)),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=120,
            )
        except subprocess.TimeoutExpired:
            raise ValueError('Word 排版超时，请检查文档或另存为 PDF 后导入。') from None
        except OSError:
            raise ValueError(unavailable) from None
        if result.returncode == 2:
            raise ValueError(unavailable)
        if result.returncode or not output.is_file() or not output.stat().st_size:
            raise ValueError('Word 无法转换此文档，请确认文件未加密且可正常打开。')
        return output.read_bytes()
