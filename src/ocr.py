# -*- coding: utf-8 -*-
"""OCR Raven: текст из скан-PDF встроенными средствами Windows.

Windows 10/11 умеет всё сама: Windows.Data.Pdf рендерит страницы в картинки,
Windows.Media.Ocr распознаёт текст по установленным языковым пакетам. Ни
Tesseract, ни онлайн-сервисов; если OCR-движок в системе не поднят (редко:
нужен хотя бы один языковой пакет) — честно возвращаем None, а не падаем.

Используется при загрузке PDF в знания и в PDF-вложениях, когда pypdf не
извлёк текста (скан). Вызов PowerShell тяжёлый (~1-2 с + рендер), поэтому
поднимается только когда текстового слоя нет вовсе.
"""
import json
import logging
import os
import subprocess
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

log = logging.getLogger("raven.ocr")

MAX_PAGES = 5            # скан на 300 страниц — не задача знаний Raven
MIN_TEXT_PER_DOC = 200   # меньше символов от pypdf — считаем документ сканом
TIMEOUT_S = 300

# Await-обёртки для WinRT-async из PowerShell (стандартный приём), рендер
# страницы с апскейлом до 1700 px по ширине (для OCR), затем RecognizeAsync.
_PS = r"""
param($PdfPath, $MaxPages, $OutJson)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asOp = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtOp, $ResultType) {
    $t = $asOp.MakeGenericMethod($ResultType).Invoke($null, @($WinRtOp))
    $t.Wait(-1) | Out-Null
    $t.Result
}
$asAct = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and -not $_.IsGenericMethod -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function AwaitAction($WinRtAction) {
    $t = $asAct.Invoke($null, @($WinRtAction))
    $t.Wait(-1) | Out-Null
}
[Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime] | Out-Null

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($PdfPath)) ([Windows.Storage.StorageFile])
$pdf = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $ocr) {
    $ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage(
        [Windows.Globalization.Language]::new("ru"))
}
$result = @{ ocr = [bool]$ocr; pages = @() }
$count = $pdf.PageCount
if ($count -gt $MaxPages) { $count = $MaxPages }
for ($i = 0; $i -lt $count; $i++) {
    $page = $pdf.GetPage([uint32]$i)
    $ms = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $text = ""
    try {
        $opts = New-Object Windows.Data.Pdf.PdfPageRenderOptions
        $opts.DestinationWidth = [uint32]1700
        AwaitAction ($page.RenderToStreamAsync($ms, $opts))
        if ($ocr) {
            $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ms)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            if ($bmp.BitmapPixelFormat -ne [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8) {
                $bmp = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert(
                    $bmp,
                    [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
                    [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)
            }
            $res = Await ($ocr.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
            $text = $res.Text
        }
    } finally {
        $ms.Dispose()
        $page.Dispose()
    }
    $result.pages += ,@{ n = $i + 1; text = $text }
}
[IO.File]::WriteAllText($OutJson, ($result | ConvertTo-Json -Depth 4 -Compress),
                        [Text.Encoding]::UTF8)
"""


class WindowsOCR:
    """Пакетный распознаватель: PDF-файл → текст первых страниц (или None)."""

    def __init__(self, work_dir: Path):
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        # скрипт отдельным файлом: powershell -File корректно биндит param()
        self.script = self.work_dir / "_ocr_pdf.ps1"
        self.script.write_text(_PS, "utf-8-sig")

    def pdf_text_from_bytes(self, raw: bytes, max_pages: int = MAX_PAGES):
        """Как pdf_text, но вход — байты (вложение ещё не сохранено отдельно)."""
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=str(self.work_dir))
        tmp_path = Path(tmp)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            return self.pdf_text(tmp_path, max_pages=max_pages)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def pdf_text(self, pdf_path: Path, max_pages: int = MAX_PAGES):
        """
        Текст скан-PDF (строки страниц через пустую строку) или None, если
        OCR недоступен/ничего не распознал. Все сбои — в лог, наружу None.
        """
        out = self.work_dir / f"ocr_{os.getpid()}_{int(time.time())}.json"
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(self.script),
                 "-PdfPath", str(pdf_path),
                 "-MaxPages", str(int(max_pages)),
                 "-OutJson", str(out)],
                capture_output=True, timeout=TIMEOUT_S,
                creationflags=CREATE_NO_WINDOW)
            if not out.exists():
                err = (proc.stderr or b"").decode("utf-8", "replace")[-300:]
                log.warning("OCR-скрипт не отчитался: %s", err)
                return None
            data = json.loads(out.read_text(encoding="utf-8-sig"))
        except Exception as e:
            log.warning("OCR не удался: %s", e)
            return None
        finally:
            try:
                out.unlink(missing_ok=True)
            except OSError:
                pass
        if not data.get("ocr"):
            log.info("OCR-движок Windows недоступен (нет языковых пакетов)")
            return None
        pages = [p for p in (data.get("pages") or []) if p.get("text")]
        if not pages:
            return None
        return "\n\n".join(f"[стр. {p['n']}]\n{p['text']}" for p in pages).strip()
