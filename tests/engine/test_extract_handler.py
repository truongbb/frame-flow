import json
from pathlib import Path

import pytest
from extraction_fixtures import (
    FakeAsrBackend,
    FakeOcrBackend,
    TripwireCancel,
    apply_outcome_as_worker,
    enqueue,
    make_handler_ctx,
    register_source_file,
    save_config,
)
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.artifacts import get_artifact, list_artifacts
from frameflow.db.repositories.extractions import (
    get_extraction,
    get_extraction_config,
    insert_extraction,
)
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.segments import get_segment, list_active_segments, update_segment
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.enums import ReviewStatus
from frameflow.domain.extraction import Extraction
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.source import SeparationArtifacts
from frameflow.domain.types import new_id
from frameflow.errors import (
    EditsWouldBeReplaced,
    ErrorCode,
    InvalidStateTransition,
    RevisionConflict,
    SourceHashMismatch,
    SourceNotReady,
)
from frameflow.jobs.handlers import JobCancelled
from frameflow.jobs.service import cancel_job, create_job, enqueue_job, retry_job, start_attempt
from frameflow.media.extraction.backends import AsrCue, OcrResult
from frameflow.media.extraction.service import (
    activate_extraction,
    create_chain_extract_job,
    fail_interrupted_extractions,
)
from frameflow.media.probe import MediaProbe, SubtitleStreamInfo
from media_helpers import generate

pytestmark = pytest.mark.requires_ffmpeg
BOTTOM = {"x": 0.0, "y": 0.8, "width": 1.0, "height": 0.2}


def run(app_db, app_data_dir, setup, job, **handler_kwargs):
    ctx = make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    return ctx, setup.handler(**handler_kwargs)(ctx)


def edited(seg, text):
    return seg.model_copy(
        update={
            "source_text": text,
            "review_status": ReviewStatus.edited,
            "user_edited_at": "2026-12-11T08:00:00.000Z",
            "content_hash": segment_content_hash(text, None, seg.start_ms, seg.end_ms, True),
        }
    )


def downloaded_active(
    app_db, project, source_with_active_set, ffmpeg_tools, make_artifact, tmp_path
):
    from media_fixtures import make_clip

    src, seg = source_with_active_set
    clip = make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=3.0)
    src = register_source_file(app_db, project, src, clip, make_artifact=make_artifact)
    save_config(app_db, src.id, mode="asr")
    return src, seg


@pytest.fixture
def active_source(app_db, project, source_with_active_set, ffmpeg_tools, make_artifact, tmp_path):
    return downloaded_active(
        app_db, project, source_with_active_set, ffmpeg_tools, make_artifact, tmp_path
    )


def test_first_extraction_activates_and_completes(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "你好", 0.9)])
    conn = app_db.connection()
    ext = get_extraction(conn, ext.id)
    src = get_source_video(conn, downloaded_source.id)
    assert out.state == "completed" and out.output_artifact_id == ext.result_artifact_id
    assert ext.status == "complete" and src.active_extraction_id == ext.id
    assert src.editor_revision == downloaded_source.editor_revision + 1
    art = get_artifact(conn, ext.result_artifact_id)
    assert art.path == f"work/{job.id}/attempt-1/extraction.json" and art.kind == "extraction"
    assert art.producer_config_hash == get_job_input(conn, job.id)["resolved_input_hash"]
    assert [s.source_text for s in list_active_segments(conn, ext.id)] == ["你好"]
    assert ext.confidence_summary["asr_input"] == "source"
    assert ext.model_name == "fake-asr-1"


def test_enqueue_extraction_obeys_immediate_job_foreign_key(
    app_db, downloaded_source, extract_setup
):
    assert app_db.connection().execute("PRAGMA foreign_keys").fetchone()[0] == 1
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    conn = app_db.connection()
    assert get_extraction(conn, ext.id).job_id == job.id and get_job(conn, job.id).state == "queued"
    stored = get_job_input(conn, job.id)
    assert stored["resolved_input"]["extraction_id"] == ext.id
    assert job.input_snapshot_hash == stored["resolved_input_hash"]


def test_reextraction_without_edits_replaces_active_set(
    app_db, app_data_dir, active_source, extract_setup
):
    src, seg = active_source
    job, new_ext = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    conn = app_db.connection()
    assert out.state == "completed"
    assert get_source_video(conn, src.id).active_extraction_id == new_ext.id
    assert get_segment(conn, seg.id).source_text == "你好"  # old set untouched


