import logging

from frameflow.jobs.handlers import HandlerOutcome
from frameflow.jobs.video_logs import read_video_logs
from frameflow.logging.redaction import register_secret


def test_video_logs_capture_progress_exception_and_redact_without_cross_video_leaks(
    worker, fake_handlers, make_job, make_source_video, app_data_dir, caplog,
    api_client, project_headers, make_project,
):
    caplog.set_level(logging.INFO, logger="frameflow")
    secret = "video-log-test-secret-19283"
    register_secret(secret)
    source = make_source_video()
    other = make_source_video(project_id=make_project().id)
    job = make_job(source_video_id=source.id, state="queued")
    called = []

    def handler(ctx):
        called.append(ctx.job.id)
        ctx.progress(0.3, "Generating voice")
        try:
            raise NotADirectoryError("/models/not-a-directory")
        except NotADirectoryError:
            logging.getLogger("frameflow.test").warning("Failed token=%s", secret, exc_info=True)
        return HandlerOutcome("completed")

    fake_handlers["extract"] = handler
    # API startup may queue a tool maintenance job before this video's job.
    for _ in range(10):
        worker.run_once()
        if called:
            break
    assert called == [job.id]
    entries, _ = read_video_logs(app_data_dir, source.id)
    assert any("Generating voice" in row["message"] for row in entries)
    warning = next(row for row in entries if row["level"] == "WARNING")
    assert "NotADirectoryError" in warning["message"] and "[REDACTED]" in warning["message"]
    assert secret not in str(entries)
    assert {row["job_id"] for row in entries} == {job.id}
    assert read_video_logs(app_data_dir, other.id)[0] == []
    response = api_client.get(f"/sources/{source.id}/logs", headers=project_headers)
    assert response.status_code == 200, response.text
    assert response.json()["jobs"][0]["id"] == job.id
    assert len(response.json()["entries"]) == len(entries)
    assert secret not in response.text
    assert api_client.get(f"/sources/{other.id}/logs", headers=project_headers).status_code == 404


def test_video_log_rotation_keeps_storage_bounded(
    worker, fake_handlers, make_job, make_source_video, app_data_dir, caplog, monkeypatch,
):
    from frameflow.jobs import video_logs

    monkeypatch.setattr(video_logs, "MAX_BYTES", 2000)
    caplog.set_level(logging.INFO, logger="frameflow")
    source = make_source_video()
    make_job(source_video_id=source.id, state="queued")

    def handler(ctx):
        for n in range(50):
            logging.getLogger("frameflow.test").warning("Row %s", n)
        return HandlerOutcome("completed")

    fake_handlers["extract"] = handler
    worker.run_once()
    entries, truncated = read_video_logs(app_data_dir, source.id, limit=5)
    assert truncated and len(entries) == 5
    assert any("Row 49" in row["message"] for row in entries)
    paths = list((app_data_dir / "logs/videos").iterdir())
    assert len(paths) == 2 and all(p.stat().st_size <= 2000 for p in paths)
