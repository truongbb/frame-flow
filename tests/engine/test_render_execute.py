"""Real-FFmpeg render tests (libx264, tiny generated media).

Tests taking ``full_render`` need libass/freetype (``subtitles``/``drawtext``); under an FFmpeg
build without them they skip with that reason. Run them with FRAMEFLOW_FFMPEG_DIR pointing at
a full build (for example /opt/homebrew/opt/ffmpeg-full/bin).
"""

from __future__ import annotations

import io
import json
import subprocess
import threading
import time

import psutil
import pytest
from frameflow.db.editor_revision import bump_editor_revision
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.db.repositories.job_inputs import get_job_input, set_job_input
from frameflow.db.repositories.jobs import get_job, list_job_attempts
from frameflow.db.repositories.render_specs import get_render_spec, upsert_render_spec
from frameflow.db.repositories.segments import get_segment, update_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobAttemptState, JobState
from frameflow.domain.hashing import sha256_json
from frameflow.domain.render import Mask, Transform, Watermark
from frameflow.domain.segment import segment_content_hash
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.errors import DependenciesStale, ErrorCode
from frameflow.jobs.service import cancel_job, create_job, enqueue_job, retry_job, transition_job
from frameflow.media.probe import probe_media
from frameflow.media.render import execute as execute_module
from frameflow.media.render.execute import RenderRuntime
from frameflow.media.render.handlers import make_preview_render_handler
from frameflow.media.render.plan import WatermarkTextStep
from frameflow.services.render import create_render_snapshot_and_job, prepare_render_inputs
from media_helpers import plain_run
from render_fixtures import RENDERER, build_render_ready_source, build_voices, stale_voice

pytestmark = pytest.mark.requires_ffmpeg


