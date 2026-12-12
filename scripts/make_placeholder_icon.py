"""Generate the synthetic FrameFlow icon without third-party imaging packages."""
from pathlib import Path
import struct
import zlib


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    size = 256
    # A solid muted violet placeholder matches the approved M1 shell palette.
    pixels = b"".join(b"\x00" + bytes((120, 104, 166, 255)) * size for _ in range(size))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    for target in (root / "packaging/icons/app-icon.png", root / "apps/desktop/src-tauri/icons/icon.png"):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png)


if __name__ == "__main__":
    main()
