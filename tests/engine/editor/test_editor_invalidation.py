"""Pure invalidation planning for editor saves (M7 Task 3)."""

from frameflow.services.editor.invalidation import (
    InvalidationPlan,
    moved_segment_ids,
    plan_invalidations,
)

from .conftest import run_commands as run


def ctx_stale(plan):
    return {i for i, s in plan.translation_status.items() if s == "context_stale"}


def by_text(segs):
    return {s.source_text: s.id for s in segs}


def test_source_text_patch_marks_neighbors_within_two_context_stale(seven):
    t = by_text(seven)
    r = run(seven, [{"op": "patch", "id": t["D"], "source_text": "D2"}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"], t["E"], t["F"]}
    assert t["D"] not in ctx_stale(p)  # D itself is stale (set by the command engine)
    assert p.stale_voice_segment_ids == {t["D"]} and p.voice_track_stale


def test_neighbors_translated_in_the_same_save_are_not_context_stale(seven):
    """The AI corrects a source line and translates its neighbours in one command."""
    t = by_text(seven)
    r = run(
        seven,
        [
            {"op": "patch", "id": t["D"], "source_text": "D2", "translated_text": "d2"},
            {"op": "patch", "id": t["C"], "translated_text": "c new"},
            {"op": "patch", "id": t["E"], "translated_text": "e new"},
        ],
    )
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["F"]}  # only the lines this save left as they were
    assert p.stale_voice_segment_ids == {t["C"], t["D"], t["E"]}


def test_explicitly_resubmitted_translation_keeps_context_and_voice(seven):
    t = by_text(seven)
    r = run(
        seven,
        [
            {"op": "patch", "id": t["D"], "source_text": "D2"},
            {"op": "patch", "id": t["C"], "translated_text": seven[2].translated_text},
        ],
    )
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["E"], t["F"]}
    assert p.stale_voice_segment_ids == {t["D"]}


