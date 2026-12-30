"""Saved mixer gains must reach immutable snapshots and real FFmpeg audio output."""

from __future__ import annotations

import array
import math
import sys

import pytest
from frameflow.api.schemas.editor import EditorSaveRequest
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.render_specs import get_render_spec
from frameflow.db.repositories.sources import get_source_video
from frameflow.media.probe import probe_media
from frameflow.media.render.execute import render_config_hash
from frameflow.media.render.plan import RenderInputs, _audio_graph, build_render_plan
from frameflow.services.editor.save import save_editor_draft
from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
from media_helpers import generate, plain_run
from render_fixtures import RENDERER


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize("field", ["original_volume", "voice_volume"])
def test_saved_gains_change_real_audio_rms_and_do_not_reuse_the_prior_mix(
    app_db, project, render_ready_source, ffmpeg_tools, tmp_path, field,
):
    ffmpeg, ffprobe = ffmpeg_tools.require()
    source_id = render_ready_source.source.id
    source_file = tmp_path / "source.mp4"
    # Separate frequencies keep these synthetic tracks independent of real speech or music.
    generate(str(ffmpeg), source_file, "-f", "lavfi", "-i", "color=s=64x64:d=1",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264",
             "-c:a", "aac", "-shortest")
    voice_file = tmp_path / "voice.wav"
    generate(str(ffmpeg), voice_file, "-f", "lavfi", "-i", "sine=frequency=880:duration=1",
             "-c:a", "pcm_s16le")
    probe = probe_media(ffprobe, source_file, plain_run)
    prepared = prepare_render_inputs(app_db, project)
    snapshots = []
    levels = []
    for gain in (0.25, 1.5):
        source = get_source_video(app_db.connection(), source_id)
        spec = get_render_spec(app_db.connection(), source_id).value
        audio = spec.audio.model_copy(update={"original_volume": 0, "voice_volume": 0, field: gain})
        save_editor_draft(
            app_db, project=project, source_id=source_id,
            request=EditorSaveRequest(
                expected_editor_revision=source.editor_revision,
                expected_active_extraction_id=source.active_extraction_id,
                commands=[], render_spec=spec.model_copy(update={"audio": audio}),
            ),
        )
        current = get_source_video(app_db.connection(), source_id)
        with app_db.transaction() as tx:
            snapshot, _ = create_render_snapshot_and_job(
                tx, project=project, source_id=source_id,
                expected_editor_revision=current.editor_revision, voice_artifact_ids=None,
                purpose="final", prepared=prepared, renderer=RENDERER,
            )
        snapshots.append(snapshot)
        assert getattr(snapshot.body.render_spec.audio, field) == gain
        plan = build_render_plan(
            snapshot.body, probe=probe,
            inputs=RenderInputs(source="source.mp4", voice_track="voice.wav", background=None,
                                vocals=None, watermark_images={}, ass_name="unused.ass",
                                fonts_dir="fonts", font_file="font.ttf", watermark_text_files={}),
            preview=False,
        )
        raw = plain_run([
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-i", str(source_file),
            "-i", str(voice_file), "-filter_complex", ";".join(_audio_graph(plan)),
            "-map", "[aout]", "-f", "f32le", "-acodec", "pcm_f32le", "-",
        ])
        assert raw.returncode == 0, raw.stderr.decode(errors="replace")
        samples = array.array("f", raw.stdout)
        if sys.byteorder != "little":
            samples.byteswap()
        levels.append(math.sqrt(sum(s * s for s in samples) / len(samples)))
    assert levels[1] / levels[0] == pytest.approx(6, rel=0.02)
    assert snapshots[0].canonical_sha256 != snapshots[1].canonical_sha256
    assert render_config_hash(snapshots[0], "final") != render_config_hash(snapshots[1], "final")


@pytest.mark.requires_ffmpeg
def test_render_audio_audit_correlates_the_snapshot_without_logging_paths_or_text(
    app_db, project, project_root, render_ready_source, worker_with_render, full_render, caplog,
):
    caplog.set_level("INFO", logger="frameflow.media.render.execute")
    source = get_source_video(app_db.connection(), render_ready_source.source.id)
    prepared = prepare_render_inputs(app_db, project)
    with app_db.transaction() as tx:
        snapshot, job = create_render_snapshot_and_job(
            tx, project=project, source_id=source.id,
            expected_editor_revision=source.editor_revision, voice_artifact_ids=None,
            purpose="final", prepared=prepared, renderer=RENDERER,
        )
    worker_with_render.run_once()
    assert get_job(app_db.connection(), job.id).state == "completed"
    assert f"source_id={source.id}" in caplog.text and f"snapshot_id={snapshot.id}" in caplog.text
    assert "original_gain=" in caplog.text and "voice_gain=" in caplog.text
    assert "roles=original:" in caplog.text
    assert str(project_root) not in caplog.text
    assert "Xin chào" not in caplog.text
