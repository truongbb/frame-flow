"""Pure EditorDraft command application (M7 Task 2)."""

import pytest
from frameflow.api.schemas.editor import EditorSaveRequest, SegmentCommand
from frameflow.domain.render import default_render_spec_value
from frameflow.domain.segment import segment_content_hash
from frameflow.errors import ValidationFailed
from pydantic import TypeAdapter, ValidationError

from .conftest import run_commands as run


def test_patch_preserves_identity_and_recomputes_hash(seven):
    r = run(seven, [{"op": "patch", "id": seven[1].id, "translated_text": "mới"}])
    b = next(s for s in r.segments if s.id == seven[1].id)
    assert b.translated_text == "mới" and b.translation_status == "complete"
    assert b.review_status == "edited"
    assert b.content_hash == segment_content_hash(
        b.source_text, "mới", b.start_ms, b.end_ms, b.voice_enabled
    )
    assert r.translated_text_changed == {seven[1].id} and r.tombstoned_ids == []
    assert r.updated == [b] and r.created == []


def test_approve_patch_sets_review_status_only(seven):
    # M5 blocks render while a voice-enabled segment is needs_review
    s0 = seven[0].model_copy(update={"review_status": "needs_review"})
    r = run([s0, *seven[1:]], [{"op": "patch", "id": s0.id, "review_status": "approved"}])
    a = r.segments[0]
    assert a.review_status == "approved" and a.translation_status == s0.translation_status
    assert a.content_hash == s0.content_hash
    assert r.review_status_changed
    assert r.translated_text_changed == r.source_text_changed == r.timing_changed == frozenset()
    assert a.user_edited_at is None  # status-only change keeps provenance as-is (R30)


@pytest.mark.parametrize("status", ["stale", "context_stale"])
def test_approval_confirms_existing_translation_without_changing_content(seven, status):
    s = seven[0].model_copy(update={
        "translated_text": "Bản dịch đã kiểm tra", "translation_status": status,
        "review_status": "approved",
    })
    result = run([s, *seven[1:]], [{"op": "patch", "id": s.id, "review_status": "approved"}])
    assert result.segments[0].translation_status == "complete"
    assert result.segments[0].content_hash == segment_content_hash(
        s.source_text, s.translated_text, s.start_ms, s.end_ms, s.voice_enabled
    )
    assert result.translated_text_changed == result.source_text_changed == frozenset()


def test_approval_does_not_make_missing_translation_complete(seven):
    s = seven[0].model_copy(update={"translated_text": None, "translation_status": "pending"})
    result = run([s, *seven[1:]], [{"op": "patch", "id": s.id, "review_status": "approved"}])
    assert result.segments[0].translation_status == "pending"


def test_source_text_patch_marks_own_translation_stale(seven):
    r = run(seven, [{"op": "patch", "id": seven[2].id, "source_text": "改"}])
    c = next(s for s in r.segments if s.id == seven[2].id)
    assert c.translation_status == "stale" and c.review_status == "edited"
    assert c.user_edited_at == "2026-12-11T08:00:00.000Z"
    assert r.source_text_changed == {seven[2].id}


def test_source_and_translation_in_one_patch_is_complete(seven):
    r = run(
        seven, [{"op": "patch", "id": seven[2].id, "source_text": "改", "translated_text": "x"}]
    )
    assert r.segments[2].translation_status == "complete"


def test_translation_then_source_edit_stays_stale(seven):
    r = run(
        seven,
        [
            {"op": "patch", "id": seven[2].id, "translated_text": "x"},
            {"op": "patch", "id": seven[2].id, "source_text": "改"},
        ],
    )
    assert r.segments[2].translation_status == "stale"


def test_null_translation_sets_pending(seven):
    r = run(seven, [{"op": "patch", "id": seven[2].id, "translated_text": None}])
    assert r.segments[2].translation_status == "pending" and r.segments[2].translated_text is None


def test_explicit_review_status_wins_over_edit_rule(seven):
    r = run(
        seven,
        [{"op": "patch", "id": seven[2].id, "translated_text": "x", "review_status": "approved"}],
    )
    assert r.segments[2].review_status == "approved"


