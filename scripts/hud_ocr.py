"""Reusable HUD OCR helper for comparing in-game Canvas balance/win/bet against API values."""

from decimal import Decimal
import json
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageOps


MONEY_RE = re.compile(r'[-+]?\d[\d,]*(?:\.\d{1,4})?')


def parse_money_text(text):
    """Extract the first decimal monetary value from OCR text."""
    if not text:
        return None
    cleaned = text.replace('O', '0').replace('o', '0').replace(' ', '')
    # Handle OCR misreading thousands comma as dot (e.g. "$1.999.50" -> "1999.50")
    cleaned = re.sub(r'(\d+)\.(\d{3})\.(\d{1,2})', r'\1\2.\3', cleaned)
    match = MONEY_RE.search(cleaned)
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(',', ''))
    except Exception:
        return None


def _run_winrt_ocr_batch(image_paths):
    """Run Windows built-in Windows.Media.Ocr on a list of PNG paths in one PowerShell call."""
    if not image_paths:
        return {}
    import base64
    import os
    abs_paths = [str(Path(p).resolve()) for p in image_paths]
    ps_script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'WinRT OcrEngine unavailable' }
$paths = $env:OCR_PATHS | ConvertFrom-Json
$out = @{}
foreach ($p in $paths) {
    $fs = [System.IO.File]::OpenRead($p)
    try {
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        if ($bmp.BitmapPixelFormat -ne [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8) {
            $bmp = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bmp, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)
        }
        $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        $out[$p] = $res.Text
    } finally {
        $fs.Dispose()
    }
}
$out | ConvertTo-Json -Compress
"""
    encoded = base64.b64encode(ps_script.encode('utf-16-le')).decode('ascii')
    env = dict(os.environ, OCR_PATHS=json.dumps(abs_paths))
    proc = subprocess.run(
        ['powershell', '-NoProfile', '-EncodedCommand', encoded],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        env=env,
        timeout=25,
    )
    if proc.returncode != 0 or not (proc.stdout or '').strip():
        return {}
    try:
        return json.loads(proc.stdout.strip())
    except Exception:
        return {}


def extract_hud_values(screenshot_path, hud_regions, iframe_box=None):
    """Crop HUD regions from a screenshot and return parsed Decimal values + raw OCR text.

    `hud_regions` maps field names (e.g. 'balance', 'win', 'bet') to `{rx, ry, rw, rh}`
    normalized to `iframe_box` (or full image if `iframe_box` is None).
    """
    if not hud_regions or not Path(screenshot_path).exists():
        return {}

    img = Image.open(screenshot_path)
    img_w, img_h = img.size
    bx = float(iframe_box['x']) if iframe_box else 0.0
    by = float(iframe_box['y']) if iframe_box else 0.0
    bw = float(iframe_box['width']) if iframe_box else float(img_w)
    bh = float(iframe_box['height']) if iframe_box else float(img_h)

    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        crop_paths = {}
        for field, reg in hud_regions.items():
            if not isinstance(reg, dict):
                continue
            left = max(0, int(bx + bw * float(reg['rx'])))
            top = max(0, int(by + bh * float(reg['ry'])))
            right = min(img_w, int(left + bw * float(reg['rw'])))
            bottom = min(img_h, int(top + bh * float(reg['rh'])))
            if right <= left or bottom <= top:
                continue
            crop = img.crop((left, top, right, bottom)).convert('L')
            # Invert light-on-dark HUD text, upscale 3x, threshold, and add white margin for WinRT OCR
            crop = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.BICUBIC)
            crop = ImageOps.autocontrast(crop)
            # If mean brightness < 128 (dark box with light digits), invert so text is dark-on-light
            if sum(crop.getdata()) / (crop.width * crop.height) < 128:
                crop = ImageOps.invert(crop)
            crop = ImageOps.expand(crop, border=24, fill=255).convert('RGB')
            out_p = Path(tmp) / f'{field}.png'
            crop.save(out_p)
            crop_paths[field] = out_p

        ocr_raw = _run_winrt_ocr_batch(list(crop_paths.values()))
        for field, out_p in crop_paths.items():
            raw_text = (ocr_raw.get(str(out_p)) or '').strip()
            results[field] = {
                'raw_text': raw_text,
                'value': str(parse_money_text(raw_text)) if parse_money_text(raw_text) is not None else None,
            }
    return results


def ocr_all_lines(screenshot_path, iframe_box=None, white_text_mask=False):
    """Run WinRT OCR on a screenshot (cropped to iframe_box if given) and return list of {text, cx, cy}."""
    import base64
    import os

    src_path = Path(screenshot_path).resolve()
    if not src_path.exists():
        return []

    offset_x, offset_y = 0.0, 0.0
    tmp_ctx = None
    if iframe_box or white_text_mask:
        tmp_ctx = tempfile.TemporaryDirectory()
        img = Image.open(src_path)
        if iframe_box:
            bx = max(0, int(iframe_box['x']))
            by = max(0, int(iframe_box['y']))
            bw = min(img.width - bx, int(iframe_box['width']))
            bh = min(img.height - by, int(iframe_box['height']))
            img = img.crop((bx, by, bx + bw, by + bh))
            offset_x, offset_y = float(bx), float(by)
        if white_text_mask:
            import cv2
            import numpy as np
            arr = cv2.cvtColor(np.array(img.convert('RGB')), cv2.COLOR_RGB2HSV)
            mask = cv2.inRange(arr, (0, 0, 200), (180, 70, 255))
            img = Image.fromarray(cv2.bitwise_not(mask)).convert('RGB')
        crop_path = Path(tmp_ctx.name) / 'ocr_full.png'
        img.save(crop_path)
        img_path = str(crop_path)
    else:
        img_path = str(src_path)

    ps_script = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'WinRT OcrEngine unavailable' }
$fs = [System.IO.File]::OpenRead($env:OCR_IMG)
try {
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    if ($bmp.BitmapPixelFormat -ne [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8) {
        $bmp = [Windows.Graphics.Imaging.SoftwareBitmap]::Convert($bmp, [Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)
    }
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $lines = @()
    foreach ($line in $res.Lines) {
        $words = $line.Words
        if ($words.Count -eq 0) { continue }
        $minX = ($words | ForEach-Object { $_.BoundingRect.X } | Measure-Object -Minimum).Minimum
        $minY = ($words | ForEach-Object { $_.BoundingRect.Y } | Measure-Object -Minimum).Minimum
        $maxX = ($words | ForEach-Object { $_.BoundingRect.X + $_.BoundingRect.Width } | Measure-Object -Maximum).Maximum
        $maxY = ($words | ForEach-Object { $_.BoundingRect.Y + $_.BoundingRect.Height } | Measure-Object -Maximum).Maximum
        $lines += @{
            text = $line.Text
            cx = [math]::Round(($minX + $maxX) / 2, 1)
            cy = [math]::Round(($minY + $maxY) / 2, 1)
        }
    }
    $lines | ConvertTo-Json -Compress
} finally {
    $fs.Dispose()
}
"""
    encoded = base64.b64encode(ps_script.encode('utf-16-le')).decode('ascii')
    try:
        proc = subprocess.run(
            ['powershell', '-NoProfile', '-EncodedCommand', encoded],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=dict(os.environ, OCR_IMG=img_path),
            timeout=25,
        )
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()
    if proc.returncode != 0 or not (proc.stdout or '').strip():
        return []
    try:
        parsed = json.loads(proc.stdout.strip())
    except Exception:
        return []
    lines = parsed if isinstance(parsed, list) else [parsed]
    for l in lines:
        l['cx'] = offset_x + float(l['cx'])
        l['cy'] = offset_y + float(l['cy'])
    return lines


def find_ocr_button(screenshot_path, target_phrases=None, iframe_box=None):
    """Find center (x, y) of matching button text via WinRT OCR (raw pass + white-text mask pass)."""
    if target_phrases is None:
        target_phrases = [
            'RELAUNCH THE GAME',
            'RELAUNCH',
            'RECONNECT',
            'TRY AGAIN',
            'CLICK TO START',
            'TO START',
            'BACK TO GAME',
            'CONTINUE',
            'COLLECT',
            'START',
            'SKIP',
            'OK',
        ]

    for white_mask in (False, True):
        lines = ocr_all_lines(screenshot_path, iframe_box=iframe_box, white_text_mask=white_mask)
        for phrase in target_phrases:
            p_upper = phrase.upper()
            pattern = re.compile(r'\b' + re.escape(p_upper) + r'\b')
            for line in lines:
                text_u = (line.get('text') or '').strip().upper()
                if len(text_u) <= len(p_upper) + 10 and pattern.search(text_u):
                    return {
                        'phrase': phrase,
                        'text': line.get('text'),
                        'x': float(line['cx']),
                        'y': float(line['cy']),
                    }
    return None
