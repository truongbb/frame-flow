from pathlib import Path

import pytest
from extraction_fixtures import (
    FakeSeparationBackend,
    TripwireCancel,
    apply_outcome_as_worker,
    fake_backends,
    install_fake_model,
    make_handler_ctx,
    register_source_file,
)
from frameflow.db.repositories.artifacts import get_artifact, list_artifacts
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.sources import get_source_video, update_source_video
from frameflow.domain.enums import SeparationPolicy
from frameflow.errors import ErrorCode
from frameflow.jobs.handlers import JobCancelled
from frameflow.jobs.service import (
    cancel_job,
    enqueue_job,
    retry_job,
    start_attempt,
    transition_job,
)
from frameflow.media.audio import WavInfo, wav_info
from frameflow.media.separation.handler import SeparateHandler
from frameflow.media.separation.service import create_separate_job, enqueue_separation
from media_fixtures import make_clip

pytestmark = pytest.mark.requires_ffmpeg


@pytest.fixture
def clip_source(app_db, project, make_source_video, make_artifact, ffmpeg_tools, tmp_path_factory):
    def make(**clip_kwargs):
        clip = make_clip(
            ffmpeg_tools, tmp_path_factory.mktemp("sep") / "c.mkv", duration_s=2.0, **clip_kwargs
        )
        return register_source_file(
            app_db,
            project,
            make_source_video(duration_ms=2000),
            clip,
            make_artifact=make_artifact,
            name="original.mkv",
        )

    return make


@pytest.fixture
def sep_registry(fake_registry, app_data_dir):
    install_fake_model(fake_registry, "fake-sep-1", app_data_dir=app_data_dir)
    return fake_registry


def handler(ffmpeg_tools, registry, backend=None, **kw):
    return SeparateHandler(
        tools=ffmpeg_tools,
        registry=registry,
        backends=fake_backends(separation=backend or FakeSeparationBackend()),
        **kw,
    )


def queued(app_db, source, **kw):
    with app_db.transaction() as tx:
        return enqueue_separation(
            tx,
            source=source,
            model_id=kw.get("model_id"),
            music_stream_index=kw.get("music_stream_index"),
        )


def go(app_db, app_data_dir, job, h, cancel=None):
    ctx = make_handler_ctx(app_db, job, app_data_dir=app_data_dir, cancel=cancel)
    return ctx, h(ctx)


def stems(app_db, source_id):
    return get_source_video(app_db.connection(), source_id).separation_artifact_ids


def test_separation_stems_match_source_sample_rate_and_count(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools, project
):
    src = clip_source(audio="tone", sample_rate=48000)
    job = queued(app_db, src)
    _, out = go(
        app_db,
        app_data_dir,
        job,
        handler(
            ffmpeg_tools, sep_registry, FakeSeparationBackend(sample_rate=44100, extra_frames=300)
        ),
    )
    ids = stems(app_db, src.id)
    assert out.state == "completed" and out.output_artifact_id == ids.background_artifact_id
    for aid, kind in (
        (ids.vocals_artifact_id, "vocals"),
        (ids.background_artifact_id, "background"),
    ):
        art = get_artifact(app_db.connection(), aid)
        assert art.kind == kind and art.producer_step == "separate"
        assert art.path.startswith(f"work/{job.id}/attempt-1/separation/")
        assert wav_info(Path(project.root_path) / art.path) == WavInfo(
            sample_rate=48000, channels=2, frames=96000
        )


def test_truncated_stem_fails_separation_output_invalid(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source()
    job = queued(app_db, src)
    _, out = go(
        app_db,
        app_data_dir,
        job,
        handler(ffmpeg_tools, sep_registry, FakeSeparationBackend(truncate_to=22050)),
    )
    assert (out.state, out.error_code) == ("failed", ErrorCode.SEPARATION_OUTPUT_INVALID)
    assert stems(app_db, src.id) is None
    assert list_artifacts(app_db.connection(), src.project_id, kind="vocals") == []


def test_chain_separation_created_before_download_freezes_source_once(
    app_db,
    app_data_dir,
    project,
    make_source_video,
    make_artifact,
    sep_registry,
    ffmpeg_tools,
    tmp_path,
):
    src = make_source_video(duration_ms=2000)
    with app_db.transaction() as tx:
        job = create_separate_job(tx, source_video_id=src.id, policy=SeparationPolicy.auto)
        enqueue_job(tx, job.id)
    sentinel = job.input_snapshot_hash
    assert "resolved_input" not in get_job_input(app_db.connection(), job.id)
    clip = make_clip(ffmpeg_tools, tmp_path / "c.mkv", duration_s=2.0)
    src = register_source_file(
        app_db, project, src, clip, make_artifact=make_artifact, name="original.mkv"
    )
    _, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, sep_registry))
    stored = get_job_input(app_db.connection(), job.id)
    assert out.state == "completed"
    assert get_job(app_db.connection(), job.id).input_snapshot_hash == sentinel
    assert stored["resolved_input"]["source_hash"] == src.source_hash
    assert stored["resolved_input"]["model"]["model_id"] == "fake-sep-1"
    assert stored["resolved_input_hash"] != sentinel


