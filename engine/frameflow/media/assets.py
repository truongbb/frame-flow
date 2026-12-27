"""Receive and validate user-imported watermark images and fonts."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

from frameflow.domain.types import new_id
from frameflow.errors import AssetInvalid

MAX_ASSET_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
CHUNK = 1024 * 1024
AssetKind = Literal["watermark", "font"]


@dataclass(frozen=True)
class ValidatedAsset:
    kind: AssetKind
    ext: str
    size_bytes: int
    sha256: str
    width: int | None
    height: int | None


def receive_upload(
    upload: BinaryIO, dest_dir: Path, *, max_bytes: int = MAX_ASSET_BYTES
) -> tuple[Path, int, str]:
    """Stream to a private temp file with a running hash; enforce the size cap."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / f".upload-{new_id()}"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    h = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while block := upload.read(CHUNK):
                size += len(block)
                if size > max_bytes:
                    raise AssetInvalid(f"File exceeds {max_bytes // (1024 * 1024)} MB")
                h.update(block)
                out.write(block)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp, size, h.hexdigest()


def _image_kind(head: bytes) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"
    return None


_EXT = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}


def _font_ext(head: bytes) -> str | None:
    if head[:4] in (b"\x00\x01\x00\x00", b"true"):
        return ".ttf"
    if head[:4] == b"OTTO":
        return ".otf"
    if head[:4] == b"ttcf":
        return ".ttc"
    return None


def validate_asset_file(kind: AssetKind, path: Path) -> ValidatedAsset:
    size = path.stat().st_size
    if size == 0:
        raise AssetInvalid("The file is empty")
    if size > MAX_ASSET_BYTES:
        raise AssetInvalid("File exceeds 20 MB")
    with path.open("rb") as f:
        head = f.read(16)
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            digest.update(block)
    if kind == "font":
        ext = _font_ext(head)
        if ext is None:
            raise AssetInvalid("Fonts must be TTF, OTF or TTC")
        return ValidatedAsset("font", ext, size, digest.hexdigest(), None, None)
    if kind != "watermark":
        raise AssetInvalid("Unknown asset kind")
    fmt = _image_kind(head)
    if fmt is None:
        raise AssetInvalid("Watermarks must be PNG, JPEG or WebP")
    from PIL import Image, UnidentifiedImageError

    try:
        # Image.open reads only the header; dimensions are checked before any decode.
        with Image.open(path) as img:
            width, height = img.size
            if img.format != fmt:
                raise AssetInvalid("The image content does not match its format")
            if width * height > MAX_IMAGE_PIXELS:
                raise AssetInvalid("Watermark images may be at most 40 megapixels")
            img.verify()
    except AssetInvalid:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise AssetInvalid("The image is damaged or not supported") from None
    return ValidatedAsset("watermark", _EXT[fmt], size, digest.hexdigest(), width, height)


def store_validated_upload(
    upload: BinaryIO, kind: AssetKind, dest_dir: Path, asset_id: str
) -> tuple[Path, ValidatedAsset]:
    tmp, _, _ = receive_upload(upload, dest_dir)
    try:
        validated = validate_asset_file(kind, tmp)
        dest = dest_dir / f"{asset_id}{validated.ext}"
        if dest.exists():
            raise AssetInvalid("Asset already exists")
        os.replace(tmp, dest)
        return dest, validated
    finally:
        tmp.unlink(missing_ok=True)