def _edit_active(app_db, src, seg, text="改过的"):
    with app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            src.id,
            expected_editor_revision=src.editor_revision,
            expected_active_extraction_id=src.active_extraction_id,
        )
        update_segment(tx, edited(seg, text))


def test_reextraction_with_user_edits_waits_for_review_and_keeps_active_set(
    app_db, app_data_dir, active_source, extract_setup
):
    src, seg = active_source
    _edit_active(app_db, src, seg)
    job, new_ext = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    conn = app_db.connection()
    now = get_source_video(conn, src.id)
    assert (out.state, out.error_code) == (
        "waiting_review",
        ErrorCode.EXTRACTION_REPLACEMENT_PENDING,
    )
    assert (
        now.active_extraction_id == src.active_extraction_id
        and now.editor_revision == src.editor_revision + 1
    )
    assert get_segment(conn, seg.id).source_text == "改过的"
    assert get_extraction(conn, new_ext.id).status == "complete"


def test_reextraction_preserves_manual_edit_after_status_override(
    app_db, app_data_dir, active_source, extract_setup
):
    src, seg = active_source
    _edit_active(app_db, src, seg)
    with app_db.transaction() as tx:  # later TTS overflow sets needs_review; provenance stays
        update_segment(
            tx,
            get_segment(tx.conn, seg.id).model_copy(
                update={"review_status": ReviewStatus.needs_review}
            ),
        )
    job, _ = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    assert out.error_code == ErrorCode.EXTRACTION_REPLACEMENT_PENDING


def test_retry_waiting_replacement_reuses_same_promoted_segments(
    app_db, app_data_dir, active_source, extract_setup
):
    src, seg = active_source
    _edit_active(app_db, src, seg)
    job, new_ext = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    apply_outcome_as_worker(app_db, job.id, out)
    conn = app_db.connection()
    before = [(s.id, s.start_ms, s.end_ms) for s in list_active_segments(conn, new_ext.id)]
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    _, again = run(
        app_db,
        app_data_dir,
        extract_setup,
        get_job(conn, job.id),
        cues=[AsrCue(0, 500, "不同", 0.9)],
    )
    assert again == out
    assert [(s.id, s.start_ms, s.end_ms) for s in list_active_segments(conn, new_ext.id)] == before
    assert get_source_video(conn, src.id).active_extraction_id == src.active_extraction_id


