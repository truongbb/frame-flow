from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from frameflow.domain.hashing import canonical_json
from frameflow.domain.time import format_utc, local_day_start_utc
from frameflow.domain.types import Ms, NormalizedRect, UtcTimestamp, UUIDStr, new_id
from frameflow.errors import PathOutsideProject
from frameflow.security.paths import normalize_rel_path, resolve_project_path
from pydantic import TypeAdapter, ValidationError


def test_format_utc_millis_and_naive():
    assert (
        format_utc(datetime(2026, 12, 11, 8, 0, 0, 123456, tzinfo=UTC))
        == "2026-12-11T08:00:00.123Z"
    )
    with pytest.raises(ValueError):
        format_utc(datetime(2026, 12, 11))


@pytest.mark.parametrize("bad", [1.5, 1.0, True, -1, "10"])
def test_ms_strict(bad):
    with pytest.raises(ValidationError):
        TypeAdapter(Ms).validate_python(bad)


@pytest.mark.parametrize(
    "bad",
    [
        "2026-12-11T08:00:00+00:00",
        "2026-12-11 08:00:00.000Z",
        "2026-12-11T08:00:00Z",
        "2026-02-30T08:00:00.000Z",
    ],
)
def test_timestamp_strict(bad):
    with pytest.raises(ValidationError):
        TypeAdapter(UtcTimestamp).validate_python(bad)


@pytest.mark.parametrize(
    "rel",
    [
        "../x",
        "a/../../x",
        "/etc/passwd",
        "C:\\x",
        "C:/x",
        "\\\\server\\share\\x",
        "",
        ".",
        "a/./b/..",
        "a\0b",
        "a//b",
    ],
)
def test_normalize_rel_path_rejects_escapes(rel):
    with pytest.raises(PathOutsideProject):
        normalize_rel_path(rel)


def test_unicode_path_and_symlink_parent(tmp_path):
    assert normalize_rel_path("sources\\abc\\bản gốc.mp4") == "sources/abc/bản gốc.mp4"
    root = tmp_path / "dự án"
    root.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    (root / "assets").symlink_to(out, target_is_directory=True)
    with pytest.raises(PathOutsideProject):
        resolve_project_path(root, "assets/a.png")
    assert not (out / "a.png").exists()


def test_rect_uuid_canonical_and_dst():
    assert TypeAdapter(UUIDStr).validate_python(new_id())
    with pytest.raises(ValidationError):
        NormalizedRect(x=0, y=0, width=float("nan"), height=1)
    assert canonical_json({"b": 1, "a": "Tiếng Việt"}) == '{"a":"Tiếng Việt","b":1}'.encode()
    assert (
        local_day_start_utc(datetime(2026, 3, 8, 15, tzinfo=UTC), ZoneInfo("America/New_York"))
        == "2026-03-08T05:00:00.000Z"
    )