def test_separation_retry_after_commit_returns_same_artifact_ids_without_reprocessing(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source()
    job = queued(app_db, src)
    backend = FakeSeparationBackend()
    _, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, sep_registry, backend))
    before = stems(app_db, src.id)
    # The worker died after promotion, before recording the outcome; recovery retries.
    with app_db.transaction() as tx:
        transition_job(
            tx, job.id, "failed", attempt_state="failed", error_code="SIDECAR_INTERRUPTED"
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    _, again = go(
        app_db,
        app_data_dir,
        get_job(app_db.connection(), job.id),
        handler(ffmpeg_tools, sep_registry, backend),
    )
    assert again == out and len(backend.calls) == 1 and stems(app_db, src.id) == before


def test_separation_retry_keeps_frozen_source_and_fails_on_changed_media(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools, project
):
    src = clip_source()
    job = queued(app_db, src)
    _, out = go(
        app_db,
        app_data_dir,
        job,
        handler(ffmpeg_tools, sep_registry, FakeSeparationBackend(truncate_to=10)),
    )
    apply_outcome_as_worker(app_db, job.id, out)
    pinned = get_job_input(app_db.connection(), job.id)["resolved_input"]
    (Path(project.root_path) / src.source_path).write_bytes(b"replaced")
    with app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    _, again = go(
        app_db,
        app_data_dir,
        get_job(app_db.connection(), job.id),
        handler(ffmpeg_tools, sep_registry),
    )
    assert (again.state, again.error_code) == ("failed", ErrorCode.SOURCE_HASH_MISMATCH)
    assert get_job_input(app_db.connection(), job.id)["resolved_input"] == pinned
    assert stems(app_db, src.id) is None


def test_existing_music_track_registered_as_background_without_model(
    app_db, app_data_dir, clip_source, fake_registry, ffmpeg_tools, project
):
    src = clip_source(music_track=True)
    with app_db.transaction() as tx:
        job = create_separate_job(tx, source_video_id=src.id, policy=SeparationPolicy.auto)
        enqueue_job(tx, job.id)
    backend = FakeSeparationBackend()
    _, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, fake_registry, backend))
    ids = stems(app_db, src.id)
    assert out.state == "completed" and ids.vocals_artifact_id is None and backend.calls == []
    info = wav_info(
        Path(project.root_path) / get_artifact(app_db.connection(), ids.background_artifact_id).path
    )
    assert (info.sample_rate, info.frames) == (48000, 96000)


def test_separation_no_audio_required_fails(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source(audio=None)
    _, out = go(app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, sep_registry))
    assert (out.state, out.error_code) == ("failed", ErrorCode.NO_AUDIO_STREAM)


def test_separation_no_audio_under_auto_policy_completes_without_artifacts(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source(audio=None)
    with app_db.transaction() as tx:
        job = create_separate_job(tx, source_video_id=src.id, policy=SeparationPolicy.auto)
        enqueue_job(tx, job.id)
    ctx, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, sep_registry))
    assert out.state == "completed" and out.output_artifact_id is None
    assert (1.0, "skipped_no_audio") in ctx.progress_calls
    assert stems(app_db, src.id) is None
    assert get_job_input(app_db.connection(), job.id)["promotion_outcome"]["state"] == "completed"


def test_separation_with_uninstalled_model_fails_without_download(
    app_db, app_data_dir, clip_source, fake_registry, ffmpeg_tools
):
    src = clip_source()
    _, out = go(app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, fake_registry))
    assert (out.state, out.error_code) == ("failed", ErrorCode.MODEL_NOT_INSTALLED)
    assert not fake_registry.models_dir.exists() or not any(fake_registry.models_dir.iterdir())


