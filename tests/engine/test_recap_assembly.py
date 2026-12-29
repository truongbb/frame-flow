import pytest
from frameflow.errors import ValidationFailed
from frameflow.services.recap.assembly import validate_timeline


def test_timeline_accepts_frozen_order():
    ids = ["a", "b", "c"]
    validate_timeline(["c", "a", "b"], ids)


@pytest.mark.parametrize("order", [[], ["a", "a"], ["a", "x"], ["a", "b"]])
def test_timeline_rejects_missing_duplicate_or_unknown(order):
    with pytest.raises(ValidationFailed):
        validate_timeline(order, ["a", "b", "c"])


pytest_plugins = ["test_recap_narration"]


def test_stale_order_duplicate_job_retry_and_cancel(studio, monkeypatch):
    from frameflow.errors import RevisionConflict
    from frameflow.services.recap import assembly, render
    from frameflow.services.recap.jobs import cancel_recap_job, retry_recap_job
    from test_recap_render import add_video, fake_render, run

    s = studio
    nid = add_video(s)
    fake_render(monkeypatch)
    prefix = (s.ctx, s.project.id, s.rid)
    assert run(s, render.queue_clip(*prefix, s.iid, nid)).status == "completed"
    assembly.save_timeline(*prefix, [s.iid], 0)
    with pytest.raises(RevisionConflict):
        assembly.save_timeline(*prefix, [s.iid], 0)
    assembly.save_timeline(*prefix, [s.iid], 1)
    with pytest.raises(RevisionConflict):
        assembly.queue_assembly(*prefix, 1)
    job = assembly.queue_assembly(*prefix, 2)
    assert assembly.queue_assembly(*prefix, 2).id == job.id
    cancel_recap_job(s.ctx, s.rid, job.id)
    assert retry_recap_job(s.ctx, s.rid, job.id).status == "queued"
    assert run(s, job).status == "completed"
    before = assembly.latest_timeline(s.ctx, s.rid)
    assert before.status == "ready"
    job = assembly.queue_assembly(*prefix, 2)
    fake_render(monkeypatch, lambda: assembly.save_timeline(*prefix, [s.iid], 2))
    assert run(s, job).status == "failed"
    assert (
        s.conn.execute("SELECT count(*) FROM recap_artifacts WHERE kind='final'").fetchone()[0] == 1
    )
    assert not assembly.latest_timeline(s.ctx, s.rid).output_artifact_id


def test_six_non_frame_aligned_clips_keep_published_duration():
    from frameflow.services.recap.assembly import timeline_duration_ms

    clips = [{"video_duration_ms": 1250} for _ in range(6)]
    assert timeline_duration_ms(clips) == 7500


def test_render_persists_and_reloads_distinct_mux_duration(studio, monkeypatch):
    import json

    from frameflow.services.recap import assembly, render
    from test_recap_render import add_video, fake_render, run

    s = studio
    prefix = (s.ctx, s.project.id, s.rid)
    nid = add_video(s)
    fake_render(monkeypatch)
    original = render.probe_media

    def probe(tool, path, runner):
        result = original(tool, path, runner)
        if path.name == "clip.partial.mp4":
            # Distinct from the requested 2500 ms and from each other.
            result.video.duration_ms = 2467
            result.duration_ms = 2521
        return result

    monkeypatch.setattr(render, "probe_media", probe)
    assert run(s, render.queue_clip(*prefix, s.iid, nid)).status == "completed"
    row = s.conn.execute(
        "SELECT mix_config_json FROM recap_renders WHERE recap_item_id=?", (s.iid,)
    ).fetchone()
    config = json.loads(row[0])
    assert config["container_duration_ms"] == 2521
    assert config["video_duration_ms"] == 2467
    timeline = assembly.save_timeline(*prefix, [s.iid], 0)
    inputs = assembly._inputs(*prefix, timeline.version)
    assert inputs["clips"][0]["container_duration_ms"] == 2521
    assert inputs["clips"][0]["video_duration_ms"] == 2467
    assert inputs["duration_ms"] == 2521