def test_delete_marks_context_stale_in_both_orderings(seven):
    t = by_text(seven)
    r = run(seven, [{"op": "delete", "id": t["D"]}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"], t["E"], t["F"]}
    assert p.voice_track_stale and p.stale_voice_segment_ids == frozenset()


def test_merge_and_split_mark_context_stale(seven):
    t = by_text(seven)
    merge = {"op": "merge", "ids": [t["C"], t["D"]], "draft_id": "draft:m"}
    r = run(seven, [{**merge, "source_text": "CD", "translated_text": None}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["A"], t["B"], t["E"], t["F"]}
    split = {
        "op": "split",
        "id": t["A"],
        "at_ms": 500,
        "left": {"draft_id": "draft:l", "source_text": "A1", "translated_text": "a1"},
        "right": {"draft_id": "draft:r", "source_text": "A2", "translated_text": "a2"},
    }
    p = plan_invalidations(seven, run(seven, [split]), old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"]}


def test_create_marks_context_stale(seven_with_gaps):
    t = by_text(seven_with_gaps)
    create = {"op": "create", "draft_id": "draft:n", "start_ms": 3500, "end_ms": 3550}
    r = run(seven_with_gaps, [{**create, "source_text": "N"}])  # between C (2400..) and D (3600..)
    p = plan_invalidations(seven_with_gaps, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"], t["D"], t["E"]}
    assert p.voice_track_stale


def test_timing_move_marks_context_stale_in_old_and_new_ordering(seven_with_gaps_for_move):
    # A..G at 0,2000,...,12000 (slot 1000, gap 1000); move B into the gap after F (11000..11500)
    s = seven_with_gaps_for_move
    t = by_text(s)
    r = run(s, [{"op": "patch", "id": t["B"], "start_ms": 11000, "end_ms": 11500}])
    p = plan_invalidations(s, r, old_settings=None, new_settings=None)
    # old order A B C D E F G: B's old neighbours A,C,D; new order A C D E F B G: E,F,G
    assert ctx_stale(p) == {t["A"], t["B"], t["C"], t["D"], t["E"], t["F"], t["G"]}
    # raw TTS reused; fitting/assembly stale
    assert p.stale_voice_segment_ids == frozenset() and p.voice_track_stale


def test_moved_segment_ids_flags_only_timing_patched_reorders(seven_with_gaps_for_move):
    s = seven_with_gaps_for_move
    t = by_text(s)
    move = [{"op": "patch", "id": t["B"], "start_ms": 11000, "end_ms": 11500}]
    assert moved_segment_ids(s, run(s, move)) == {t["B"]}
    stretch = [{"op": "patch", "id": t["B"], "end_ms": 2500}]
    assert moved_segment_ids(s, run(s, stretch)) == frozenset()  # no reorder
    assert moved_segment_ids(s, run(s, [{"op": "delete", "id": t["C"]}])) == frozenset()


def test_timing_change_without_reorder_marks_no_context(seven_with_gaps_for_move):
    s = seven_with_gaps_for_move
    t = by_text(s)
    r = run(s, [{"op": "patch", "id": t["B"], "end_ms": 2500}])
    p = plan_invalidations(s, r, old_settings=None, new_settings=None)
    assert p.translation_status == {} and p.voice_track_stale


def test_only_complete_translations_become_context_stale(seven_mixed_status):
    # A pending, B failed, C complete, D complete, E stale, F context_stale, G complete
    s = seven_mixed_status
    t = by_text(s)
    r = run(s, [{"op": "patch", "id": t["D"], "source_text": "D2"}])
    p = plan_invalidations(s, r, old_settings=None, new_settings=None)
    assert p.translation_status == {t["C"]: "context_stale"}


def test_translated_text_patch_stales_voice_not_neighbors(seven):
    t = by_text(seven)
    r = run(seven, [{"op": "patch", "id": t["C"], "translated_text": "x"}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == set() and p.stale_voice_segment_ids == {t["C"]}


def test_voice_enabled_toggle_stales_track_only(seven):
    r = run(seven, [{"op": "patch", "id": seven[0].id, "voice_enabled": False}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert p.stale_voice_segment_ids == frozenset() and p.voice_track_stale
    assert p.translation_status == {}


def test_localization_settings_diff(seven, localization):
    voice = localization.model_copy(
        update={"voice": localization.voice.model_copy(update={"voice_id": "other"})}
    )
    prof = localization.model_copy(
        update={
            "translation_profile": localization.translation_profile.model_copy(
                update={"glossary": {"猫": "mèo"}}
            )
        }
    )
    fit = localization.model_copy(
        update={"fitting": localization.fitting.model_copy(update={"max_speed": 1.1})}
    )
    none = run(seven, [])
    pv = plan_invalidations(seven, none, old_settings=localization, new_settings=voice)
    assert pv.stale_voice_segment_ids == {s.id for s in seven} and pv.voice_track_stale
    assert pv.translation_status == {}
    pp = plan_invalidations(seven, none, old_settings=localization, new_settings=prof)
    assert set(pp.translation_status.values()) == {"stale"} and len(pp.translation_status) == 7
    assert not pp.voice_track_stale
    pf = plan_invalidations(seven, none, old_settings=localization, new_settings=fit)
    assert pf.voice_track_stale and pf.stale_voice_segment_ids == frozenset()
    assert pf.translation_status == {}


def test_profile_change_overrides_context_stale_and_skips_pending(seven_mixed_status, localization):
    s = seven_mixed_status
    t = by_text(s)
    prof = localization.model_copy(
        update={
            "translation_profile": localization.translation_profile.model_copy(
                update={"prompt_revision": 2}
            )
        }
    )
    p = plan_invalidations(s, run(s, []), old_settings=localization, new_settings=prof)
    assert p.translation_status == {k: "stale" for k in (t["C"], t["D"], t["F"], t["G"])}


def test_approve_plans_no_invalidation(seven):
    s0 = seven[0].model_copy(update={"review_status": "needs_review"})
    old = [s0, *seven[1:]]
    r = run(old, [{"op": "patch", "id": s0.id, "review_status": "approved"}])
    assert plan_invalidations(old, r, old_settings=None, new_settings=None) == InvalidationPlan(
        translation_status={}, stale_voice_segment_ids=frozenset(), voice_track_stale=False
    )


def test_no_change_plans_nothing(seven, localization):
    p = plan_invalidations(
        seven, run(seven, []), old_settings=localization, new_settings=localization
    )
    assert p == InvalidationPlan(
        translation_status={}, stale_voice_segment_ids=frozenset(), voice_track_stale=False
    )