def test_legacy_snapshot_replays_exact_stored_canonical_bytes(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    from frameflow.db.repositories.snapshots import get_render_snapshot
    from frameflow.domain.hashing import canonical_json, sha256_bytes

    original, pending = enqueue(app_db, project, render_ready_source.source)
    raw = json.loads(
        app_db.connection()
        .execute("SELECT body_json FROM render_snapshots WHERE id=?", (original.id,))
        .fetchone()[0]
    )
    del raw["render_spec"]["transform"]["mirror"]
    canonical = canonical_json(raw)
    legacy_id = new_id()
    with app_db.transaction() as tx:
        cancel_job(tx, pending.id)
        tx.conn.execute(
            "INSERT INTO render_snapshots SELECT ?,project_id,source_video_id,schema_version,?,?,created_at FROM render_snapshots WHERE id=?",
            (legacy_id, canonical.decode(), sha256_bytes(canonical), original.id),
        )
        job = create_job(
            tx,
            kind="render",
            project_id=project.id,
            source_video_id=render_ready_source.source.id,
            input_snapshot_hash=sha256_bytes(canonical),
        )
        set_job_input(tx, job.id, {"snapshot_id": legacy_id, "purpose": "final"})
        enqueue_job(tx, job.id)
    worker_with_render.run_once()
    completed = get_job(app_db.connection(), job.id)
    assert completed.state == "completed", completed.error_detail
    restored = get_render_snapshot(app_db.connection(), legacy_id)
    assert restored.canonical_bytes == canonical
    assert canonical_json(restored.body) != canonical
    assert (project_root / "snapshots" / f"{legacy_id}.json").read_bytes() == canonical
    manifest = json.loads(
        (
            out_dir(project_root, render_ready_source.source.id, legacy_id) / "manifest.json"
        ).read_text()
    )
    assert manifest["snapshot_id"] == legacy_id
    assert manifest["snapshot_sha256"] == sha256_bytes(canonical)
    published = next(
        artifact
        for artifact in list_artifacts(app_db.connection(), project.id)
        if artifact.path == f"snapshots/{legacy_id}.json"
    )
    assert published.sha256 == sha256_bytes(canonical)
    assert published.size_bytes == len(canonical)


class CrashForTest(BaseException):
    """Escapes run_handler like a process crash would."""


def enqueue(db, project, src, purpose="final"):
    prepared = prepare_render_inputs(db, project)
    current = get_source_video(db.connection(), src.id)
    with db.transaction() as tx:
        return create_render_snapshot_and_job(
            tx,
            project=project,
            source_id=src.id,
            expected_editor_revision=current.editor_revision,
            voice_artifact_ids=None,
            purpose=purpose,
            prepared=prepared,
            renderer=RENDERER,
        )


def enqueue_and_run(db, worker, project, src, purpose="final"):
    snap, job = enqueue(db, project, src, purpose)
    worker.run_once()
    return snap, get_job(db.connection(), job.id)


def edit_spec(db, src_id, **value_updates):
    with db.transaction() as tx:
        revision = bump_editor_revision(tx, src_id)
        spec = get_render_spec(tx.conn, src_id)
        upsert_render_spec(
            tx,
            spec.model_copy(
                update={"revision": revision, "value": spec.value.model_copy(update=value_updates)}
            ),
        )


def edit_segment(db, segment_id, **fields):
    with db.transaction() as tx:
        s = get_segment(tx.conn, segment_id)
        values = {**s.model_dump(), **fields}
        values["content_hash"] = segment_content_hash(
            values["source_text"],
            values["translated_text"],
            values["start_ms"],
            values["end_ms"],
            values["voice_enabled"],
        )
        update_segment(tx, type(s).model_validate(values))
        bump_editor_revision(tx, s.source_video_id)


def retranslate(db, project, r, index, text):
    edit_segment(db, r.segments[index].id, translated_text=text)
    build_voices(db, project, r.source.id)


def out_dir(project_root, src_id, snap_id, n=1):
    return project_root / "outputs" / src_id / snap_id / str(n)


def probe(tools, path):
    _, ffprobe = tools.require()
    return probe_media(ffprobe, path, plain_run)


def frame_rgb(tools, path, at_s, size):
    ffmpeg, _ = tools.require()
    cp = subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-ss",
            f"{at_s}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    w, h = size
    assert len(cp.stdout) == w * h * 3
    return cp.stdout, w


def pixel(frame, x, y):
    data, w = frame
    i = (y * w + x) * 3
    return tuple(data[i : i + 3])


def bright(px):
    return sum(px) / 3 > 200


def dark(px):
    return sum(px) / 3 < 50


def png(size, halves=False):
    from PIL import Image

    img = Image.new("RGBA", size, (0, 0, 0, 255))
    if halves:
        for x in range(size[0] // 2, size[0]):
            for y in range(size[1]):
                img.putpixel((x, y), (255, 255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_final_render_produces_validated_outputs(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    src = render_ready_source.source
    snap, job = enqueue_and_run(app_db, worker_with_render, project, src)
    assert job.state == "completed", job.error_detail
    out = out_dir(project_root, src.id, snap.id)
    assert {p.name for p in out.iterdir()} == {"video.mp4", "vi.srt", "vi.vtt", "manifest.json"}
    m = json.loads((out / "manifest.json").read_text())
    assert m["snapshot_sha256"] == snap.canonical_sha256 and set(m["outputs"]) == {
        "video.mp4",
        "vi.srt",
        "vi.vtt",
    }
    assert m["renderer"]["encoder"] == "libx264" and m["schema_version"] == 1
    assert not list((project_root / "work" / job.id / "attempt-1").glob("*.partial.*"))
    info = probe(full_render.tools, out / "video.mp4")
    assert (info.display_width, info.display_height) == (180, 320)
    assert abs(info.duration_ms - 4000) <= 100 and info.audio[0].codec_name == "aac"
    snap_file = project_root / "snapshots" / f"{snap.id}.json"
    assert sha256_json(json.loads(snap_file.read_text())) == snap.canonical_sha256
    kinds = sorted(
        a.kind
        for a in list_artifacts(app_db.connection(), project.id)
        if a.path.startswith(("outputs/", "snapshots/"))
    )
    assert kinds == ["manifest", "render", "snapshot", "subtitle", "subtitle"]
    assert job.output_artifact_id is not None


def test_queued_render_uses_snapshot_after_edits(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    r = render_ready_source
    snap, job = enqueue(app_db, project, r.source)
    edit_segment(app_db, r.segments[0].id, translated_text="Đã sửa")
    spec = get_render_spec(app_db.connection(), r.source.id)
    edit_spec(
        app_db,
        r.source.id,
        subtitle_style=spec.value.subtitle_style.model_copy(update={"font_size_px": 20}),
        transform=spec.value.transform.model_copy(update={"speed": 2.0}),
    )
    worker_with_render.run_once()
    assert get_job(app_db.connection(), job.id).state == "completed"
    srt = (out_dir(project_root, r.source.id, snap.id) / "vi.srt").read_text()
    assert "Xin chào" in srt and "Đã sửa" not in srt and "00:00:01,500" in srt


def test_speed_two_halves_duration_and_srt(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    r = render_ready_source
    edit_spec(
        app_db, r.source.id, transform=Transform(target_width=180, target_height=320, speed=2.0)
    )
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    out = out_dir(project_root, r.source.id, snap.id)
    assert abs(probe(full_render.tools, out / "video.mp4").duration_ms - 2000) <= 100
    srt = (out / "vi.srt").read_text()
    assert "00:00:01,000 --> 00:00:01,750" in srt


def test_combined_geometry_on_labelled_quadrants(
    app_db,
    worker_with_render,
    project,
    project_root,
    render_ready_source,
    make_artifact,
    full_render,
):
    # quadrants: TL red, TR green, BL blue, BR black (320x240).
    r = render_ready_source
    image = make_artifact(
        kind="watermark", rel_path="assets/halves.png", content=png((40, 10), halves=True)
    )
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(
            crop_preset="custom",
            crop_rect=NormalizedRect(x=0.5, y=0, width=0.5, height=1),
            target_width=160,
            target_height=240,
            mirror=True,
            speed=2.0,
        ),
        # White mask over the right half of TR (source space, before crop and mirror).
        masks=[
            Mask(
                id=new_id(),
                rect=NormalizedRect(x=0.75, y=0, width=0.25, height=0.5),
                mode="solid",
                fill_rgba="#FFFFFFFF",
            )
        ],
        watermarks=[
            Watermark(
                id=new_id(),
                kind="image",
                image_artifact_id=image.id,
                rect=NormalizedRect(x=0.25, y=0.6, width=0.5, height=0.1),
            )
        ],
    )
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    assert abs(probe(full_render.tools, video).duration_ms - 2000) <= 100
    # output 0.9 s = source 1.8 s: between the two cues, so no subtitle is drawn.
    frame = frame_rgb(full_render.tools, video, 0.9, (160, 240))
    assert bright(pixel(frame, 30, 40))  # mask moved to the left by the mirror
    tl = pixel(frame, 130, 40)
    assert tl[1] > 200 and tl[0] < 60 and tl[2] < 60  # unmasked green on the right
    assert dark(pixel(frame, 30, 210)) and dark(pixel(frame, 130, 210))  # former BR black
    # watermark at x 40..120, y 144..168: left half dark, right half bright (not mirrored)
    assert dark(pixel(frame, 55, 156)) and bright(pixel(frame, 105, 156))


def test_rotated_source_mask_lands_in_display_coordinates(
    app_db, worker_with_render, project, project_root, make_media, bundled_test_font, full_render
):
    r = build_render_ready_source(app_db, project, make_media("rotated", seconds=4))
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(target_width=240, target_height=320),
        masks=[
            Mask(
                id=new_id(),
                rect=NormalizedRect(x=0, y=0, width=1, height=0.5),
                mode="solid",
                fill_rgba="#FFFFFFFF",
            )
        ],
    )
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    frame = frame_rgb(full_render.tools, video, 1.8, (240, 320))
    for x in (20, 120, 220):
        for y in (20, 80, 140):
            assert bright(pixel(frame, x, y)), (x, y)
    assert not all(bright(pixel(frame, x, y)) for x in (20, 120, 220) for y in (200, 240))


def test_render_unicode_root_and_hostile_text(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render, monkeypatch
):
    r = render_ready_source
    hostile = 'Nói: "{\\b1}a\\N" C:\\x --> <b>'
    retranslate(app_db, project, r, 0, hostile)
    edit_spec(
        app_db,
        r.source.id,
        watermarks=[
            Watermark(
                id=new_id(),
                kind="text",
                text='a:b\\c"d',
                rect=NormalizedRect(x=0.05, y=0.05, width=0.5, height=0.08),
            )
        ],
    )
    argvs = []
    original = execute_module.compile_ffmpeg_argv

    def spy(*a, **kw):
        argv = original(*a, **kw)
        argvs.append(argv)
        return argv

    monkeypatch.setattr(execute_module, "compile_ffmpeg_argv", spy)
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert "Dự án thử" in str(project_root)
    assert job.state == "completed", job.error_detail
    srt = (out_dir(project_root, r.source.id, snap.id) / "vi.srt").read_text(encoding="utf-8")
    assert hostile in srt
    ass = (project_root / "work" / job.id / "attempt-1" / "subtitles" / "vi.ass").read_text("utf-8")
    assert "{" not in ass
    graph = argvs[0][argvs[0].index("-filter_complex") + 1]
    assert str(project_root) not in graph and "Dự án" not in graph
    assert all(str(project_root) not in a for a in argvs[0][1:])


def test_trim_zoom_mirror_and_added_music_in_a_real_export(
    app_db, worker_with_render, project, project_root, make_media, make_artifact, bundled_test_font, full_render
):
    from frameflow.domain.render import AudioMix

    r = build_render_ready_source(app_db, project, make_media("quadrants", seconds=4))
    artifact = make_artifact(kind="music", rel_path="assets/song.wav", content=make_media("tone", seconds=1.0))
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(
            target_width=240, target_height=320, speed=2, zoom=0.5, mirror=True, trim_start_ms=1000, trim_end_ms=3000
        ),
        audio=AudioMix(original_volume=0, music_artifact_id=artifact.id, music_name="song.wav", music_volume=1),
    )
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    out = out_dir(project_root, r.source.id, snap.id)
    info = probe(full_render.tools, out / "video.mp4")
    assert abs(info.duration_ms - 1000) <= 100 and len(info.audio) == 1
    frame = frame_rgb(full_render.tools, out / "video.mp4", 0.1, (240, 320))
    assert max(pixel(frame, 10, 10)) < 30  # zoomed out: black around the picture
    manifest = json.loads((out / "manifest.json").read_text())
    assert [m["artifact_id"] for m in manifest["music"]] == [artifact.id]
    assert manifest["trim"] == {"start_ms": 1000, "end_ms": 3000}


def test_no_original_audio_renders_with_voice(
    app_db, worker_with_render, project, project_root, make_media, bundled_test_font, full_render
):
    r = build_render_ready_source(app_db, project, make_media("silent_video", seconds=4))
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    info = probe(full_render.tools, out_dir(project_root, r.source.id, snap.id) / "video.mp4")
    assert len(info.audio) == 1


def test_missing_separation_artifact_fails_snapshot(app_db, project, render_ready_source):
    from frameflow.domain.render import AudioMix

    r = render_ready_source
    edit_spec(app_db, r.source.id, audio=AudioMix(music_mode="background_only"))
    before = app_db.connection().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    with pytest.raises(DependenciesStale):
        enqueue(app_db, project, r.source)
    assert app_db.connection().execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == before


def test_deleted_watermark_image_fails_render_with_artifact_missing(
    app_db, worker_with_render, project, project_root, render_ready_source, make_artifact
):
    r = render_ready_source
    image = make_artifact(kind="watermark", rel_path="assets/wm.png", content=png((8, 8)))
    edit_spec(
        app_db,
        r.source.id,
        watermarks=[
            Watermark(
                id=new_id(),
                kind="image",
                image_artifact_id=image.id,
                rect=NormalizedRect(x=0, y=0, width=0.2, height=0.1),
            )
        ],
    )
    _snap, job = enqueue(app_db, project, r.source)
    (project_root / "assets" / "wm.png").unlink()
    worker_with_render.run_once()
    job = get_job(app_db.connection(), job.id)
    assert job.state == "failed" and job.error_code == "ARTIFACT_MISSING"
    assert not (project_root / "outputs").exists()


def test_missing_voice_segment_file_fails_with_artifact_missing(
    app_db, worker_with_render, project, project_root, render_ready_source
):
    r = render_ready_source
    _snap, job = enqueue(app_db, project, r.source)
    (project_root / r.voice_artifacts[0].path).unlink()
    worker_with_render.run_once()
    job = get_job(app_db.connection(), job.id)
    assert job.state == "failed" and job.error_code == "ARTIFACT_MISSING"


def test_long_subtitle_line_renders(
    app_db, worker_with_render, project, render_ready_source, full_render
):
    r = render_ready_source
    retranslate(app_db, project, r, 1, " ".join(["chữ"] * 100)[:400])
    _, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail


def _ffmpeg_descendants():
    try:
        return [
            p
            for p in psutil.Process().children(recursive=True)
            if "ffmpeg" in (p.name() or "").lower() and p.status() != psutil.STATUS_ZOMBIE
        ]
    except psutil.Error:
        return []


def test_cancel_kills_ffmpeg_tree_and_removes_only_partial_output(
    app_db, worker_with_render, project, project_root, make_media, bundled_test_font, full_render
):
    r = build_render_ready_source(
        app_db,
        project,
        make_media("grid", seconds=30),
        duration_ms=30000,
        cues=((0, 1500, "你好", "Xin chào"), (2000, 3500, "再见", "Tạm biệt")),
    )
    edit_spec(app_db, r.source.id, transform=Transform(target_width=1080, target_height=1920))
    _snap, job = enqueue(app_db, project, r.source)
    work = project_root / "work" / job.id / "attempt-1"
    cancelled = threading.Event()
    cancel_at: list[float] = []

    def watch():
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            progress = work / "progress.txt"
            if progress.exists() and b"out_time_us=" in progress.read_bytes():
                values = [
                    int(v.split(b"=")[1])
                    for v in progress.read_bytes().split()
                    if v.startswith(b"out_time_us=") and v.split(b"=")[1].isdigit()
                ]
                if values and max(values) > 0:
                    break
            time.sleep(0.05)
        with app_db.transaction() as tx:
            cancel_job(tx, job.id)
        worker_with_render.request_cancel(job.id)
        cancel_at.append(time.monotonic())
        cancelled.set()

    t = threading.Thread(target=watch, daemon=True)
    t.start()
    worker_with_render.run_once()
    returned = time.monotonic()
    t.join(60)
    assert cancelled.is_set() and returned - cancel_at[0] < 10
    assert get_job(app_db.connection(), job.id).state == "cancelled"
    deadline = time.monotonic() + 5
    while _ffmpeg_descendants() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _ffmpeg_descendants() == []
    assert (work / "subtitles" / "vi.ass").is_file()
    assert not (work / "render.partial.mp4").exists()
    assert not (project_root / "outputs").exists()


def _interrupt_and_retry(db, job_id):
    with db.transaction() as tx:
        transition_job(
            tx,
            job_id,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code=ErrorCode.SIDECAR_INTERRUPTED,
        )
        retry_job(tx, job_id, acknowledge_possible_charge=False)


def test_retry_after_crash_between_rename_and_register(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render, monkeypatch
):
    r = render_ready_source
    _snap, job = enqueue(app_db, project, r.source)
    original = execute_module.insert_artifact
    crashed = []

    def crash_once(tx, artifact):
        if artifact.kind == "render" and not crashed:
            crashed.append(artifact.path)
            raise CrashForTest()
        return original(tx, artifact)

    monkeypatch.setattr(execute_module, "insert_artifact", crash_once)
    with pytest.raises(CrashForTest):
        worker_with_render.run_once()
    assert (project_root / crashed[0]).is_file()  # renamed but never registered
    _interrupt_and_retry(app_db, job.id)
    worker_with_render.run_once()
    done = get_job(app_db.connection(), job.id)
    assert done.state == "completed", done.error_detail
    renders = [a for a in list_artifacts(app_db.connection(), project.id) if a.kind == "render"]
    assert len(renders) == 1
    assert probe(full_render.tools, project_root / renders[0].path).video.codec_name == "h264"


def _second_job(db, snap, kind="render", purpose="final"):
    with db.transaction() as tx:
        job = create_job(
            tx,
            kind=kind,
            project_id=snap.project_id,
            source_video_id=snap.source_video_id,
            input_snapshot_hash=snap.canonical_sha256,
        )
        set_job_input(tx, job.id, {"snapshot_id": snap.id, "purpose": purpose})
        return enqueue_job(tx, job.id)


def test_registered_output_is_never_overwritten(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    r = render_ready_source
    snap, first = enqueue_and_run(app_db, worker_with_render, project, r.source)
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    mtime = video.stat().st_mtime_ns
    second = _second_job(app_db, snap)
    worker_with_render.run_once()
    second = get_job(app_db.connection(), second.id)
    assert second.state == "completed" and second.output_artifact_id == first.output_artifact_id
    assert video.stat().st_mtime_ns == mtime
    assert [p.name for p in video.parent.parent.iterdir()] == ["1"]


def test_crash_after_video_registration_repairs_snapshot_before_reuse(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render, monkeypatch
):
    r = render_ready_source
    snap, job = enqueue(app_db, project, r.source)
    original = execute_module.ensure_snapshot_artifact
    calls = []

    def crash_once(ctx, snapshot):
        calls.append(1)
        if len(calls) == 1:
            raise CrashForTest()
        return original(ctx, snapshot)

    monkeypatch.setattr(execute_module, "ensure_snapshot_artifact", crash_once)
    with pytest.raises(CrashForTest):
        worker_with_render.run_once()
    assert not (project_root / "snapshots" / f"{snap.id}.json").exists()
    _interrupt_and_retry(app_db, job.id)
    worker_with_render.run_once()
    done = get_job(app_db.connection(), job.id)
    assert done.state == "completed", done.error_detail
    assert (project_root / "snapshots" / f"{snap.id}.json").is_file()
    assert [p.name for p in out_dir(project_root, r.source.id, snap.id).parent.iterdir()] == ["1"]
    snaps = [a for a in list_artifacts(app_db.connection(), project.id) if a.kind == "snapshot"]
    assert len(snaps) == 1


def test_missing_registered_output_regenerates_under_new_attempt_path(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    r = render_ready_source
    snap, first = enqueue_and_run(app_db, worker_with_render, project, r.source)
    (out_dir(project_root, r.source.id, snap.id) / "video.mp4").unlink()
    second = _second_job(app_db, snap)
    worker_with_render.run_once()
    second = get_job(app_db.connection(), second.id)
    assert second.state == "completed", second.error_detail
    assert second.output_artifact_id != first.output_artifact_id
    assert (out_dir(project_root, r.source.id, snap.id, 2) / "video.mp4").is_file()
    old = [
        a
        for a in list_artifacts(app_db.connection(), project.id)
        if a.id == first.output_artifact_id
    ]
    assert old[0].status == "stale"


def test_preview_render_writes_preview_only(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    r = render_ready_source
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source, purpose="preview")
    assert job.state == "completed", job.error_detail
    video = project_root / "previews" / snap.id / "1" / "video.mp4"
    info = probe(full_render.tools, video)
    assert max(info.display_width, info.display_height) <= 640
    assert [p.name for p in video.parent.iterdir()] == ["video.mp4"]
    assert not (project_root / "outputs").exists()


def _chain_preview_job(db, src):
    with db.transaction() as tx:
        job = create_job(
            tx,
            kind="preview_render",
            project_id=src.project_id,
            source_video_id=src.id,
            input_snapshot_hash=sha256_json(
                {"chain": 1, "batch_id": None, "source_id": src.id, "kind": "preview_render"}
            ),
        )
        set_job_input(tx, job.id, {"snapshot_id": None, "purpose": "preview"})
        return enqueue_job(tx, job.id)


def test_chain_preview_writes_snapshot_id_when_it_runs(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    job = _chain_preview_job(app_db, render_ready_source.source)
    worker_with_render.run_once()
    done = get_job(app_db.connection(), job.id)
    assert done.state == "completed", done.error_detail
    snapshot_id = get_job_input(app_db.connection(), job.id)["snapshot_id"]
    assert snapshot_id and (project_root / "previews" / snapshot_id / "1" / "video.mp4").is_file()
    assert done.input_snapshot_hash != snapshot_id


def test_chain_preview_with_stale_voice_waits_for_review(
    app_db, worker_with_render, project, render_ready_source
):
    r = render_ready_source
    stale_voice(app_db, r.voice_artifacts[0])
    job = _chain_preview_job(app_db, r.source)
    worker_with_render.run_once()
    done = get_job(app_db.connection(), job.id)
    assert done.state == "waiting_review" and done.error_code == "DEPENDENCIES_STALE"
    assert get_job_input(app_db.connection(), job.id)["snapshot_id"] is None
    assert r.segments[0].id in (done.error_detail or "")
    assert [a.state for a in list_job_attempts(app_db.connection(), job.id)] == ["completed"]


def test_unavailable_runtime_fails_with_code(
    app_db, worker, fake_handlers, project, render_ready_source, ffmpeg_tools
):
    from frameflow.media.render.handlers import make_render_handler

    fake_handlers["render"] = make_render_handler(
        RenderRuntime(tools=ffmpeg_tools, encoder=None, ffmpeg_version=None)
    )
    _, job = enqueue_and_run(app_db, worker, project, render_ready_source.source)
    assert job.state == "failed" and job.error_code == "FFMPEG_UNAVAILABLE"
    fake_handlers["preview_render"] = make_preview_render_handler(
        RenderRuntime(tools=ffmpeg_tools, encoder=None, ffmpeg_version="7.1")
    )
    _, job = enqueue_and_run(app_db, worker, project, render_ready_source.source, "preview")
    assert job.state == "failed" and job.error_code == "ENCODER_UNAVAILABLE"


def test_manifest_has_no_secrets(
    app_db, worker_with_render, project, project_root, render_ready_source, full_render
):
    from frameflow.logging.redaction import register_secret

    register_secret("sk-x-render-test-secret")
    snap, job = enqueue_and_run(app_db, worker_with_render, project, render_ready_source.source)
    assert job.state == "completed", job.error_detail
    text = (
        out_dir(project_root, render_ready_source.source.id, snap.id) / "manifest.json"
    ).read_text()
    assert "sk-x-render-test-secret" not in text and "api_key" not in text
    m = json.loads(text)
    assert set(m) == {
        "schema_version",
        "snapshot_id",
        "snapshot_sha256",
        "source",
        "extraction_id",
        "editor_revision",
        "segments",
        "voices",
        "voice_track",
        "fonts",
        "images",
        "separation",
        "speed",
        "trim",
        "music",
        "renderer",
        "outputs",
    }
    assert {v["provider"] for v in m["voices"]} == {"tts-render-test"}


def test_missing_libass_fails_with_ffmpeg_unavailable_before_rendering(
    app_db, worker_with_render, project, project_root, render_ready_source, monkeypatch
):
    monkeypatch.setattr(execute_module, "missing_render_filters", lambda tools: ("subtitles",))
    _, job = enqueue_and_run(app_db, worker_with_render, project, render_ready_source.source)
    assert job.state == "failed" and job.error_code == "FFMPEG_UNAVAILABLE"
    assert "subtitles" in (job.error_detail or "")
    assert not (project_root / "outputs").exists()


def test_install_render_handlers_registers_and_reports_encoder(app_context):
    from frameflow.jobs.handlers import get_handler
    from frameflow.media.render.handlers import install_render_handlers

    install_render_handlers(app_context)
    assert get_handler("render") and get_handler("preview_render")
    assert app_context.probes.selected_encoder_probe() in (
        "h264_videotoolbox",
        "h264_nvenc",
        "libx264",
    )


def test_timed_cover_moves_and_disappears_in_real_render(
    app_db, worker_with_render, project, project_root, make_media, bundled_test_font, full_render
):
    from frameflow.domain.render import MaskKeyframe

    r = build_render_ready_source(app_db, project, make_media("rotated", seconds=4))
    top = NormalizedRect(x=0, y=0, width=1, height=0.4)
    bottom = NormalizedRect(x=0, y=0.6, width=1, height=0.4)
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(target_width=240, target_height=320, speed=2),
        masks=[
            Mask(
                id=new_id(),
                rect=top,
                mode="solid",
                fill_rgba="#FFFFFFFF",
                keyframes=[
                    MaskKeyframe(start_ms=0, end_ms=1000, rect=top),
                    MaskKeyframe(start_ms=2000, end_ms=3000, rect=bottom),
                ],
            )
        ],
    )
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    first = frame_rgb(full_render.tools, video, 0.25, (240, 320))
    gap = frame_rgb(full_render.tools, video, 0.75, (240, 320))
    moved = frame_rgb(full_render.tools, video, 1.25, (240, 320))
    assert all(bright(pixel(first, x, 40)) for x in (20, 120, 220))
    assert not all(bright(pixel(gap, x, 40)) for x in (20, 120, 220))
    assert not all(bright(pixel(moved, x, 40)) for x in (20, 120, 220))
    assert all(bright(pixel(moved, x, 270)) for x in (20, 120, 220))


def _boxed_frame(app_db, worker, project, project_root, make_media, full_render, **style_fields):
    """Render the first cue ("Xin chào") with a white box and black text; (frame, ass, box)."""
    from frameflow.domain.render import SubtitleStyle

    r = build_render_ready_source(app_db, project, make_media("quadrants", seconds=4))
    style = SubtitleStyle(
        font_size_px=40,
        outline_px=0.0,
        primary_color="#000000FF",
        background_rgba="#FFFFFFFF",
        alignment=5,
        **style_fields,
    )
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(target_width=240, target_height=320),
        subtitle_style=style,
    )
    snap, job = enqueue_and_run(app_db, worker, project, r.source)
    assert job.state == "completed", job.error_detail
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    ass = (project_root / "work" / job.id / "attempt-1" / "subtitles" / "vi.ass").read_text("utf-8")
    return frame_rgb(full_render.tools, video, 0.5, (240, 320)), ass


def _box_rect(ass):
    """(left, top, width, height) of the rounded box drawn in the script."""
    import re

    pos = re.search(r"\\an7\\pos\((\d+),(\d+)\)\\p1", ass)
    nums = [float(n) for n in re.findall(r"[\d.]+", ass.split("\\p1", 1)[1].split("}", 1)[1])]
    return int(pos[1]), int(pos[2]), round(nums[2] + nums[0]), round(nums[11] + nums[0])


def _ink(frame, region):
    x0, y0, x1, y1 = region
    return sum(dark(pixel(frame, x, y)) for x in range(x0, x1) for y in range(y0, y1))


def test_rounded_box_is_drawn_with_round_corners_in_a_real_render(
    app_db, worker_with_render, project, project_root, make_media, full_render
):
    args = (app_db, worker_with_render, project, project_root, make_media, full_render)
    rounded, ass = _boxed_frame(*args, background_shape="rounded", background_radius_px=20)
    square, _ = _boxed_frame(*args, background_shape="square")
    left, top, width, height = _box_rect(ass)
    # the box edge is white in both; the corner pixel is white only where the box is square
    for frame in (square, rounded):
        assert bright(pixel(frame, left + width // 2, top + 2))
        assert bright(pixel(frame, left + 2, top + height // 2))
    assert bright(pixel(square, left + 1, top + 1))
    assert not bright(pixel(rounded, left + 1, top + 1))
    assert not bright(pixel(rounded, left + width - 2, top + height - 2))
    # the text sits inside the box, in black
    assert _ink(rounded, (left, top, left + width, top + height)) > 40


def test_heavier_weight_draws_more_ink_in_a_real_render(
    app_db, worker_with_render, project, project_root, make_media, full_render
):
    """Each weight is its own bundled face (not synthesized): thin text has clearly less ink."""
    args = (app_db, worker_with_render, project, project_root, make_media, full_render)
    ink = {}
    for weight in (300, 400, 800):
        frame, ass = _boxed_frame(*args, font_weight=weight, background_shape="rounded")
        left, top, width, height = _box_rect(ass)
        ink[weight] = _ink(frame, (left + 6, top + 6, left + width - 6, top + height - 6))
    assert ink[300] < ink[400] < ink[800]
    assert ink[800] > ink[400] * 1.15


def test_placed_watermarks_are_measured_and_land_in_a_real_render(
    app_db,
    worker_with_render,
    project,
    project_root,
    render_ready_source,
    make_artifact,
    bundled_test_font,
    full_render,
    monkeypatch,
):
    from frameflow.domain.render import WatermarkPlacement
    from frameflow.media.render.plan import WatermarkImageStep

    r = render_ready_source
    image = make_artifact(
        kind="watermark", rel_path="assets/halves.png", content=png((40, 10), halves=True)
    )
    image_id, text_id = new_id(), new_id()
    stale = NormalizedRect(x=0.4, y=0.4, width=0.2, height=0.1)  # a placement wins over the rect
    edit_spec(
        app_db,
        r.source.id,
        transform=Transform(target_width=240, target_height=320),
        watermarks=[
            Watermark(
                id=image_id,
                kind="image",
                image_artifact_id=image.id,
                rect=stale,
                placement=WatermarkPlacement(
                    anchor="bottom_right", margin_x_pct=3, margin_y_pct=3, width_pct=25
                ),
            ),
            Watermark(
                id=text_id,
                kind="text",
                text="Hi!",
                rect=stale,
                font_size_px=24,
                placement=WatermarkPlacement(anchor="top_left", margin_x_pct=3, margin_y_pct=3),
            ),
        ],
    )
    captured = {}
    original = execute_module.build_render_plan

    def spy(*a, **kw):
        captured["inputs"] = kw["inputs"]
        captured["plan"] = original(*a, **kw)
        return captured["plan"]

    monkeypatch.setattr(execute_module, "build_render_plan", spy)
    snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "completed", job.error_detail
    inputs = captured["inputs"]
    assert inputs.watermark_image_sizes == {image_id: (40, 10)}
    assert set(inputs.watermark_text_metrics) == {text_id}
    assert inputs.watermark_text_metrics[text_id].advance > 0
    image_step = next(s for s in captured["plan"].video_steps if isinstance(s, WatermarkImageStep))
    text_step = next(s for s in captured["plan"].video_steps if isinstance(s, WatermarkTextStep))
    assert image_step.fit and image_step.rect.x + image_step.rect.w <= 240
    video = out_dir(project_root, r.source.id, snap.id) / "video.mp4"
    frame = frame_rgb(full_render.tools, video, 0.5, (240, 320))
    # image: 60x15 at the bottom right corner (x 172.8, y 295.4); only its right half is bright
    assert dark(pixel(frame, 190, 302)) and bright(pixel(frame, 222, 302))
    assert dark(pixel(frame, 160, 302)) and dark(pixel(frame, 238, 302))
    # text: white ink near the top left, inside its resolved box
    t = text_step.rect
    ink = [(x, y) for y in range(70) for x in range(120) if bright(pixel(frame, x, y))]
    assert ink, "text was not drawn"
    xs, ys = [p[0] for p in ink], [p[1] for p in ink]
    assert min(xs) >= t.x - 2 and max(xs) <= t.x + t.w + 2
    assert min(ys) >= t.y - 2 and max(ys) <= t.y + t.h + 2


def test_unreadable_placed_watermark_image_fails_the_render_clearly(
    app_db, worker_with_render, project, render_ready_source, make_artifact, full_render
):
    from frameflow.domain.render import WatermarkPlacement

    r = render_ready_source
    image = make_artifact(kind="watermark", rel_path="assets/bad.png", content=b"not an image")
    edit_spec(
        app_db,
        r.source.id,
        watermarks=[
            Watermark(
                id=new_id(),
                kind="image",
                image_artifact_id=image.id,
                rect=NormalizedRect(x=0, y=0, width=0.2, height=0.1),
                placement=WatermarkPlacement(anchor="center"),
            )
        ],
    )
    _snap, job = enqueue_and_run(app_db, worker_with_render, project, r.source)
    assert job.state == "failed"
    assert "watermark image could not be read" in str(job.error_detail)