def test_crash_after_extract_promotion_before_worker_outcome_is_idempotent(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _ctx, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "你好", 0.9)])
    # Worker died before recording the outcome; recovery re-runs the job on a new attempt.
    conn = app_db.connection()
    with app_db.transaction() as tx:
        from frameflow.jobs.service import transition_job

        transition_job(
            tx, job.id, "failed", attempt_state="failed", error_code="SIDECAR_INTERRUPTED"
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    revision = get_source_video(conn, downloaded_source.id).editor_revision
    _, again = run(
        app_db,
        app_data_dir,
        extract_setup,
        get_job(conn, job.id),
        cues=[AsrCue(0, 500, "其他", 0.9)],
    )
    assert again == out
    assert [s.source_text for s in list_active_segments(conn, ext.id)] == ["你好"]
    assert get_source_video(conn, downloaded_source.id).editor_revision == revision


def test_cancelling_waiting_extract_job_keeps_active_set(
    app_db, app_data_dir, active_source, extract_setup
):
    src, seg = active_source
    _edit_active(app_db, src, seg)
    job, new_ext = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    apply_outcome_as_worker(app_db, job.id, out)
    with app_db.transaction() as tx:
        cancel_job(tx, job.id)
    conn = app_db.connection()
    now = get_source_video(conn, src.id)
    assert get_job(conn, job.id).state == "cancelled"
    assert now.active_extraction_id == src.active_extraction_id
    assert [s.id for s in list_active_segments(conn, src.active_extraction_id)] == [seg.id]
    assert get_extraction(conn, new_ext.id).status == "complete"


def test_late_extraction_result_from_cancelled_attempt_is_not_activated(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)

    def cancel_and_restart():
        with app_db.transaction() as tx:
            cancel_job(tx, job.id)
        with app_db.transaction() as tx:
            retry_job(tx, job.id, acknowledge_possible_charge=False)
            start_attempt(tx, job.id)
            from frameflow.db.repositories.extractions import set_extraction_running

            set_extraction_running(tx, ext.id, model_name=None, model_version=None)

    asr = FakeAsrBackend([AsrCue(0, 1000, "旧结果", 0.9)], on_transcribe=cancel_and_restart)
    _, out = run(app_db, app_data_dir, extract_setup, job, asr=asr)
    conn = app_db.connection()
    assert (out.state, out.error_code) == ("failed", ErrorCode.ATTEMPT_FENCED)
    assert get_source_video(conn, downloaded_source.id).active_extraction_id is None
    assert list_active_segments(conn, ext.id) == []
    assert get_extraction(conn, ext.id).status == "running"
    assert len(list_artifacts(conn, downloaded_source.project_id, kind="extraction")) == 1


def test_extract_with_uninstalled_model_fails_without_download(
    app_db, app_data_dir, downloaded_source, fake_registry, ffmpeg_tools
):
    from extraction_fixtures import ExtractSetup

    with app_db.transaction() as tx:
        job = create_chain_extract_job(tx, source_video_id=downloaded_source.id, next_job_id=None)
        enqueue_job(tx, job.id)
    models = fake_registry.models_dir
    before = sorted(models.rglob("*")) if models.exists() else []
    _, out = run(app_db, app_data_dir, ExtractSetup(ffmpeg_tools, fake_registry), job)
    assert (out.state, out.error_code) == ("failed", ErrorCode.MODEL_NOT_INSTALLED)
    assert (sorted(models.rglob("*")) if models.exists() else []) == before


def test_deferred_chain_job_freezes_config_at_first_attempt(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    with app_db.transaction() as tx:
        job = create_chain_extract_job(tx, source_video_id=downloaded_source.id, next_job_id=None)
        enqueue_job(tx, job.id)
    save_config(app_db, downloaded_source.id, mode="asr", sample_fps=3.0)  # revision 2 before start
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "你好", 0.9)])
    conn = app_db.connection()
    stored = get_job_input(conn, job.id)
    assert out.state == "completed" and stored["resolved_input"]["config_revision"] == 2
    ext = get_extraction(conn, stored["resolved_input"]["extraction_id"])
    assert (
        ext.job_id == job.id
        and get_job(conn, job.id).input_snapshot_hash == job.input_snapshot_hash
    )


