import json
from pathlib import Path

import pytest
from frameflow.domain.render import Watermark
from frameflow.media.render.watermark_placement import (
    ImageSize,
    TextMetrics,
    resolve_watermark_rect,
    text_inset,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "watermark-placement.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_resolver_matches_the_shared_fixture(case):
    w = Watermark.model_validate_json(json.dumps(case["watermark"]))
    size = case.get("image_size")
    metrics = case.get("text_metrics")
    rect = resolve_watermark_rect(
        w,
        case["out_w"],
        case["out_h"],
        image_size=ImageSize(**size) if size else None,
        measure=(lambda _w: TextMetrics(**metrics)) if metrics else None,
    )
    for key, value in case["expected"].items():
        assert getattr(rect, key) == pytest.approx(value, abs=1e-6), key


def test_fixture_covers_every_anchor_and_both_frames():
    anchors = {c["watermark"].get("placement", {}).get("anchor") for c in CASES}
    assert {
        "top_left",
        "top_center",
        "top_right",
        "middle_left",
        "center",
        "middle_right",
        "bottom_left",
        "bottom_center",
        "bottom_right",
    } <= anchors
    assert {(c["out_w"], c["out_h"]) for c in CASES} == {(1080, 1920), (1920, 1080)}


def _text(**extra):
    return Watermark.model_validate(
        {
            "id": "5b1f6a1e-9c1a-4c39-9a5e-2f0d7c1b3a41",
            "kind": "text",
            "text": "FF",
            "rect": {"x": 0, "y": 0, "width": 0.1, "height": 0.1},
            "font_size_px": 40,
            **extra,
        }
    )


def test_text_inset_only_with_placement():
    assert text_inset(_text(outline_px=3)) == (0.0, 0.0)
    placed = _text(outline_px=3, placement={"mode": "anchor", "anchor": "center"})
    assert text_inset(placed) == pytest.approx((3 + 4.0, 3))
    default_outline = _text(placement={"mode": "anchor", "anchor": "center"})
    assert text_inset(default_outline) == pytest.approx((2 + 4.0, 2))


def test_measure_returning_none_falls_back_to_rect():
    w = _text(placement={"mode": "anchor", "anchor": "center"})
    assert resolve_watermark_rect(w, 1080, 1920, measure=lambda _w: None) == w.rect