def test_split_creates_two_new_ids_tombstones_parent_and_takes_text_parts(seven):
    p = seven[0]  # 0..1000
    r = run(
        seven,
        [
            {
                "op": "split",
                "id": p.id,
                "at_ms": 400,
                "left": {"draft_id": "draft:l", "source_text": "前", "translated_text": "trước"},
                "right": {"draft_id": "draft:r", "source_text": "后", "translated_text": None},
            }
        ],
    )
    l, rt = r.segments[0], r.segments[1]
    assert (l.start_ms, l.end_ms, rt.start_ms, rt.end_ms) == (0, 400, 400, 1000)
    assert {l.id, rt.id}.isdisjoint({p.id}) and r.tombstoned_ids == [p.id]
    assert r.id_map == {"draft:l": l.id, "draft:r": rt.id}
    assert (l.translation_status, rt.translation_status) == ("complete", "pending")
    assert (l.review_status, rt.review_status) == ("edited", "edited")
    assert [s.ordinal for s in r.segments] == list(range(8))


@pytest.mark.parametrize("at", [0, 1000, 1500])
def test_split_time_must_be_strictly_inside(seven, at):
    with pytest.raises(ValidationFailed) as e:
        run(
            seven,
            [
                {
                    "op": "split",
                    "id": seven[0].id,
                    "at_ms": at,
                    "left": {"draft_id": "draft:l", "source_text": "a", "translated_text": None},
                    "right": {"draft_id": "draft:r", "source_text": "b", "translated_text": None},
                }
            ],
        )
    assert "commands[0].at_ms" in e.value.field_errors


def test_merge_requires_adjacent_ordered_ids(seven):
    bad = [[seven[0].id, seven[2].id], [seven[1].id, seven[0].id], [seven[0].id, seven[0].id]]
    for pair in bad:
        with pytest.raises(ValidationFailed) as e:
            run(
                seven,
                [
                    {
                        "op": "merge",
                        "ids": pair,
                        "draft_id": "draft:m",
                        "source_text": "x",
                        "translated_text": None,
                    }
                ],
            )
        assert "commands[0].ids" in e.value.field_errors


def test_merge_creates_new_id_spanning_parents(seven_with_gaps):  # slots 1000, gaps 200
    a, b = seven_with_gaps[0], seven_with_gaps[1]
    r = run(
        seven_with_gaps,
        [
            {
                "op": "merge",
                "ids": [a.id, b.id],
                "draft_id": "draft:m",
                "source_text": "AB",
                "translated_text": "ab",
            }
        ],
    )
    m = r.segments[0]
    assert (m.start_ms, m.end_ms) == (a.start_ms, b.end_ms) and m.id == r.id_map["draft:m"]
    assert set(r.tombstoned_ids) == {a.id, b.id} and len(r.segments) == 6
    assert m.translation_status == "complete" and m.review_status == "edited"


def test_merge_voice_enabled_is_any_parent(seven):
    r = run(
        seven,
        [
            {"op": "patch", "id": seven[0].id, "voice_enabled": False},
            {
                "op": "merge",
                "ids": [seven[0].id, seven[1].id],
                "draft_id": "draft:m",
                "source_text": "AB",
                "translated_text": None,
            },
        ],
    )
    assert r.segments[0].voice_enabled is True and r.segments[0].translation_status == "pending"


def test_delete_tombstones_and_renumbers(seven):
    r = run(seven, [{"op": "delete", "id": seven[3].id}])
    assert r.tombstoned_ids == [seven[3].id] and [s.ordinal for s in r.segments] == list(range(6))
    assert {s.id for s in r.updated} == {s.id for s in seven[4:]}  # ordinal changed


def test_commands_may_reference_draft_ids_created_earlier(seven_with_gaps):
    g = seven_with_gaps  # gap 200 ms after each slot
    r = run(
        g,
        [
            {
                "op": "create",
                "draft_id": "draft:n",
                "start_ms": g[0].end_ms + 50,
                "end_ms": g[0].end_ms + 150,
                "source_text": "新",
            },
            {"op": "patch", "id": "draft:n", "translated_text": "mới"},
            {
                "op": "split",
                "id": "draft:n",
                "at_ms": g[0].end_ms + 100,
                "left": {"draft_id": "draft:n1", "source_text": "新", "translated_text": "m"},
                "right": {"draft_id": "draft:n2", "source_text": "", "translated_text": "ới"},
            },
        ],
    )
    # draft:n was consumed by the split
    assert set(r.id_map) == {"draft:n1", "draft:n2"} and len(r.created) == 2
    assert r.tombstoned_ids == []