def test_separation_cancel_registers_nothing(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source()
    job = queued(app_db, src)
    with pytest.raises(JobCancelled):
        go(
            app_db,
            app_data_dir,
            job,
            handler(ffmpeg_tools, sep_registry),
            cancel=TripwireCancel(after=1),
        )
    conn = app_db.connection()
    assert list_artifacts(conn, src.project_id, kind="vocals") == []
    assert list_artifacts(conn, src.project_id, kind="background") == []


def test_late_separation_result_kept_as_cache_only(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source()
    job = queued(app_db, src)
    backend = FakeSeparationBackend()

    class Restarting(FakeSeparationBackend):
        def separate(self, wav, out_dir, *, cancel, progress):
            result = backend.separate(wav, out_dir, cancel=cancel, progress=progress)
            with app_db.transaction() as tx:
                cancel_job(tx, job.id)
            with app_db.transaction() as tx:
                retry_job(tx, job.id, acknowledge_possible_charge=False)
                start_attempt(tx, job.id)
            return result

    _, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, sep_registry, Restarting()))
    conn = app_db.connection()
    assert (out.state, out.error_code) == ("failed", ErrorCode.ATTEMPT_FENCED)
    assert stems(app_db, src.id) is None
    assert len(list_artifacts(conn, src.project_id, kind="background")) == 1
    assert get_job_input(conn, job.id).get("promotion_outcome") is None


def test_reseparation_keeps_previous_artifacts(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    src = clip_source()
    _, first = go(app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, sep_registry))
    old = stems(app_db, src.id)
    _, second = go(app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, sep_registry))
    new = stems(app_db, src.id)
    conn = app_db.connection()
    assert new.background_artifact_id != old.background_artifact_id
    assert get_artifact(conn, old.vocals_artifact_id).status == "ready"
    assert get_artifact(conn, old.background_artifact_id).status == "ready"
    _ = (first, second, update_source_video)


def test_multichannel_dialogue_is_downmixed_to_stereo_for_the_model(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    import wave

    src = clip_source(audio_channels=6)
    seen: list[int] = []

    class Recording(FakeSeparationBackend):
        def separate(self, wav, out_dir, *, cancel, progress):
            with wave.open(str(wav), "rb") as w:
                seen.append(w.getnchannels())
            return super().separate(wav, out_dir, cancel=cancel, progress=progress)

    _, out = go(
        app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, sep_registry, Recording())
    )
    assert out.state == "completed" and seen == [2]


def test_separation_retry_after_commit_fails_when_a_stem_was_modified(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools, project
):
    src = clip_source()
    job = queued(app_db, src)
    _, out = go(app_db, app_data_dir, job, handler(ffmpeg_tools, sep_registry))
    assert out.state == "completed"
    vocals = get_artifact(app_db.connection(), stems(app_db, src.id).vocals_artifact_id)
    path = Path(project.root_path) / vocals.path
    data = bytearray(path.read_bytes())
    data[-1] ^= 0xFF  # same size, different bytes
    path.write_bytes(bytes(data))
    with app_db.transaction() as tx:
        transition_job(
            tx, job.id, "failed", attempt_state="failed", error_code="SIDECAR_INTERRUPTED"
        )
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    _, again = go(
        app_db,
        app_data_dir,
        get_job(app_db.connection(), job.id),
        handler(ffmpeg_tools, sep_registry),
    )
    assert (again.state, again.error_code) == ("failed", ErrorCode.ARTIFACT_MISSING)


def test_mono_dialogue_reaches_the_model_unmixed(
    app_db, app_data_dir, clip_source, sep_registry, ffmpeg_tools
):
    # FFmpeg's mono->stereo upmix lowers each channel by 3 dB; the adapter duplicates
    # mono at unity gain instead, so mono must reach the backend as mono.
    import wave

    src = clip_source()
    seen: list[int] = []

    class Recording(FakeSeparationBackend):
        def separate(self, wav, out_dir, *, cancel, progress):
            with wave.open(str(wav), "rb") as w:
                seen.append(w.getnchannels())
            return super().separate(wav, out_dir, cancel=cancel, progress=progress)

    _, out = go(
        app_db, app_data_dir, queued(app_db, src), handler(ffmpeg_tools, sep_registry, Recording())
    )
    assert out.state == "completed" and seen == [1]