def test_start_pinned_deferred_job_refuses_a_newer_config(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    """Plan B Start: a deferred extract (separation first) freezes only the revision Start checked."""
    rev = get_extraction_config(app_db.connection(), downloaded_source.id).revision
    with app_db.transaction() as tx:
        pinned = create_chain_extract_job(
            tx, source_video_id=downloaded_source.id, next_job_id=None, expected_config_revision=rev
        )
        enqueue_job(tx, pinned.id)
    save_config(app_db, downloaded_source.id, mode="asr", sample_fps=3.0)  # edited after Start
    _, out = run(app_db, app_data_dir, extract_setup, pinned, cues=[AsrCue(0, 1000, "你好", 0.9)])
    assert (out.state, out.error_code) == ("failed", ErrorCode.DEPENDENCIES_STALE)
    assert get_job_input(app_db.connection(), pinned.id) is None

    rev = get_extraction_config(app_db.connection(), downloaded_source.id).revision
    with app_db.transaction() as tx:
        same = create_chain_extract_job(
            tx, source_video_id=downloaded_source.id, next_job_id=None, expected_config_revision=rev
        )
        enqueue_job(tx, same.id)
    _, out = run(app_db, app_data_dir, extract_setup, same, cues=[AsrCue(0, 1000, "你好", 0.9)])
    stored = get_job_input(app_db.connection(), same.id)
    assert out.state == "completed" and stored["resolved_input"]["config_revision"] == rev


def test_no_content_waits_for_review_without_activation(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[])
    conn = app_db.connection()
    assert (out.state, out.error_code) == ("waiting_review", ErrorCode.EXTRACTION_NO_CONTENT)
    assert get_extraction(conn, ext.id).status == "no_content"
    assert list_artifacts(conn, downloaded_source.project_id, kind="extraction") == []
    assert get_source_video(conn, downloaded_source.id).active_extraction_id is None


def test_image_subtitles_unsupported_outcome(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    save_config(app_db, downloaded_source.id, mode="embedded")
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    pgs = SubtitleStreamInfo(
        index=2,
        subtitle_index=0,
        codec_name="hdmv_pgs_subtitle",
        language="chi",
        title=None,
        kind="image",
    )

    def probe(ffprobe, path, run):
        return MediaProbe(
            format_names=("mp4",),
            duration_ms=3000,
            video=None,
            audio=(),
            subtitle_stream_count=1,
            subtitle_streams=(pgs,),
        )

    _, out = run(app_db, app_data_dir, extract_setup, job, probe=probe)
    assert (out.state, out.error_code) == ("waiting_review", ErrorCode.IMAGE_SUBTITLES_UNSUPPORTED)
    assert get_extraction(app_db.connection(), ext.id).status == "unsupported"


def test_corrupt_media_marks_extraction_failed(
    app_db, app_data_dir, project, make_source_video, make_artifact, extract_setup, tmp_path
):
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(bytes(range(256)) * 64)
    src = register_source_file(
        app_db, project, make_source_video(), junk, make_artifact=make_artifact
    )
    save_config(app_db, src.id, mode="asr")
    job, ext = enqueue(app_db, src, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job)
    assert (out.state, out.error_code) == ("failed", ErrorCode.MEDIA_PROBE_FAILED)
    assert get_extraction(app_db.connection(), ext.id).status == "failed"


def test_tampered_source_file_fails_hash_check(
    app_db, app_data_dir, downloaded_source, project, extract_setup
):
    job, _ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    (Path(project.root_path) / downloaded_source.source_path).write_bytes(b"changed")
    _, out = run(app_db, app_data_dir, extract_setup, job)
    assert (out.state, out.error_code) == ("failed", ErrorCode.SOURCE_HASH_MISMATCH)


def test_cancel_marks_extraction_cancelled_and_promotes_nothing(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    ctx = make_handler_ctx(app_db, job, app_data_dir=app_data_dir, cancel=TripwireCancel(after=1))
    with pytest.raises(JobCancelled):
        extract_setup.handler(cues=[AsrCue(0, 1000, "你好", 0.9)])(ctx)
    conn = app_db.connection()
    got = get_extraction(conn, ext.id)
    assert (got.status, got.error_code) == ("failed", "JOB_CANCELLED")
    assert list_active_segments(conn, ext.id) == []
    assert list_artifacts(conn, downloaded_source.project_id, kind="extraction") == []


def test_low_confidence_segments_flagged_and_summarized(
    app_db, app_data_dir, downloaded_source, extract_setup, project
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, _out = run(
        app_db,
        app_data_dir,
        extract_setup,
        job,
        cues=[AsrCue(0, 1000, "你好", 0.9), AsrCue(1000, 2000, "嗯嗯", 0.3)],
    )
    conn = app_db.connection()
    got = get_extraction(conn, ext.id)
    segs = list_active_segments(conn, ext.id)
    assert [s.review_status for s in segs] == ["untouched", "needs_review"]
    assert got.confidence_summary["low_confidence_count"] == 1 and "low_confidence" in got.warnings
    doc = json.loads(
        (Path(project.root_path) / get_artifact(conn, got.result_artifact_id).path).read_text()
    )
    assert doc["segments"][1]["flags"] == ["low_confidence"]
    assert [s["segment_id"] for s in doc["segments"]] == [s.id for s in segs]


def test_speech_only_end_to_end_uses_vocals_when_separated(
    app_db, app_data_dir, downloaded_source, extract_setup, make_artifact, ffmpeg_tools, tmp_path
):
    vocals_file = tmp_path / "v.wav"
    generate(
        str(ffmpeg_tools.ffmpeg),
        vocals_file,
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=300:duration=3",
        "-ac",
        "2",
    )
    vocals = make_artifact(
        kind="vocals",
        rel_path=f"sources/{downloaded_source.id}/sep/vocals.wav",
        content=vocals_file.read_bytes(),
        source_video_id=downloaded_source.id,
    )
    background = make_artifact(
        kind="background",
        rel_path=f"sources/{downloaded_source.id}/sep/background.wav",
        content=vocals_file.read_bytes(),
        source_video_id=downloaded_source.id,
    )
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            downloaded_source.id,
            separation_artifact_ids=SeparationArtifacts(
                vocals_artifact_id=vocals.id, background_artifact_id=background.id
            ),
        )
    asr = FakeAsrBackend([AsrCue(0, 1000, "你好", 0.9)])
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, asr=asr)
    assert out.state == "completed"
    assert get_extraction(app_db.connection(), ext.id).confidence_summary["asr_input"] == "vocals"


def test_retry_uses_frozen_vocals_after_current_pointer_changes(
    app_db, app_data_dir, downloaded_source, extract_setup, make_artifact, ffmpeg_tools, tmp_path
):
    def stem(name, freq):
        f = tmp_path / f"{name}.wav"
        generate(
            str(ffmpeg_tools.ffmpeg), f, "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=3"
        )
        return make_artifact(
            kind="vocals",
            rel_path=f"sources/{downloaded_source.id}/{name}.wav",
            content=f.read_bytes(),
            source_video_id=downloaded_source.id,
        )

    first, second = stem("v1", 300), stem("v2", 600)
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            downloaded_source.id,
            separation_artifact_ids=SeparationArtifacts(
                vocals_artifact_id=first.id, background_artifact_id=first.id
            ),
        )
    job, _ = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            downloaded_source.id,
            separation_artifact_ids=SeparationArtifacts(
                vocals_artifact_id=second.id, background_artifact_id=second.id
            ),
        )
    stored = get_job_input(app_db.connection(), job.id)
    assert stored["resolved_input"]["asr_input_artifact"]["artifact_id"] == first.id
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "你好", 0.9)])
    assert out.state == "completed"


