import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.db.repositories import recap as repo
from frameflow.domain.hashing import sha256_file
from frameflow.domain.recap import RecapArtifact, RecapItem
from frameflow.domain.types import new_id
from frameflow.services.recap import render
from media_helpers import generate
from test_recap_render import add_video, run

pytest_plugins = ["test_recap_narration"]


def second_item(s, duration=2500):
    item = new_id()
    rel = f"recap/{s.rid}/items/{item}/transcript.json"
    path = Path(s.project.root_path) / rel
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    with s.ctx.db.transaction() as tx:
        repo.insert_recap_item(
            tx,
            s.project.id,
            RecapItem(
                id=item,
                recap_project_id=s.rid,
                ordinal=1,
                source_kind="local",
                duration_ms=duration,
            ),
        )
        transcript = repo.insert_recap_artifact(
            tx,
            RecapArtifact(
                id=new_id(),
                project_id=s.project.id,
                recap_project_id=s.rid,
                item_id=item,
                kind="transcript",
                rel_path=rel,
                sha256=sha256_file(path),
                size_bytes=2,
            ),
        )
        prev = repo.get_understanding(tx.conn, s.project.id, s.rid, s.iid)
        segments = [
            dict(segment)
            for segment in repo.get_recap_script(tx.conn, s.sid).scene_segments["segments"]
        ]
        if duration != 2500:
            for segment in segments:
                segment["start_ms"] = segment["start_ms"] * duration // 2500
                segment["end_ms"] = segment["end_ms"] * duration // 2500
            prev = prev.model_copy(update={"scene_map": {"scenes": segments}})
        repo.insert_understanding(
            tx,
            s.project.id,
            s.rid,
            prev.model_copy(
                update={"recap_item_id": item, "transcript_artifact_id": transcript.id}
            ),
        )
        before = repo.get_recap_script(tx.conn, s.sid)
        script = repo.insert_script_version(
            tx,
            s.project.id,
            s.rid,
            before.model_copy(
                update={
                    "id": new_id(),
                    "recap_item_id": item,
                    "scene_segments": dict(
                        before.scene_segments,
                        transcript_artifact_id=transcript.id,
                        segments=segments,
                    ),
                }
            ),
        )
    return SimpleNamespace(**{**vars(s), "iid": item, "sid": script.id})


