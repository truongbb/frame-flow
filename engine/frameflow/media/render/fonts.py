"""Registry of the approved fonts shipped with the engine (path + SHA-256 manifest).

Fonts live in ``media/render/fonts/`` next to their licence (``OFL.txt``) and are
packaged in the wheel. Each entry pins the SHA-256 of the committed file so a
render can pin the exact bytes it used.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from frameflow.domain.hashing import sha256_file

FONTS_DIR = Path(__file__).parent / "fonts"
LICENSE_FILE_NAME = "OFL.txt"
DEFAULT_FONT_FAMILY = "Noto Sans"

# BLOCKED (font not yet committed): set this to the SHA-256 of the committed
# fonts/NotoSans-Regular.ttf (official notofonts release, SIL OFL 1.1). The
# all-zero placeholder never matches a real file, so verification fails loudly
# instead of trusting an unpinned font.
NOTO_SANS_REGULAR_SHA256 = "0" * 64


@dataclass(frozen=True)
class BundledFont:
    family: str
    file_name: str
    sha256: str


BUNDLED_FONTS: Mapping[str, BundledFont] = MappingProxyType(
    {
        DEFAULT_FONT_FAMILY: BundledFont(
            DEFAULT_FONT_FAMILY, "NotoSans-Regular.ttf", NOTO_SANS_REGULAR_SHA256
        ),
    }
)


def bundled_font_path(family: str) -> Path:
    """Path of a bundled family's file; KeyError for an unknown family."""
    return FONTS_DIR / BUNDLED_FONTS[family].file_name


def verify_bundled_font(family: str) -> Path:
    """The font path after checking presence, licence and pinned hash.

    KeyError for an unknown family, FileNotFoundError when the font or its licence
    is absent, ValueError when the bytes differ from the pinned SHA-256.
    """
    font = BUNDLED_FONTS[family]
    path = FONTS_DIR / font.file_name
    if not path.is_file():
        raise FileNotFoundError(f"Bundled font {font.file_name} is missing")
    if not (FONTS_DIR / LICENSE_FILE_NAME).is_file():
        raise FileNotFoundError(f"Licence for bundled font {font.file_name} is missing")
    if sha256_file(path) != font.sha256:
        raise ValueError(f"Bundled font {font.file_name} does not match its pinned hash")
    return path
