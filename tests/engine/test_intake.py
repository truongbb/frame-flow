import pytest
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import Platform
from frameflow.domain.preset import FittingOptions
from frameflow.errors import ValidationFailed
from frameflow.jobs.service import create_job
from frameflow.media.sources.base import SourceInput
from frameflow.services.intake import create_batch_from_inputs
from frameflow.services.source_view import compute_source_review

BV = "https://www.bilibili.com/video/BV1GJ411x7h7"
BV2 = "https://www.bilibili.com/video/BV1Q541167Qg"


def url(v):
    return SourceInput(kind="url", value=v)


def intake(
    app_db, project, app_data_dir, inputs, preset_id=None, disabled=frozenset(), voice_override=None
):
    return create_batch_from_inputs(
        app_db,
        project=project,
        inputs=inputs,
        preset_id=preset_id,
        app_data_dir=app_data_dir,
        disabled_platforms=disabled,
        voice_override=voice_override,
    )


def test_batch_intake_creates_queued_sources_seeded_from_frozen_preset(
    app_db, project, make_preset, app_data_dir, tmp_path
):
    p = make_preset(fitting=FittingOptions(max_speed=1.3))
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"\0" * 16)
    res = intake(
        app_db,
        project,
        app_data_dir,
        [url(BV), url("https://v.douyin.com/iRNBho6/"), SourceInput(kind="file", value=str(clip))],
        preset_id=p.id,
    )
    assert res.batch.input_count == 3 and res.batch.applied_preset.fitting.max_speed == 1.3
    assert [i.outcome for i in res.items] == ["created"] * 3
    conn = app_db.connection()
    s = get_source_video(conn, res.items[0].source_id)
    assert s.source_status == "queued" and s.platform_source_id == "BV1GJ411x7h7"
    assert s.batch_id == res.batch.id and s.localization_settings.fitting.max_speed == 1.3
    cfg = get_extraction_config(conn, s.id)
    assert cfg.revision == 1 and cfg.source_hash is None
    assert get_render_spec(conn, s.id).revision == 1
    assert get_source_video(conn, res.items[2].source_id).platform == Platform.local


def test_batch_intake_is_independent_per_input(app_db, project, app_data_dir):
    res = intake(
        app_db, project, app_data_dir, [url("not a url"), url("https://evil.com/x"), url(BV)]
    )
    assert res.batch.input_count == 1
    assert [i.outcome for i in res.items] == ["rejected", "rejected", "created"]
    assert [i.error_code for i in res.items[:2]] == ["SOURCE_REFERENCE_INVALID"] * 2


def test_duplicate_urls_in_same_request_and_existing_project(
    app_db, project, make_project, app_data_dir, make_source_video
):
    existing = make_source_video(
        platform="bilibili", source_ref=BV, platform_source_id="BV1GJ411x7h7"
    )
    res = intake(app_db, project, app_data_dir, [url(BV + "?spm=1"), url(BV), url(BV2)])
    assert [(i.outcome, i.existing_source_id) for i in res.items[:2]] == [
        ("duplicate", existing.id),
        ("duplicate", existing.id),
    ]
    assert res.items[2].outcome == "created"
    fresh = make_project()
    res2 = intake(app_db, fresh, app_data_dir, [url(BV2), url(BV2 + "?x=1")])
    assert res2.items[0].outcome == "created"
    assert (res2.items[1].outcome, res2.items[1].existing_source_id) == (
        "duplicate",
        res2.items[0].source_id,
    )


def test_short_link_repeat_is_duplicate_by_ref(app_db, project, app_data_dir):
    res = intake(
        app_db,
        project,
        app_data_dir,
        [url("https://b23.tv/abcd1"), url("https://b23.tv/abcd1?x=2")],
    )
    assert [i.outcome for i in res.items] == ["created", "duplicate"]
    res2 = intake(app_db, project, app_data_dir, [url("https://b23.tv/abcd1"), url(BV2)])
    assert res2.items[0].existing_source_id == res.items[0].source_id


def test_same_local_path_twice_is_duplicate(app_db, project, app_data_dir, tmp_path):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"\0" * 16)
    item = SourceInput(kind="file", value=str(clip))
    res = intake(app_db, project, app_data_dir, [item, item])
    assert [i.outcome for i in res.items] == ["created", "duplicate"]


