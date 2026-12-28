"""Registry of the approved fonts shipped with the engine (path + SHA-256 manifest).

Fonts live in ``media/render/fonts/`` next to their licence (``OFL.txt``) and are
packaged in the wheel. Each entry pins the SHA-256 of the committed file so a
render can pin the exact bytes it used.

One family ships in several weights, one static file per weight. libass finds a face by
the family, full or PostScript name in its name table, and only the regular and bold faces
answer to the family name itself ("Noto Sans"): the style ``Bold`` field takes no numeric
weight (anything but 0 means 700), so every other weight is addressed by its face's full
name (``BundledFont.ass_name``, "Noto Sans Medium").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from frameflow.domain.hashing import sha256_file

FONTS_DIR = Path(__file__).parent / "fonts"
LICENSE_FILE_NAME = "OFL.txt"
DEFAULT_FONT_FAMILY = "Noto Sans"
REGULAR_WEIGHT = 400

# fonts/NotoSans-<Weight>.ttf: hinted TTFs from the official notofonts release
# NotoSans-v2.015 (https://github.com/notofonts/latin-greek-cyrillic/releases/tag/NotoSans-v2.015,
# archive NotoSans-v2.015.zip sha256 0c34df072a3fa7efbb7cbf34950e1f971a4447cffe365d3a359e2d4089b958f5,
# members NotoSans/hinted/ttf/NotoSans-<Weight>.ttf), SIL OFL 1.1 (fonts/OFL.txt from the same archive).
NOTO_SANS_REGULAR_SHA256 = "478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823"


@dataclass(frozen=True)
class BundledFont:
    """One face: ``weight`` is its OS/2 weight class, ``ass_name`` the name libass finds it by
    (the family itself for a face with no other name, e.g. the regular one)."""

    family: str
    file_name: str
    sha256: str
    weight: int = REGULAR_WEIGHT
    ass_name: str = ""

    def __post_init__(self) -> None:
        if not self.ass_name:
            object.__setattr__(self, "ass_name", self.family)


def _noto(weight: int, style: str, sha256: str) -> BundledFont:
    family = DEFAULT_FONT_FAMILY
    return BundledFont(
        family,
        f"NotoSans-{style}.ttf",
        sha256,
        weight,
        family if weight == REGULAR_WEIGHT else f"{family} {style}",
    )


# Ordered by weight; the regular face (the default, also used by watermark text) is the one at 400.
BUNDLED_FONTS: Sequence[BundledFont] = (
    _noto(100, "Thin", "ebcc5796482176cca93418db799297554fa9f739489e81fb707990d9300841cb"),
    _noto(200, "ExtraLight", "92eec20dd0a8ca60e0b783d4215f66a02ab34852723cb627179c503de2721292"),
    _noto(300, "Light", "8bf10e8d399c5b70554eb76fe2629899a1098f1a8acb599804b76c619845ce0c"),
    _noto(400, "Regular", NOTO_SANS_REGULAR_SHA256),
    _noto(500, "Medium", "635d93d1131d791f2576de90b3bb0f7cdf61929906e8420a61b5f7f8e76420bb"),
    _noto(600, "SemiBold", "a4e91fd530ac2b4ef5367240144ff37d7d65d66cf76f2e9a2187b93c676f92d0"),
    _noto(700, "Bold", "1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913"),
    _noto(800, "ExtraBold", "9f8776ead0801ab77a3d8b372df8a57a4405ea2caf945f9a66007d6b71448a60"),
    _noto(900, "Black", "5d4d9e0ded710a4603e10afebfce2c2d56fa0d216890e8915511d2a53a004c1c"),
)


def bundled_faces(family: str) -> tuple[BundledFont, ...]:
    """Every shipped face of a family (case-insensitive); empty for an unknown family."""
    return tuple(f for f in BUNDLED_FONTS if f.family.casefold() == family.casefold())


def bundled_face(family: str, weight: int = REGULAR_WEIGHT) -> BundledFont:
    """The face of a family closest to ``weight`` (lighter on a tie); KeyError for an unknown family."""
    faces = bundled_faces(family)
    if not faces:
        raise KeyError(family)
    return min(faces, key=lambda f: (abs(f.weight - weight), f.weight))


def bundled_font_path(family: str, weight: int = REGULAR_WEIGHT) -> Path:
    """Path of a bundled family's face; KeyError for an unknown family."""
    return FONTS_DIR / bundled_face(family, weight).file_name


def verify_bundled_face(font: BundledFont) -> Path:
    """The face's path after checking presence, licence and pinned hash.

    FileNotFoundError when the font or its licence is absent, ValueError when the bytes differ
    from the pinned SHA-256.
    """
    path = FONTS_DIR / font.file_name
    if not path.is_file():
        raise FileNotFoundError(f"Bundled font {font.file_name} is missing")
    if not (FONTS_DIR / LICENSE_FILE_NAME).is_file():
        raise FileNotFoundError(f"Licence for bundled font {font.file_name} is missing")
    if sha256_file(path) != font.sha256:
        raise ValueError(f"Bundled font {font.file_name} does not match its pinned hash")
    return path


def verify_bundled_font(family: str, weight: int = REGULAR_WEIGHT) -> Path:
    """``verify_bundled_face`` for the face of ``family`` closest to ``weight``; KeyError for an
    unknown family."""
    return verify_bundled_face(bundled_face(family, weight))