def test_unknown_and_consumed_refs_collect_all_errors(seven):
    with pytest.raises(ValidationFailed) as e:
        run(
            seven,
            [
                {"op": "delete", "id": seven[0].id},
                {"op": "patch", "id": seven[0].id, "source_text": "x"},
                {"op": "delete", "id": "draft:nope"},
            ],
        )
    assert {"commands[1].id", "commands[2].id"} <= set(e.value.field_errors)


def test_duplicate_draft_id_is_rejected(seven_with_gaps):
    g = seven_with_gaps
    create = {"op": "create", "start_ms": 1050, "end_ms": 1100, "source_text": "x"}
    with pytest.raises(ValidationFailed) as e:
        run(
            g,
            [
                {**create, "draft_id": "draft:x"},
                {"op": "delete", "id": "draft:x"},
                {**create, "draft_id": "draft:x"},
            ],
        )
    assert "commands[2].draft_id" in e.value.field_errors


def test_overlap_and_duration_rejected_with_segment_keys(seven):
    with pytest.raises(ValidationFailed) as e:
        run(
            seven,
            [
                {"op": "patch", "id": seven[1].id, "start_ms": 900},
                {"op": "patch", "id": seven[6].id, "end_ms": 9000},
            ],
            duration_ms=7000,
        )
    assert f"segments[{seven[1].id}].start_ms" in e.value.field_errors
    assert f"segments[{seven[6].id}].end_ms" in e.value.field_errors


def test_invalid_interval_is_keyed_by_segment(seven_with_gaps):
    g = seven_with_gaps
    with pytest.raises(ValidationFailed) as e:
        run(g, [{"op": "patch", "id": g[0].id, "end_ms": 0}])
    assert f"segments[{g[0].id}].end_ms" in e.value.field_errors


def test_new_rows_use_draft_keys(seven_with_gaps):
    g = seven_with_gaps  # A is 0..1000
    cmd = {"op": "create", "draft_id": "draft:o", "start_ms": 950, "end_ms": 1100}
    with pytest.raises(ValidationFailed) as e:
        run(g, [{**cmd, "source_text": "x"}])
    assert "segments[draft:o].start_ms" in e.value.field_errors


def test_patch_rejects_explicit_null_for_required_fields(seven):
    with pytest.raises(ValidationFailed) as e:
        run(seven, [{"op": "patch", "id": seven[0].id, "source_text": None}])
    assert "commands[0].source_text" in e.value.field_errors


def test_create_then_delete_leaves_no_trace(seven_with_gaps):
    g = seven_with_gaps
    r = run(
        g,
        [
            {
                "op": "create",
                "draft_id": "draft:t",
                "start_ms": g[0].end_ms + 10,
                "end_ms": g[0].end_ms + 20,
                "source_text": "x",
            },
            {"op": "delete", "id": "draft:t"},
        ],
    )
    assert r.created == [] and r.id_map == {} and r.tombstoned_ids == []
    assert r.segments == list(g) and r.updated == []


def test_no_commands_returns_the_active_set_unchanged(seven):
    r = run(seven, [])
    assert r.segments == list(seven) and r.updated == r.created == []
    assert not r.review_status_changed


def test_wire_schemas_reject_bad_refs_and_extra_fields():
    adapter = TypeAdapter(SegmentCommand)
    with pytest.raises(ValidationError):
        adapter.validate_python({"op": "delete", "id": "not-a-ref"})
    with pytest.raises(ValidationError):
        adapter.validate_python({"op": "delete", "id": "draft:x", "extra": 1})
    with pytest.raises(ValidationError):
        adapter.validate_python(
            {
                "op": "merge",
                "ids": ["draft:a"],
                "draft_id": "draft:m",
                "source_text": "",
                "translated_text": None,
            }
        )
    req = EditorSaveRequest.model_validate(
        {
            "expected_editor_revision": 1,
            "expected_active_extraction_id": None,
            "render_spec": default_render_spec_value().model_dump(mode="json"),
        }
    )
    assert req.commands == [] and req.localization_settings is None
