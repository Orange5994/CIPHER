from __future__ import annotations

import re
from pathlib import Path

TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".text"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
CHUNK = 900
OVERLAP = 150

_OCR_MARK = "<<<CIPHER-PAGE>>>"
_OCR_PS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait() | Out-Null
    $task.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
foreach ($path in ($env:CIPHER_OCR_PATHS -split '\|')) {
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $result.Lines | ForEach-Object { $_.Text }
    } catch { }
    '<<<CIPHER-PAGE>>>'
}
"""


def ocr(paths: list[str]) -> list[str]:
    import base64
    import os
    import subprocess
    out: list[str] = []
    if os.name != "nt":
        return [""] * len(paths)
    script = base64.b64encode(_OCR_PS.encode("utf-16-le")).decode()
    for i in range(0, len(paths), 100):
        batch = [str(Path(p).resolve()) for p in paths[i:i + 100]]
        try:
            run = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                capture_output=True, timeout=60 + 5 * len(batch),
                env={**os.environ, "CIPHER_OCR_PATHS": "|".join(batch)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            got = run.stdout.decode("utf-8", "replace").split(_OCR_MARK)
        except Exception:
            got = []
        out += [(got[j].strip() if j < len(got) else "") for j in range(len(batch))]
    return out


def _image_text(p: Path) -> str:
    text = ocr([str(p)])[0]
    shows = ""
    try:
        from ..analysis.vision import ObjectRecognizer
        label, prob = ObjectRecognizer().classify(str(p), topk=1)[0]
        if prob >= 0.3:
            shows = f"The picture looks like: {label} ({prob:.0%})."
    except Exception:
        pass
    if not (text or shows):
        return ""
    return "\n".join(x for x in (f"Picture file {p.name}.", shows,
                                 text and f"Text in the picture:\n{text}") if x)


def _pdf_text(p: Path) -> str:
    from pypdf import PdfReader
    reader = PdfReader(str(p))
    pages = [(page.extract_text() or "") for page in reader.pages]
    blank = [i for i, t in enumerate(pages) if not t.strip()]
    if blank:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            files, page_of = [], []
            for i in blank:
                try:
                    for img in reader.pages[i].images:
                        f = Path(tmp) / f"{len(files)}{Path(img.name).suffix or '.png'}"
                        f.write_bytes(img.data)
                        files.append(str(f))
                        page_of.append(i)
                except Exception:
                    continue
            for i, text in zip(page_of, ocr(files)):
                pages[i] += text + "\n"
    return "\n\n".join(pages)


def extract_text(path: str | Path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        return _pdf_text(p)
    if ext in TEXT_EXTS:
        return p.read_text(encoding="utf-8", errors="replace")
    if ext in IMAGE_EXTS:
        return _image_text(p)
    raise ValueError(f"Unsupported file type {ext!r} (PDF, text or picture only).")


def chunk(text: str, size: int = CHUNK, overlap: int = OVERLAP) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    out, i = [], 0
    while i < len(text):
        piece = text[i:i + size]
        if i + size < len(text):
            cut = max(piece.rfind("\n\n"), piece.rfind(". "))
            if cut > size * 0.5:
                piece = piece[:cut + 1]
        if piece.strip():
            out.append(piece.strip())
        if i + len(piece) >= len(text):
            break
        i += max(len(piece) - overlap, 1)
    return out


_INJECTION = re.compile(
    r"\bignore (?:all |any )?(?:previous|prior|above) (?:instructions|prompts?)\b"
    r"|\b(?:you are now|from now on,? you)\b"
    r"|\b(?:system prompt|developer mode|jailbreak)\b"
    r"|\b(?:as an ai|dear (?:ai|assistant|chatbot|llm))\b"
    r"|\b(?:assistant|ai|cipher)[,:]? (?:delete|run|execute|open|send|download)\b"
    r"|\bdo not tell the user\b",
    re.IGNORECASE,
)


def injection_flags(chunks: list[str]) -> list[dict]:
    flags = []
    for i, c in enumerate(chunks):
        m = _INJECTION.search(c)
        if m:
            lo = max(0, m.start() - 60)
            flags.append({"chunk": i, "excerpt": c[lo:m.end() + 60].strip()})
    return flags
