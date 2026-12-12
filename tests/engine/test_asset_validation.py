import io

import pytest
from conftest import png_bytes
from frameflow.errors import AssetInvalid, ErrorCode
from frameflow.media.assets import (
    MAX_ASSET_BYTES,
    receive_upload,
    store_validated_upload,
    validate_asset_file,
)
from PIL import Image


@pytest.mark.parametrize(
    "fmt,ext,mode", [("PNG", ".png", "RGBA"), ("JPEG", ".jpg", "RGB"), ("WEBP", ".webp", "RGBA")]
)
def test_watermark_accepts_png_jpeg_webp(tmp_path, fmt, ext, mode):
    p = tmp_path / "w"
    p.write_bytes(png_bytes((7, 5), fmt, mode))
    v = validate_asset_file("watermark", p)
    assert v.ext == ext and (v.width, v.height) == (7, 5) and v.size_bytes == p.stat().st_size


@pytest.mark.parametrize(
    "content",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"<!doctype html><html></html>",
        b"GIF89a....",
        b"plain text",
    ],
)
def test_watermark_rejects_svg_html_gif_and_text(tmp_path, content):
    p = tmp_path / "w"
    p.write_bytes(content)
    with pytest.raises(AssetInvalid) as e:
        validate_asset_file("watermark", p)
    assert e.value.code == ErrorCode.ASSET_INVALID and "file" in e.value.field_errors


def test_watermark_over_40_megapixels_rejected_without_full_decode(tmp_path, monkeypatch):
    Image.new("1", (8000, 6000)).save(tmp_path / "big.png")
    monkeypatch.setattr(Image.Image, "load", lambda self: pytest.fail("decoded"))
    with pytest.raises(AssetInvalid, match="40 megapixels"):
        validate_asset_file("watermark", tmp_path / "big.png")


def test_truncated_png_rejected(tmp_path):
    data = png_bytes((64, 64))
    p = tmp_path / "t.png"
    p.write_bytes(data[: len(data) // 2])
    with pytest.raises(AssetInvalid):
        validate_asset_file("watermark", p)


def test_png_magic_with_jpeg_content_rejected(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + png_bytes((4, 4), "JPEG", "RGB"))
    with pytest.raises(AssetInvalid):
        validate_asset_file("watermark", p)


def test_upload_over_20_mb_rejected_and_temp_removed(tmp_path):
    with pytest.raises(AssetInvalid):
        receive_upload(io.BytesIO(b"\0" * (MAX_ASSET_BYTES + 1)), tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "magic,ext",
    [(b"\x00\x01\x00\x00", ".ttf"), (b"true", ".ttf"), (b"OTTO", ".otf"), (b"ttcf", ".ttc")],
)
def test_font_magic_accepted(tmp_path, magic, ext):
    p = tmp_path / "f"
    p.write_bytes(magic + b"\0" * 32)
    assert validate_asset_file("font", p).ext == ext


@pytest.mark.parametrize("content", [b"wOFF" + b"\0" * 20, b"wOF2" + b"\0" * 20, b"hello font"])
def test_font_rejects_woff_and_text(tmp_path, content):
    p = tmp_path / "f"
    p.write_bytes(content)
    with pytest.raises(AssetInvalid):
        validate_asset_file("font", p)


def test_store_validated_upload_names_by_id_and_cleans_temp_on_failure(tmp_path):
    dest, v = store_validated_upload(io.BytesIO(png_bytes()), "watermark", tmp_path, "abc")
    assert dest == tmp_path / "abc.png" and dest.read_bytes() == png_bytes() and v.ext == ".png"
    with pytest.raises(AssetInvalid):
        store_validated_upload(io.BytesIO(b"<svg/>"), "watermark", tmp_path, "def")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["abc.png"]
