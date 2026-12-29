from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from frameflow.db.repositories import recap as repo
from frameflow.domain.hashing import sha256_file
from frameflow.domain.recap import RecapArtifact
from frameflow.jobs import recap_worker
from frameflow.services.recap import render
from test_recap_narration import queue, run

pytest_plugins = ["test_recap_narration"]


def add_video(s, source=b"source"):
    path = Path(s.project.root_path) / f"recap/{s.rid}/items/{s.iid}/normalized.mp4"
    path.write_bytes(source)
    from frameflow.domain.types import new_id

    with s.ctx.db.transaction() as tx:
        video = repo.insert_recap_artifact(
            tx,
            RecapArtifact(
                id=new_id(),
                project_id=s.project.id,
                recap_project_id=s.rid,
                item_id=s.iid,
                kind="video",
                rel_path=path.relative_to(s.project.root_path).as_posix(),
                size_bytes=path.stat().st_size,
                sha256=sha256_file(path),
            ),
        )
        tx.conn.execute("UPDATE recap_items SET source_artifact_id=? WHERE id=?", (video.id, s.iid))
    assert run(s, queue(s)).status == "completed"
    return s.conn.execute(
        "SELECT id FROM recap_narrations WHERE status='ready' AND recap_item_id=?", (s.iid,)
    ).fetchone()[0]


def test_render_publish(studio, api_client, project_headers, monkeypatch):
    s = studio
    nid = add_video(s)
    base = f"/projects/{s.project.id}/recap/{s.rid}"
    url = f"{base}/items/{s.iid}"
    assert api_client.put(
        url + "/mix",
        headers=project_headers,
        json={"original_muted": True, "narration_volume": 0.7},
    ).is_success
    job = api_client.post(url + "/render", headers=project_headers, json={"narration_id": nid})
    assert job.status_code == 202, job.text
    commands = fake_render(monkeypatch)
    result = run(s, SimpleNamespace(id=job.json()["id"]))
    assert result.status == "completed", s.conn.execute(
        "SELECT error_code FROM recap_job_attempts ORDER BY rowid DESC"
    ).fetchone()[0]
    graph = commands[0][commands[0].index("-filter_complex") + 1]
    assert "volume=0.000000" in graph and "volume=0.700000" in graph
    assert s.conn.execute("SELECT status FROM recap_items").fetchone()[0] == "rendered"
    assert (
        s.conn.execute("SELECT count(*) FROM recap_artifacts WHERE kind='manifest'").fetchone()[0]
        == 1
    )
    download = f"{base}/artifacts/{result.checkpoint_artifact_id}/download"
    assert api_client.get(download, headers=project_headers).content == b"clip"
    assert (
        api_client.get(download.replace(s.rid, s.iid), headers=project_headers).status_code == 404
    )


def fake_render(monkeypatch, hook=None):
    from frameflow.media.tools import FfmpegTools

    monkeypatch.setattr(
        render,
        "resolve_ffmpeg_tools",
        lambda settings: FfmpegTools(Path("ffmpeg"), Path("ffprobe")),
    )
    commands = []

    def run_ffmpeg(argv, **kwargs):
        commands.append(argv)
        Path(argv[-1]).write_bytes(b"clip")
        if hook:
            hook()
        return CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", run_ffmpeg)
    video = SimpleNamespace(
        codec_name="h264", pix_fmt="yuv420p", width=1280, height=720, frame_rate=30
    )
    audio = SimpleNamespace(codec_name="aac", sample_rate=48000, channels=2, duration_ms=2500)

    def probe(ffprobe, path, runner):
        return SimpleNamespace(duration_ms=2500, video=video, audio=[audio], format_names=("mp4",))

    monkeypatch.setattr(render, "probe_media", probe)
    return commands


@pytest.mark.parametrize("cause", ["stale", "cancel", "db", "invalid", "narration", "hash"])
def test_reject_without_publish(studio, monkeypatch, cause):
    from frameflow.services.recap.jobs import cancel_recap_job

    s = studio
    nid = add_video(s)
    job = render.queue_clip(s.ctx, s.project.id, s.rid, s.iid, nid)

    def hook():
        if cause == "stale":
            s.conn.execute("UPDATE recap_items SET revision=revision+1")
        if cause == "cancel":
            cancel_recap_job(s.ctx, s.rid, job.id)

    commands = fake_render(monkeypatch, hook)
    if cause == "db":
        s.conn.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON recap_renders BEGIN SELECT RAISE(ABORT,'fail'); END"
        )
    if cause == "hash":
        s.conn.execute("UPDATE recap_jobs SET input_hash='bad' WHERE id=?", (job.id,))
    if cause in ("invalid", "narration"):
        orig = render.probe_media

        def probe(tool, path, runner):
            result = orig(tool, path, runner)
            if (cause == "invalid" and commands) or (
                cause == "narration" and path.suffix == ".wav"
            ):
                result.duration_ms = 100
            return result

        monkeypatch.setattr(render, "probe_media", probe)
    assert run(s, job).status == ("cancelled" if cause == "cancel" else "failed")
    if cause in ("hash", "narration"):
        assert not commands
    assert not s.conn.execute(
        "SELECT * FROM recap_artifacts WHERE kind IN ('clip','manifest')"
    ).fetchall()
    assert not list(Path(s.project.root_path).rglob("clip-*"))


def test_rejects_audio_long_video_short(studio, monkeypatch):
    s = studio
    nid = add_video(s)
    job = render.queue_clip(s.ctx, s.project.id, s.rid, s.iid, nid)
    fake_render(monkeypatch)
    original = render.probe_media

    def probe(ffprobe, path, runner):
        value = original(ffprobe, path, runner)
        value.video.duration_ms = 1000
        return value

    monkeypatch.setattr(render, "probe_media", probe)
    result = run(s, job)
    assert result.status == "failed"
    assert s.conn.execute("SELECT count(*) FROM recap_artifacts WHERE kind='clip'").fetchone()[0] == 0