def test_ocr_end_to_end_with_fake_backend(app_db, app_data_dir, downloaded_source, extract_setup):
    save_config(app_db, downloaded_source.id, mode="ocr", region=BOTTOM, sample_fps=2.0)
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    ocr = FakeOcrBackend([OcrResult("你好", 0.9)] * 2 + [OcrResult("", None)] * 4)
    _, out = run(app_db, app_data_dir, extract_setup, job, ocr=ocr)
    conn = app_db.connection()
    assert out.state == "completed"
    assert [(s.start_ms, s.end_ms, s.source_text) for s in list_active_segments(conn, ext.id)] == [
        (0, 1000, "你好")
    ]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("pending", [True, False])
def test_ocr_activation_moves_the_subtitle_region_to_the_detected_captions(
    enabled, pending, app_db, app_data_dir, downloaded_source, extract_setup, monkeypatch
):
    from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
    from frameflow.domain.render import Mask, MaskKeyframe, RenderSpec, default_render_spec_value
    from frameflow.domain.types import NormalizedRect, new_id
    from frameflow.media.extraction.cues import Cue
    from frameflow.media.extraction.handler import ExtractHandler
    from frameflow.media.extraction.modes import ModeOutcome

    original = NormalizedRect(x=0.1, y=0.6, width=0.8, height=0.1)
    detected = NormalizedRect(x=0.2, y=0.78, width=0.6, height=0.06)
    if pending:
        save_config(app_db, downloaded_source.id, mode="ocr", region=original)
        first_job, first_ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
        _, first_out = run(
            app_db,
            app_data_dir,
            extract_setup,
            first_job,
            ocr=FakeOcrBackend([OcrResult("原字幕", 0.9)] * 2),
        )
        apply_outcome_as_worker(app_db, first_job.id, first_out)
        with app_db.transaction() as tx:
            first = list_active_segments(tx.conn, first_ext.id)[0]
            update_segment(tx, first.model_copy(update={"review_status": ReviewStatus.approved}))
    cover = Mask(id=new_id(), rect=original, mode="blur", blur_radius=12, enabled=enabled)
    spec = default_render_spec_value().model_copy(
        update={
            "subtitle_box": original,
            "subtitle_box_mask_id": cover.id,
            "masks": [cover],
        }
    )
    with app_db.transaction() as tx:
        source = get_source_video(tx.conn, downloaded_source.id)
        upsert_render_spec(
            tx,
            RenderSpec(
                id=new_id(),
                source_video_id=source.id,
                revision=source.editor_revision,
                value=spec,
                updated_at=tx.now_iso,
            ),
        )
    save_config(app_db, downloaded_source.id, mode="ocr", region=original)
    job, extraction = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    monkeypatch.setattr(
        ExtractHandler,
        "_run_mode",
        lambda *args: ModeOutcome(
            "complete",
            (Cue(0, 1000, "字幕"),),
            subtitle_bounds=detected,
            subtitle_keyframes=(MaskKeyframe(start_ms=0, end_ms=1000, rect=detected),),
        ),
    )
    _, out = run(app_db, app_data_dir, extract_setup, job)
    if pending:
        assert out.state == "waiting_review"
        assert (
            get_render_spec(app_db.connection(), downloaded_source.id).value.masks[0].rect
            == original
        )
        apply_outcome_as_worker(app_db, job.id, out)
        with app_db.transaction() as tx:
            source = get_source_video(tx.conn, downloaded_source.id)
            activate_extraction(
                tx,
                project_id=source.project_id,
                source_video_id=source.id,
                extraction_id=extraction.id,
                expected_active_extraction_id=source.active_extraction_id,
                expected_editor_revision=source.editor_revision,
                replace_edited=True,
            )
    else:
        assert out.state == "completed"
    current = get_render_spec(app_db.connection(), downloaded_source.id)
    # One region: the box (where Vietnamese shows) and its blur move onto the captions.
    box = current.value.subtitle_box
    assert box.y < detected.y and box.y + box.height > detected.y + detected.height
    assert box.width >= 0.9
    mask = current.value.masks[0]
    assert mask.id == cover.id and mask.rect == box and mask.enabled == enabled
    assert len(mask.keyframes) == (1 if enabled else 0)
    if enabled:
        assert mask.keyframes[0].rect == detected
        assert (mask.keyframes[0].start_ms, mask.keyframes[0].end_ms) == (0, 1000)
        assert (
            current.revision
            == get_source_video(app_db.connection(), downloaded_source.id).editor_revision
        )