@pytest.mark.requires_ffmpeg
def test_worker_hard_cuts_and_streams(studio, api_client, project_headers, ffmpeg_tools, tmp_path):
    s = studio
    second = second_item(s)
    ffmpeg, ffprobe = map(str, ffmpeg_tools.require())
    for item, color, size, rate in [(s, "red", "160x90", 24), (second, "blue", "90x160", 20)]:
        path = tmp_path / f"{color}.mp4"
        args = ["-f", "lavfi", "-i", f"color={color}:s={size}:rate={rate}:duration=2.5"]
        if item is s:
            args += ["-f", "lavfi", "-i", "sine=frequency=400:duration=2.5", "-c:a", "aac"]
        generate(ffmpeg, path, *args, "-c:v", "libx264")
        nid = add_video(item, path.read_bytes())
        job = render.queue_clip(s.ctx, s.project.id, s.rid, item.iid, nid)
        assert run(s, job).status == "completed", s.conn.execute(
            "SELECT error_code FROM recap_job_attempts ORDER BY rowid DESC"
        ).fetchone()[0]
    base = f"/projects/{s.project.id}/recap/{s.rid}"
    order = [second.iid, s.iid]
    timeline = api_client.put(
        base + "/timeline", headers=project_headers, json={"item_order": order}
    )
    assert timeline.status_code == 200, timeline.text
    assembly = api_client.post(
        base + "/assemble",
        headers=project_headers,
        json={"timeline_version": timeline.json()["version"]},
    )
    assert assembly.status_code == 202, assembly.text
    final = run(s, SimpleNamespace(id=assembly.json()["id"]))
    assert final.status == "completed", s.conn.execute(
        "SELECT error_code FROM recap_job_attempts ORDER BY rowid DESC"
    ).fetchone()[0]
    result = api_client.get(
        base + f"/artifacts/{final.checkpoint_artifact_id}/download", headers=project_headers
    )
    assert result.status_code == 200
    path = tmp_path / "out.mp4"
    path.write_bytes(result.content)
    metadata = json.loads(
        subprocess.check_output(
            [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
        )
    )
    assert abs(float(metadata["format"]["duration"]) - 5) < 0.1
    assert [stream["codec_name"] for stream in metadata["streams"]] == ["h264", "aac"]
    for t, channel in [("1", 2), ("4", 0)]:
        frame = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-ss",
                t,
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "crop=2:2",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert frame[channel] > 220
    manifest = next(Path(s.project.root_path).rglob("final-*.manifest.json"))
    assert json.loads(manifest.read_text())["inputs"]["item_order"] == order


@pytest.mark.requires_ffmpeg
def test_six_fractional_clips(studio, ffmpeg_tools, tmp_path):
    from frameflow.media.probe import probe_media
    from frameflow.services.recap import assembly
    from media_helpers import plain_run

    s = studio
    clips = [second_item(s, 1250) for _ in range(6)]
    s.conn.execute("DELETE FROM recap_scripts WHERE recap_item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_understanding WHERE recap_item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_artifacts WHERE item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_items WHERE id=?", (s.iid,))
    ffmpeg, ffprobe = ffmpeg_tools.require()
    source = tmp_path / "fractional.mp4"
    generate(
        str(ffmpeg),
        source,
        "-f",
        "lavfi",
        "-i",
        "color=red:s=160x90:rate=24:duration=1.25",
        "-c:v",
        "libx264",
    )
    prefix = (s.ctx, s.project.id, s.rid)
    for item in clips:
        nid = add_video(item, source.read_bytes())
        assert run(s, render.queue_clip(*prefix, item.iid, nid)).status == "completed"
    timeline = assembly.save_timeline(*prefix, [item.iid for item in clips], 0)
    job = assembly.queue_assembly(*prefix, timeline.version)
    assert run(s, job).status == "completed", s.conn.execute(
        "SELECT error_code FROM recap_job_attempts ORDER BY rowid DESC"
    ).fetchone()[0]
    root = Path(s.project.root_path)
    output = next(root.rglob("final-*.mp4"))
    probe = probe_media(ffprobe, output, plain_run)
    assert abs(probe.video.duration_ms - 7600) <= 34
    assert abs(probe.audio[0].duration_ms - 7600) <= 50
    manifest = json.loads(next(root.rglob("final-*.manifest.json")).read_text())
    assert manifest["inputs"]["duration_ms"] == 6 * 1267


@pytest.mark.requires_ffmpeg
def test_eight_fractional_clips_persist_container_duration_through_assembly(
    studio, ffmpeg_tools, tmp_path
):
    """Render and persist eight 25fps clips before assembling their concat timeline."""
    from frameflow.media.probe import probe_media
    from frameflow.services.recap import assembly
    from media_helpers import plain_run

    s = studio
    clips = [second_item(s, 1280) for _ in range(8)]
    s.conn.execute("DELETE FROM recap_scripts WHERE recap_item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_understanding WHERE recap_item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_artifacts WHERE item_id=?", (s.iid,))
    s.conn.execute("DELETE FROM recap_items WHERE id=?", (s.iid,))
    ffmpeg, ffprobe = ffmpeg_tools.require()
    source = tmp_path / "eight-1.28s-25fps.mp4"
    generate(
        str(ffmpeg),
        source,
        "-f",
        "lavfi",
        "-i",
        "color=red:s=160x90:rate=25:duration=1.28",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1.28",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
    )
    prefix = (s.ctx, s.project.id, s.rid)
    for item in clips:
        nid = add_video(item, source.read_bytes())
        assert run(s, render.queue_clip(*prefix, item.iid, nid)).status == "completed"

    timeline = assembly.save_timeline(*prefix, [item.iid for item in clips], 0)
    inputs = assembly._inputs(s.ctx, s.project.id, s.rid, timeline.version)
    assert inputs["duration_ms"] == 8 * 1280
    assert {clip["video_duration_ms"] for clip in inputs["clips"]} == {1267}
    assert {clip["container_duration_ms"] for clip in inputs["clips"]} == {1280}

    job = assembly.queue_assembly(*prefix, timeline.version)
    assert run(s, job).status == "completed", s.conn.execute(
        "SELECT error_code FROM recap_job_attempts ORDER BY rowid DESC"
    ).fetchone()[0]
    root = Path(s.project.root_path)
    output = next(root.rglob("final-*.mp4"))
    probe = probe_media(ffprobe, output, plain_run)
    assert abs(probe.duration_ms - 8 * 1267) > 80
    assert abs(probe.duration_ms - 10240) <= 80
    assert abs(probe.video.duration_ms - 10233) <= 80
    assert abs(probe.audio[0].duration_ms - 10240) <= 80
    manifest = json.loads(next(root.rglob("final-*.manifest.json")).read_text())
    assert manifest["inputs"] == inputs
