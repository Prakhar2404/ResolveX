import os
import re
import subprocess
import sys
import tempfile
from PIL import Image
import zxingcpp

_OCR_PS = r"""
param([string]$imgPath)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($t, $type) { $m = $asTaskGeneric.MakeGenericMethod($type); $nt = $m.Invoke($null, @($t)); $nt.Wait(-1) | Out-Null; $nt.Result }
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.Streams.DataWriter, Windows.Storage.Streams, ContentType = WindowsRuntime] | Out-Null
$bytes = [System.IO.File]::ReadAllBytes($imgPath)
$ms = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
$w = New-Object Windows.Storage.Streams.DataWriter($ms)
$w.WriteBytes($bytes)
$null = Await ($w.StoreAsync()) ([System.UInt32])
$ms.Seek(0)
$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ms)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $eng) { exit 0 }
$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
foreach ($l in $res.Lines) { Write-Output $l.Text }
"""

_DEPT_MAP = {
    "CS": "B.Tech CS", "CSE": "B.Tech CSE", "IT": "B.Tech IT",
    "ECE": "B.Tech ECE", "EE": "B.Tech EE", "ME": "B.Tech ME", "CE": "B.Tech CE",
}
_SKIP_WORDS = {
    "APPROVED", "AICTE", "AFFILIATED", "AKTU", "LUCKNOW", "INSTITUTE",
    "TECHNOLOGY", "KRISHNA", "BUS", "COLLEGE", "UNIVERSITY", "STUDENT",
    "IDENTITY", "CARD", "ID", "FATHER", "MOTHER", "DATE", "BIRTH", "AUTH", "SIGNATOR",
}


def run_windows_ocr(image_path: str) -> str:
    """Run Windows WinRT OCR on image_path via an in-memory stream (Windows only)."""
    if sys.platform != "win32":
        return ""
    ps_file = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".ps1", delete=False, encoding="utf-8") as tf:
            tf.write(_OCR_PS)
            ps_file = tf.name
        return subprocess.check_output(
            ["powershell", "-ExecutionPolicy", "Bypass", "-File", ps_file, os.path.abspath(image_path)],
            stderr=subprocess.STDOUT, text=True, timeout=15
        ).strip()
    except Exception as e:
        print("OCR execution error:", e)
        return ""
    finally:
        if ps_file and os.path.exists(ps_file):
            try:
                os.remove(ps_file)
            except OSError:
                pass


def _decode_barcode(img: Image.Image) -> str:
    """Attempt barcode extraction across original, upscaled, and rotated orientations."""
    hits = zxingcpp.read_barcodes(img)
    if not hits:
        w, h = img.size
        hits = zxingcpp.read_barcodes(img.convert("L").resize((w * 2, h * 2), Image.Resampling.LANCZOS))
    if not hits:
        for angle in (90, 270, 180):
            hits = zxingcpp.read_barcodes(img.rotate(angle, expand=True))
            if hits:
                break
    return hits[0].text.strip() if hits else ""


def parse_student_id_card(image_path: str) -> dict:
    """Decode barcode and OCR student metadata from an uploaded ID card image."""
    result = {
        "success": False, "barcode_number": "", "full_name": "",
        "course": "", "year": "", "contact_number": "", "raw_text": "", "error": ""
    }
    if not os.path.exists(image_path):
        result["error"] = "Image file not found."
        return result

    try:
        with Image.open(image_path) as img:
            result["barcode_number"] = _decode_barcode(img)
            w, h = img.size
            if w < 1400:
                tmp_2x = f"{image_path}_2x.jpg"
                try:
                    img.convert("RGB").resize((w * 2, h * 2), Image.Resampling.LANCZOS).save(tmp_2x)
                    raw_text = run_windows_ocr(tmp_2x)
                finally:
                    if os.path.exists(tmp_2x):
                        os.remove(tmp_2x)
            else:
                raw_text = run_windows_ocr(image_path)
    except Exception as e:
        result["error"] = f"Invalid or unreadable image file: {e}"
        return result

    if not raw_text:
        raw_text = run_windows_ocr(image_path)
    result["raw_text"] = raw_text
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    # Extract phone numbers (preferring line mentioning Student)
    student_phone, all_phones = "", []
    for i, line in enumerate(lines):
        matches = re.findall(r"(?:\+91[\s\-]?)?([6-9]\d{9})\b", line.replace(" ", ""))
        if not matches:
            raw_m = re.findall(r"(?:\+91[\s\-]?)?([6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4})", line)
            matches = [re.sub(r"\D", "", m)[-10:] for m in raw_m]
        if matches:
            ctx = f"{lines[i - 1] if i > 0 else ''} {line}".lower()
            if "student" in ctx:
                student_phone = matches[0]
            all_phones.extend(matches)
    result["contact_number"] = student_phone or (all_phones[1] if len(all_phones) >= 2 else (all_phones[0] if all_phones else ""))

    # Extract course & batch
    for line in lines:
        m = re.search(r"\b(CS|CSE|IT|ECE|EE|ME|CE|BCA|MCA|BBA|MBA|B\.?TECH|M\.?TECH)[\s\-]*(20\d{2})[\s\-]*(\d{2})?", line, re.I)
        if m:
            dept = m.group(1).upper()
            result["course"] = _DEPT_MAP.get(dept, dept)
            result["year"] = f"{m.group(2)}-{m.group(3)[:2]}" if m.group(3) else m.group(2)
            break

    # Extract full name
    for idx, line in enumerate(lines):
        words = re.sub(r"[^A-Za-z\s]", "", line).strip().split()
        if 2 <= len(words) <= 4 and all(len(w) >= 2 for w in words) and not ({w.upper() for w in words} & _SKIP_WORDS):
            nxt = lines[idx + 1].lower() if idx + 1 < len(lines) else ""
            if line.isupper() or "father" in nxt or re.search(r"20\d{2}", nxt):
                result["full_name"] = " ".join(w.capitalize() for w in words)
                break

    if not result["barcode_number"]:
        m_id = re.search(r"\b(2[0-9][A-Z]{2,4}\d{2,4})\b", raw_text.replace(" ", "").upper())
        if m_id:
            result["barcode_number"] = m_id.group(1)

    if result["barcode_number"]:
        result["success"] = True
    else:
        result["error"] = "Could not detect a clear barcode on this ID card. Please upload a sharper photo showing the entire barcode."
    return result