def test_auto_promoted_ocr_with_caption_tracks_still_times_the_cover(
    app_db, app_data_dir, downloaded_source, extract_setup, monkeypatch
):
    """OCR nearly always proposes caption tracks. The dialogue cover must still get its caption
    times at auto-promotion (as manual activation gives it); a box blur without keyframes
    would otherwise be on for the whole video."""
    from frameflow.db.repositories.render_specs import get_render_spec
    from frameflow.domain.render import MaskKeyframe
    from frameflow.domain.types import NormalizedRect
    from frameflow.media.extraction.cues import Cue
    from frameflow.media.extraction.handler import ExtractHandler
    from frameflow.media.extraction.modes import ModeOutcome

    detected = NormalizedRect(x=0.35, y=0.82, width=0.3, height=0.05)
    poster = NormalizedRect(x=0.05, y=0.1, width=0.3, height=0.08)
    save_config(app_db, downloaded_source.id, mode="ocr", region=BOTTOM)
    job, _ = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    track = {"id": "track_2", "rect": poster.model_dump(), "cues": [], "classification": "unknown"}
    monkeypatch.setattr(
        ExtractHandler,
        "_run_mode",
        lambda *args: ModeOutcome(
            "complete",
            (Cue(0, 1000, "字幕"), Cue(2000, 3500, "再见")),
            subtitle_bounds=detected,
            subtitle_keyframes=(
                MaskKeyframe(start_ms=0, end_ms=1000, rect=detected, glyph_height=0.04),
                MaskKeyframe(start_ms=2000, end_ms=3500, rect=detected, glyph_height=0.04),
            ),
            caption_tracks=(track,),
        ),
    )
    _, out = run(app_db, app_data_dir, extract_setup, job)
    assert out.state == "completed"
    spec = get_render_spec(app_db.connection(), downloaded_source.id).value
    cover = next(m for m in spec.masks if m.id == spec.subtitle_box_mask_id)
    assert [(k.start_ms, k.end_ms, k.rect) for k in cover.keyframes] == [
        (0, 1000, detected),
        (2000, 3500, detected),
    ]
    # The poster track waits for AI confirmation: it has no cover of its own.
    assert len(spec.masks) == 1


def test_hybrid_end_to_end_flags_disagreement(
    app_db, app_data_dir, downloaded_source, extract_setup, project
):
    save_config(app_db, downloaded_source.id, mode="hybrid", region=BOTTOM, sample_fps=2.0)
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    ocr = FakeOcrBackend([OcrResult("我们去商店", 0.9)] * 2 + [OcrResult("", None)] * 4)
    _, out = run(
        app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "我们去公园", 0.9)], ocr=ocr
    )
    conn = app_db.connection()
    got = get_extraction(conn, ext.id)
    segs = list_active_segments(conn, ext.id)
    assert out.state == "completed" and segs[0].review_status == "needs_review"
    doc = json.loads(
        (Path(project.root_path) / get_artifact(conn, got.result_artifact_id).path).read_text()
    )
    cand = doc["segments"][0]["candidate"]
    assert (cand["asr_text"], cand["ocr_text"], cand["agrees"]) == (
        "我们去公园",
        "我们去商店",
        False,
    )
    assert got.model_name == "fake-asr-1"