def test_disabled_platform_input_rejected(app_db, project, app_data_dir):
    res = intake(
        app_db,
        project,
        app_data_dir,
        [url("https://v.douyin.com/iRNBho6/"), url(BV)],
        disabled=frozenset({Platform.douyin}),
    )
    assert [i.outcome for i in res.items] == ["rejected", "created"]


def test_all_inputs_rejected_creates_no_batch_and_no_asset_files(
    app_db, project, project_root, make_preset, make_preset_asset, app_data_dir
):
    from conftest import png_bytes

    asset = make_preset_asset(kind="watermark", content=png_bytes(), ext=".png")
    p = make_preset(watermark_asset_id=asset.id)
    with pytest.raises(ValidationFailed) as e:
        intake(app_db, project, app_data_dir, [url("x"), url("https://evil.com/y")], preset_id=p.id)
    assert len(e.value.details["items"]) == 2
    assert set(e.value.field_errors) == {"body.inputs.0", "body.inputs.1"}
    rows = app_db.connection().execute(
        "SELECT COUNT(*) FROM batches WHERE project_id=?", (project.id,)
    )
    assert rows.fetchone()[0] == 0
    assets = project_root / "assets"
    assert not assets.exists() or list(assets.iterdir()) == []


def test_intake_without_preset_has_null_applied_preset_and_no_seed(app_db, project, app_data_dir):
    res = intake(app_db, project, app_data_dir, [url(BV)])
    assert res.batch.applied_preset is None and res.batch.preset_id is None
    s = get_source_video(app_db.connection(), res.items[0].source_id)
    assert get_extraction_config(app_db.connection(), s.id) is None
    assert s.localization_settings is None


def test_unknown_preset_is_not_found(app_db, project, app_data_dir):
    from frameflow.domain.types import new_id
    from frameflow.errors import NotFound

    with pytest.raises(NotFound):
        intake(app_db, project, app_data_dir, [url(BV)], preset_id=new_id())


def _chain(app_db, source, states):
    """Create a linked chain of jobs with the given states (head first)."""
    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.jobs.service import enqueue_job, start_attempt, transition_job

    ids = []
    with app_db.transaction() as tx:
        nxt = None
        jobs = []
        for kind, _ in reversed(states):
            j = create_job(
                tx,
                kind=kind,
                project_id=source.project_id,
                source_video_id=source.id,
                input_snapshot_hash="a" * 64,
                next_job_id=nxt,
            )
            jobs.insert(0, j)
            nxt = j.id
        for job, (_, state) in zip(jobs, states, strict=True):
            ids.append(job.id)
            if state == "created":
                continue
            # Walk the job to its state without auto-enqueueing the successor.
            tx.conn.execute("UPDATE jobs SET next_job_id=NULL WHERE id=?", (job.id,))
            enqueue_job(tx, job.id)
            if state != "queued":
                start_attempt(tx, job.id)
            if state in ("completed", "failed", "waiting_review"):
                transition_job(
                    tx,
                    job.id,
                    JobState(state),
                    attempt_state=JobAttemptState.completed
                    if state != "failed"
                    else JobAttemptState.failed,
                    error_code="X_CODE" if state != "completed" else None,
                )
            if state == "cancelled":
                from frameflow.jobs.service import cancel_job

                cancel_job(tx, job.id)
            tx.conn.execute(
                "UPDATE jobs SET next_job_id=? WHERE id=?",
                (
                    jobs[ids.index(job.id) + 1].id if ids.index(job.id) + 1 < len(jobs) else None,
                    job.id,
                ),
            )
    return ids


@pytest.mark.parametrize(
    "states,expected,reasons",
    [
        ([("download", "completed"), ("extract", "running")], "processing", []),
        ([("download", "completed"), ("extract", "completed")], "ready", []),
        ([("download", "completed"), ("extract", "waiting_review")], "needs_attention", ["X_CODE"]),
        ([("download", "failed"), ("extract", "created")], "failed", ["X_CODE"]),
        ([("download", "cancelled"), ("extract", "created")], "needs_attention", ["cancelled"]),
        ([("download", "completed"), ("extract", "created")], "processing", []),
        ([("download", "queued")], "processing", []),
    ],
)
def test_review_pending_processing_ready_failed_needs_attention(
    app_db, make_source_video, states, expected, reasons
):
    s = make_source_video()
    _chain(app_db, s, states)
    r = compute_source_review(app_db.connection(), s)
    assert (r.state, r.reasons) == (expected, reasons)


