"""A confirmed caption region: each line's cover is its own caption's, not the whole region."""

import pytest
from frameflow.domain.enums import MaskMode
from frameflow.domain.render import Mask, MaskKeyframe, SubtitleRegion
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.media.render.caption_cover import region_caption

REGION = NormalizedRect(x=0.0, y=0.64, width=0.95, height=0.3)
FIRST = NormalizedRect(x=0.15, y=0.69, width=0.65, height=0.04)
SECOND = NormalizedRect(x=0.4, y=0.69, width=0.1, height=0.04)


def _pair(glyph, region_rect=REGION):
    mask = Mask(
        id=new_id(), rect=REGION, mode=MaskMode.blur, blur_radius=20,
        keyframes=[
            MaskKeyframe(start_ms=0, end_ms=1000, rect=FIRST, glyph_height=glyph),
            MaskKeyframe(start_ms=1000, end_ms=2000, rect=SECOND, glyph_height=glyph),
        ],
    )
    return SubtitleRegion(id="track_3", kind="dialogue", rect=region_rect, mask_id=mask.id), mask


def test_each_line_covers_only_its_own_caption():
    region, mask = _pair(0.034)
    for start, own in ((0, FIRST), (1000, SECOND)):
        rect, glyph = region_caption(region, mask, start, start + 1000)
        assert rect.model_dump() == pytest.approx(own.model_dump())
        assert glyph == 0.034
    rect, _ = region_caption(region, mask, 0, 2000)  # a line merged from both
    assert (rect.x, rect.width) == pytest.approx((0.15, 0.65))


def test_the_whole_region_without_a_measured_place_or_after_the_user_moved_it():
    region, mask = _pair(None)
    assert region_caption(region, mask, 0, 1000)[0] == REGION
    region, mask = _pair(0.034)
    assert region_caption(region, mask, 5000, 6000)[0] == REGION
    moved = NormalizedRect(x=0.1, y=0.8, width=0.8, height=0.1)
    region, mask = _pair(0.034, moved)
    assert region_caption(region, mask, 0, 1000)[0] == moved