def test_enqueue_extraction_rejects_stale_revision_and_hash(
    app_db, downloaded_source, extract_setup, make_source_video
):
    from frameflow.db.repositories.extractions import get_extraction_config
    from frameflow.media.extraction.service import enqueue_extraction, prepare_extract_input

    conn = app_db.connection()
    cfg = get_extraction_config(conn, downloaded_source.id)
    prepared = prepare_extract_input(conn, downloaded_source, cfg, extract_setup.registry)
    common = {"source_video_id": downloaded_source.id, "prepared_input": prepared}
    with pytest.raises(RevisionConflict) as e, app_db.transaction() as tx:
        enqueue_extraction(
            tx,
            expected_config_revision=cfg.revision + 1,
            source_hash=downloaded_source.source_hash,
            **common,
        )
    assert e.value.details["current_revision"] == cfg.revision
    with pytest.raises(SourceHashMismatch), app_db.transaction() as tx:
        enqueue_extraction(
            tx, expected_config_revision=cfg.revision, source_hash="0" * 64, **common
        )
    not_ready = make_source_video()
    save_config(app_db, not_ready.id, mode="asr")
    with pytest.raises(SourceNotReady):
        prepare_extract_input(
            conn, not_ready, get_extraction_config(conn, not_ready.id), extract_setup.registry
        )


def test_enqueue_extraction_cancels_superseded_waiting_review_job(
    app_db, app_data_dir, downloaded_source, extract_setup
):
    first, _ = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, first, cues=[])
    apply_outcome_as_worker(app_db, first.id, out)
    second, _ = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    conn = app_db.connection()
    assert (get_job(conn, first.id).state, get_job(conn, first.id).step) == (
        "cancelled",
        "superseded",
    )
    assert get_job(conn, second.id).state == "queued"


def _pending_replacement(app_db, app_data_dir, src, seg, extract_setup, next_job_id=None):
    _edit_active(app_db, src, seg)
    job, ext = enqueue(app_db, src, registry=extract_setup.registry, next_job_id=next_job_id)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 900, "新的", 0.9)])
    apply_outcome_as_worker(app_db, job.id, out)
    return job, ext


def test_activate_with_edits_requires_replace_edited(
    app_db, app_data_dir, active_source, extract_setup, project
):
    src, seg = active_source
    job, ext = _pending_replacement(app_db, app_data_dir, src, seg, extract_setup)
    conn = app_db.connection()
    cur = get_source_video(conn, src.id)
    args = {
        "project_id": project.id,
        "source_video_id": src.id,
        "extraction_id": ext.id,
        "expected_active_extraction_id": cur.active_extraction_id,
        "expected_editor_revision": cur.editor_revision,
    }
    with pytest.raises(EditsWouldBeReplaced) as e, app_db.transaction() as tx:
        activate_extraction(tx, replace_edited=False, **args)
    assert e.value.details["edited_segment_ids"] == [seg.id]
    assert get_source_video(conn, src.id).editor_revision == cur.editor_revision
    with app_db.transaction() as tx:
        result = activate_extraction(tx, replace_edited=True, **args)
    assert (
        result.active_extraction_id == ext.id and result.editor_revision == cur.editor_revision + 1
    )
    assert get_job(conn, job.id).state == "completed"


def test_activate_completes_waiting_job_and_enqueues_next(
    app_db, app_data_dir, active_source, extract_setup, project
):
    src, seg = active_source
    with app_db.transaction() as tx:
        nxt = create_job(
            tx,
            kind="translate",
            project_id=src.project_id,
            source_video_id=src.id,
            input_snapshot_hash="b" * 64,
        )
    job, ext = _pending_replacement(
        app_db, app_data_dir, src, seg, extract_setup, next_job_id=nxt.id
    )
    conn = app_db.connection()
    cur = get_source_video(conn, src.id)
    with app_db.transaction() as tx:
        activate_extraction(
            tx,
            project_id=project.id,
            source_video_id=src.id,
            extraction_id=ext.id,
            expected_active_extraction_id=cur.active_extraction_id,
            expected_editor_revision=cur.editor_revision,
            replace_edited=True,
        )
    assert get_job(conn, job.id).state == "completed" and get_job(conn, nxt.id).state == "queued"


