import pytest
from frameflow.domain.preset import FittingOptions, PresetValue, default_preset_value
from frameflow.domain.render import Mask, Transform, Watermark
from frameflow.domain.segment import Segment, segment_content_hash, validate_active_segments
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import ValidationFailed
from pydantic import ValidationError


@pytest.mark.parametrize("speed", [0.49, 2.01])
def test_transform_bounds(speed):
    with pytest.raises(ValidationError):
        Transform(speed=speed)


def test_masks_watermarks_and_fitting():
    rect = NormalizedRect(x=0, y=0, width=1, height=1)
    with pytest.raises(ValidationError):
        Mask(id=new_id(), rect=rect, mode="blur")
    with pytest.raises(ValidationError):
        Mask(id=new_id(), rect=rect, mode="solid", blur_radius=3, fill_rgba="#000000FF")
    with pytest.raises(ValidationError):
        Watermark(id=new_id(), rect=rect, kind="image", text="bad")
    assert Mask(id=new_id(), rect=rect, mode="blur", blur_radius=3).enabled
    assert Transform(speed=0.5).speed == 0.5 and Transform(speed=2.0).speed == 2.0
    assert FittingOptions().max_speed == 1.2
    with pytest.raises(ValidationError):
        FittingOptions(max_speed=1.6)
    value = default_preset_value()
    assert PresetValue.model_validate_json(value.model_dump_json()) == value


def test_segments_validate_hash_intervals_and_all_overlap_errors(source_with_active_set):
    _src, seg = source_with_active_set
    for fields in [
        {"end_ms": 0},
        {"content_hash": "0" * 64},
        {"voice_enabled": 1},
        {"voice_enabled": "true"},
    ]:
        with pytest.raises(ValidationError):
            Segment.model_validate({**seg.model_dump(), **fields})
    adjacent = seg.model_copy(
        update={
            "id": new_id(),
            "ordinal": 1,
            "start_ms": 1000,
            "end_ms": 2000,
            "content_hash": segment_content_hash(seg.source_text, None, 1000, 2000, True),
        }
    )
    validate_active_segments([seg, adjacent], 2000)
    overlap = adjacent.model_copy(
        update={
            "start_ms": 900,
            "content_hash": segment_content_hash(seg.source_text, None, 900, 2000, True),
        }
    )
    with pytest.raises(ValidationFailed) as err:
        validate_active_segments([seg, overlap], 1500)
    assert set(err.value.field_errors) == {"segments[1].start_ms", "segments[1].end_ms"}
