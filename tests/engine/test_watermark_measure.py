import json
from pathlib import Path

import pytest
from frameflow.media.render.fonts import bundled_font_path
from frameflow.media.render.watermark_measure import measure_drawtext
from frameflow.media.render.watermark_placement import TextMetrics

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "watermark-text-metrics.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = DATA["cases"]
FONT = bundled_font_path("Noto Sans")


def test_fixture_names_the_bundled_regular_face():
    assert DATA["font"] == FONT.name == "NotoSans-Regular.ttf"


def test_fixture_covers_text_kinds_and_three_sizes():
    texts = {c["text"] for c in CASES}
    assert len(texts) >= 4
    assert any(not t.isascii() for t in texts), "needs Vietnamese diacritics"
    assert any(any(ch.isdigit() for ch in t) for t in texts)
    assert max(len(t) for t in texts) >= 30, "needs a long string"
    assert {c["font_size_px"] for c in CASES} == {24, 48, 96}
    for text in texts:
        assert {c["font_size_px"] for c in CASES if c["text"] == text} == {24, 48, 96}


@pytest.mark.parametrize(
    "case", CASES, ids=[f"{c['text'][:12]}@{c['font_size_px']}" for c in CASES]
)
def test_measure_matches_the_shared_fixture(case):
    metrics = measure_drawtext(FONT, case["text"], case["font_size_px"])
    assert metrics.advance == pytest.approx(case["advance"], abs=1e-6)
    assert metrics.top == pytest.approx(case["top"], abs=1e-6)
    assert metrics.bottom == pytest.approx(case["bottom"], abs=1e-6)


def test_extents_are_this_texts_own_glyph_extents():
    flat = measure_drawtext(FONT, "xx", 48)
    tall = measure_drawtext(FONT, "Xxl", 48)
    descender = measure_drawtext(FONT, "xg", 48)
    assert isinstance(flat, TextMetrics)
    assert flat.top > tall.top  # x-height sits lower than a capital or ascender
    assert tall.top < 0 and tall.bottom <= 0.5  # nothing below the baseline
    assert descender.bottom > flat.bottom


def test_metrics_scale_with_the_font_size():
    small = measure_drawtext(FONT, "Xin chào", 24)
    big = measure_drawtext(FONT, "Xin chào", 96)
    assert big.advance == pytest.approx(small.advance * 4, rel=0.03)
    assert (big.bottom - big.top) == pytest.approx((small.bottom - small.top) * 4, rel=0.06)


def test_empty_text_has_no_extent():
    assert measure_drawtext(FONT, "", 48) == TextMetrics(0.0, 0.0, 0.0)