def test_activate_no_content_is_manual_fallback_and_stops_chain(
    app_db, app_data_dir, downloaded_source, extract_setup, project
):
    with app_db.transaction() as tx:
        nxt = create_job(
            tx,
            kind="translate",
            project_id=downloaded_source.project_id,
            source_video_id=downloaded_source.id,
            input_snapshot_hash="b" * 64,
        )
    job, ext = enqueue(
        app_db, downloaded_source, registry=extract_setup.registry, next_job_id=nxt.id
    )
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[])
    apply_outcome_as_worker(app_db, job.id, out)
    conn = app_db.connection()
    cur = get_source_video(conn, downloaded_source.id)
    with app_db.transaction() as tx:
        activate_extraction(
            tx,
            project_id=project.id,
            source_video_id=cur.id,
            extraction_id=ext.id,
            expected_active_extraction_id=None,
            expected_editor_revision=cur.editor_revision,
            replace_edited=False,
        )
    assert get_source_video(conn, cur.id).active_extraction_id == ext.id
    assert list_active_segments(conn, ext.id) == []
    assert (get_job(conn, job.id).state, get_job(conn, job.id).step) == (
        "cancelled",
        "manual_fallback",
    )
    assert get_job(conn, nxt.id).state == "created"


def test_activate_rejects_stale_editor_revision_and_bad_targets(
    app_db, app_data_dir, active_source, extract_setup, project
):
    src, seg = active_source
    _, ext = _pending_replacement(app_db, app_data_dir, src, seg, extract_setup)
    cur = get_source_video(app_db.connection(), src.id)
    args = {
        "project_id": project.id,
        "source_video_id": src.id,
        "expected_active_extraction_id": cur.active_extraction_id,
        "replace_edited": True,
    }
    with pytest.raises(RevisionConflict), app_db.transaction() as tx:
        activate_extraction(
            tx, extraction_id=ext.id, expected_editor_revision=cur.editor_revision - 1, **args
        )
    with pytest.raises(InvalidStateTransition), app_db.transaction() as tx:
        activate_extraction(
            tx,
            extraction_id=cur.active_extraction_id,
            expected_editor_revision=cur.editor_revision,
            **args,
        )


def test_fail_interrupted_extractions(app_context, app_db, make_source_video):
    src = make_source_video()
    with app_db.transaction() as tx:
        rows = {}
        for status in ("running", "queued"):
            rows[status] = insert_extraction(
                tx,
                Extraction(
                    id=new_id(),
                    source_video_id=src.id,
                    mode="asr",
                    config_revision=1,
                    status=status,
                    created_at=tx.now_iso,
                ),
            )
    fail_interrupted_extractions(app_context)
    conn = app_db.connection()
    got = get_extraction(conn, rows["running"].id)
    assert (got.status, got.error_code) == ("failed", "SIDECAR_INTERRUPTED")
    assert get_extraction(conn, rows["queued"].id).status == "queued"


@pytest.mark.parametrize("damage", ["delete", "modify"])
def test_retry_after_promotion_fails_when_result_file_is_missing(
    app_db, app_data_dir, downloaded_source, extract_setup, project, damage
):
    from frameflow.jobs.service import transition_job

    job, _ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    _, out = run(app_db, app_data_dir, extract_setup, job, cues=[AsrCue(0, 1000, "你好", 0.9)])
    conn = app_db.connection()
    result = Path(project.root_path) / get_artifact(conn, out.output_artifact_id).path
    if damage == "delete":
        result.unlink()
    else:
        result.write_bytes(b"{}")
    with app_db.transaction() as tx:
        transition_job(
            tx, job.id, "failed", attempt_state="failed", error_code="SIDECAR_INTERRUPTED"
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    _, again = run(
        app_db,
        app_data_dir,
        extract_setup,
        get_job(conn, job.id),
        cues=[AsrCue(0, 500, "其他", 0.9)],
    )
    assert (again.state, again.error_code) == ("failed", ErrorCode.ARTIFACT_MISSING)
