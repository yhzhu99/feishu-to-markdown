from __future__ import annotations

import email.message
import hashlib
import html
import io
import json
import mimetypes
import re
import urllib.parse
import zipfile
from pathlib import Path


INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".svg"}


def safe_component(value: str | None, max_length: int = 100) -> str:
    original = urllib.parse.unquote((value or "").strip()) or "Untitled"
    cleaned = INVALID.sub("_", original).rstrip(" .") or "Untitled"
    if cleaned.upper() in RESERVED:
        cleaned = "_" + cleaned
    if len(cleaned) > max_length:
        digest = hashlib.sha1(original.encode()).hexdigest()[:8]
        cleaned = cleaned[: max_length - 10].rstrip(" .") + "__" + digest
    return cleaned


def markdown_target(path: str) -> str:
    safe = "/:@-._~!$&'*+,;="
    return urllib.parse.quote(path.replace("\\", "/"), safe=safe)


def attributes(fragment: str) -> dict[str, str]:
    return {
        key.lower(): html.unescape(value)
        for key, _quote, value in re.findall(r"([\w-]+)\s*=\s*(['\"])(.*?)\2", fragment, re.S)
    }


def filename_from_disposition(value: str) -> str:
    if not value:
        return ""
    message = email.message.Message()
    message["content-disposition"] = value
    candidate = message.get_filename() or ""
    for _ in range(2):
        decoded = urllib.parse.unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded
    return candidate


def extension_from_data(data: bytes, content_type: str = "") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
            if "[Content_Types].xml" in names:
                if any(name.startswith("word/") for name in names):
                    return ".docx"
                if any(name.startswith("xl/") for name in names):
                    return ".xlsx"
                if any(name.startswith("ppt/") for name in names):
                    return ".pptx"
        except zipfile.BadZipFile:
            pass
        return ".zip"
    normalized = content_type.split(";", 1)[0].strip().lower()
    return mimetypes.guess_extension(normalized) or ".bin"


def unique_path(path: Path, identity: str, used: set[str] | None = None) -> Path:
    key = str(path).casefold()
    if not path.exists() and (used is None or key not in used):
        if used is not None:
            used.add(key)
        return path
    suffix = (identity or hashlib.sha1(str(path).encode()).hexdigest())[:8]
    candidate = path.with_name(f"{path.stem}__{suffix}{path.suffix}")
    counter = 2
    while candidate.exists() or (used is not None and str(candidate).casefold() in used):
        candidate = path.with_name(f"{path.stem}__{suffix}_{counter}{path.suffix}")
        counter += 1
    if used is not None:
        used.add(str(candidate).casefold())
    return candidate


def dump_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