def test_review_without_jobs(app_db, make_source_video):
    assert compute_source_review(app_db.connection(), make_source_video()).state == "pending"
    failed = make_source_video(source_status="failed", error_code="SOURCE_UNAVAILABLE")
    r = compute_source_review(app_db.connection(), failed)
    assert (r.state, r.reasons) == ("failed", ["SOURCE_UNAVAILABLE"])


def test_review_needs_attention_for_segments_needing_review(app_db, source_with_active_set):
    src, seg = source_with_active_set
    _chain(app_db, src, [("extract", "completed")])
    assert compute_source_review(app_db.connection(), src).state == "ready"
    app_db.connection().execute(
        "UPDATE segments SET review_status='needs_review' WHERE id=?", (seg.id,)
    )
    r = compute_source_review(app_db.connection(), src)
    assert (r.state, r.reasons) == ("needs_attention", ["segments_need_review"])


def test_review_uses_latest_chain(app_db, make_source_video, frozen_clock):
    s = make_source_video()
    _chain(app_db, s, [("download", "completed"), ("extract", "completed")])
    frozen_clock.advance(10)
    newer = _chain(app_db, s, [("translate", "running")])
    r = compute_source_review(app_db.connection(), s)
    assert (r.state, r.job_id, r.job_kind) == ("processing", newer[0], "translate")


def _voice(app_db, app_data_dir, transcript, content):
    from frameflow.db.repositories.voices import insert_voice
    from frameflow.domain.hashing import sha256_bytes
    from frameflow.domain.types import new_id
    from frameflow.domain.voice import Voice

    vid = new_id()
    rel = f"voices/{vid}.wav"
    (app_data_dir / "voices").mkdir(parents=True, exist_ok=True)
    (app_data_dir / rel).write_bytes(content)
    with app_db.transaction() as tx:
        return insert_voice(
            tx,
            Voice(
                id=vid,
                name="v",
                rel_path=rel,
                sha256=sha256_bytes(content),
                size_bytes=len(content),
                transcript=transcript,
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


def test_intake_voice_override_three_forms(app_db, project, make_preset, app_data_dir):
    from frameflow.api.schemas.batches import VoiceOverride
    from frameflow.domain.preset import VoiceSettings

    mine = _voice(app_db, app_data_dir, "giọng của preset", b"mine-bytes")
    other = _voice(app_db, app_data_dir, "giọng khác", b"other-bytes")
    p = make_preset(voice=VoiceSettings(reference_asset_id=mine.id))

    def voice_of(res):
        return get_source_video(
            app_db.connection(), res.items[0].source_id
        ).localization_settings.voice

    kept = intake(app_db, project, app_data_dir, [url(BV)], preset_id=p.id)
    assert voice_of(kept).reference_text == "giọng của preset"
    assert kept.batch.applied_preset.voice.reference_text == "giọng của preset"
    none = intake(
        app_db,
        project,
        app_data_dir,
        [url(BV2)],
        preset_id=p.id,
        voice_override=VoiceOverride(voice_id=None),
    )
    assert voice_of(none).reference_artifact_id is None and voice_of(none).reference_text is None
    picked = intake(
        app_db,
        project,
        app_data_dir,
        [SourceInput(kind="url", value="https://v.douyin.com/iRNBho6/")],
        preset_id=p.id,
        voice_override=VoiceOverride(voice_id=other.id),
    )
    assert voice_of(picked).reference_text == "giọng khác"
    assert picked.batch.applied_preset.voice.reference_text == "giọng khác"


def test_intake_unknown_override_voice_is_a_validation_error(
    app_db, project, make_preset, app_data_dir
):
    from frameflow.api.schemas.batches import VoiceOverride
    from frameflow.domain.types import new_id

    p = make_preset()
    with pytest.raises(ValidationFailed):
        intake(
            app_db,
            project,
            app_data_dir,
            [url(BV)],
            preset_id=p.id,
            voice_override=VoiceOverride(voice_id=new_id()),
        )


def test_intake_voice_override_without_preset_422(app_db, project, app_data_dir):
    from frameflow.api.schemas.batches import VoiceOverride

    with pytest.raises(ValidationFailed):
        intake(
            app_db,
            project,
            app_data_dir,
            [url(BV)],
            voice_override=VoiceOverride(voice_id=None),
        )
