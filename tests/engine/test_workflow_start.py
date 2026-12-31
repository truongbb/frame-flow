"""Start (AI auto only) and the chain → AI run hand-off."""

from __future__ import annotations

import pytest
from frameflow.db.repositories.job_inputs import get_job_input, merge_job_input
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.workflow import (
    put_workflow_settings,
    set_workflow_blocked,
)
from frameflow.domain.enums import JobAttemptState, JobKind, JobState
from frameflow.domain.workflow import WorkflowSettings
from frameflow.jobs.service import start_attempt, transition_job
from test_api_setup import _start

pytest_plugins = ("tests.engine.test_api_setup",)
pytestmark = pytest.mark.requires_ffmpeg

PROXY = "sources/x/proxy.mp4"


def _connect(app_db, *, connection_id="connection"):
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_connections (id,label,provider,protocol,base_url,model,"
            "timeout_s,revision,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                connection_id,
                "Gemini",
                "gemini",
                "gemini_native",
                "https://example.com/v1beta",
                "gemini-test",
                20,
                1,
                tx.now_iso,
            ),
        )
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id=connection_id))


def _complete(app_db, job_id):
    with app_db.transaction() as tx:
        start_attempt(tx, job_id)
        transition_job(tx, job_id, JobState.completed, attempt_state=JobAttemptState.completed)


def _runs(app_db, source_id):
    return (
        app_db.connection()
        .execute("SELECT * FROM ai_runs WHERE source_id=? ORDER BY created_at, rowid", (source_id,))
        .fetchall()
    )


def _blocked(app_db, source_id):
    return (
        app_db.connection()
        .execute("SELECT workflow_blocked FROM source_videos WHERE id=?", (source_id,))
        .fetchone()[0]
    )


def _jobs(app_db, response):
    return [get_job(app_db.connection(), job_id) for job_id in response.json()["job_ids"]]


def test_start_runs_only_download_proxy_then_run(
    client, project_headers, make_downloaded, make_source_video, app_db
):
    _connect(app_db)
    # Downloaded without a proxy and without any setup: only the proxy step, then the run.
    src = make_downloaded()
    started = _start(client, project_headers, src.id)
    assert started.status_code == 202, started.text
    jobs = _jobs(app_db, started)
    assert [j.kind for j in jobs] == [JobKind.proxy]
    assert get_job_input(app_db.connection(), jobs[0].id)["handoff"] == {"mode": "ai_auto"}
    _complete(app_db, jobs[0].id)
    assert [r["mode"] for r in _runs(app_db, src.id)] == ["ai_auto"]

    # Not downloaded yet: the download icon builds download → proxy with the hand-off.
    remote = make_source_video(
        platform="rednote", source_ref="https://www.xiaohongshu.com/explore/abc"
    )
    first = _start(client, project_headers, remote.id, start_from="download")
    assert first.status_code == 202, first.text
    jobs = _jobs(app_db, first)
    assert [j.kind for j in jobs] == [JobKind.download, JobKind.proxy]
    assert get_job_input(app_db.connection(), jobs[1].id)["handoff"] == {"mode": "ai_auto"}
    assert "handoff" not in (get_job_input(app_db.connection(), jobs[0].id) or {})
    # A plain Start still needs the source downloaded.
    assert _start(client, project_headers, remote.id).status_code == 200  # chain already active

    # Already downloaded with a proxy: the run starts at once, no chain.
    ready = make_downloaded(proxy_path=PROXY)
    direct = _start(client, project_headers, ready.id)
    assert direct.status_code == 202, direct.text
    assert direct.json()["job_ids"] == []
    runs = _runs(app_db, ready.id)
    assert [r["mode"] for r in runs] == ["ai_auto"]
    assert direct.json()["ai_run_id"] == runs[0]["id"]
    assert list_jobs(app_db.connection(), source_video_id=ready.id) == []


def test_run_again_after_a_finished_run_queues_a_new_run(
    client, project_headers, make_downloaded, app_db
):
    """Pressing Run AI again after an unsatisfying result starts a fresh run."""
    _connect(app_db)
    src = make_downloaded(proxy_path=PROXY)
    first = _start(client, project_headers, src.id)
    assert first.status_code == 202, first.text
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_runs SET state='completed', step='completed' WHERE id=?",
            (first.json()["ai_run_id"],),
        )
    second = _start(client, project_headers, src.id)
    assert second.status_code == 202, second.text
    assert second.json()["ai_run_id"] != first.json()["ai_run_id"]
    assert len(_runs(app_db, src.id)) == 2


def test_start_requires_download(client, project_headers, make_source_video, app_db):
    _connect(app_db)
    remote = make_source_video()
    r = _start(client, project_headers, remote.id)
    assert r.status_code == 409 and r.json()["code"] == "SOURCE_NOT_READY", r.text


def test_handoff_without_connection_marks_blocked_and_completes(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    started = _start(client, project_headers, src.id)
    assert started.status_code == 202, started.text
    (proxy,) = _jobs(app_db, started)
    _complete(app_db, proxy.id)
    assert get_job(app_db.connection(), proxy.id).state == JobState.completed
    assert _runs(app_db, src.id) == []
    assert _blocked(app_db, src.id) == "ai_config_missing"

    # A removed connection blocks the same way.
    with app_db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id="gone"))
    again = _start(client, project_headers, src.id)
    assert again.status_code == 202, again.text
    _complete(app_db, again.json()["job_ids"][0])
    assert _blocked(app_db, src.id) == "ai_config_missing"

    # Once configured, the next Start hands off and clears the flag.
    _connect(app_db)
    third = _start(client, project_headers, src.id)
    assert third.status_code == 202, third.text
    _complete(app_db, third.json()["job_ids"][0])
    assert [r["mode"] for r in _runs(app_db, src.id)] == ["ai_auto"]
    assert _blocked(app_db, src.id) is None


def test_a_handoff_marker_written_by_an_older_version_still_hands_off(
    client, project_headers, make_downloaded, app_db
):
    _connect(app_db)
    src = make_downloaded()
    (proxy,) = _jobs(app_db, _start(client, project_headers, src.id))
    with app_db.transaction() as tx:
        merge_job_input(tx, proxy.id, {"handoff": {"mode": "ai_review"}})
    _complete(app_db, proxy.id)
    assert [r["mode"] for r in _runs(app_db, src.id)] == ["ai_auto"]


def test_direct_ai_start_without_connection_is_refused(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded(proxy_path=PROXY)
    r = _start(client, project_headers, src.id)
    assert r.status_code == 409 and r.json()["code"] == "AI_CONFIG_MISSING", r.text
    assert _runs(app_db, src.id) == []


def test_turned_off_connection_refuses_a_direct_start_and_blocks_a_handoff(
    client, project_headers, make_downloaded, app_db
):
    _connect(app_db)
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE ai_connections SET enabled=0")
    ready = make_downloaded(proxy_path=PROXY)
    r = _start(client, project_headers, ready.id)
    assert r.status_code == 409 and r.json()["code"] == "AI_CONNECTION_DISABLED", r.text
    assert r.json()["details"] == {"label": "Gemini"}
    assert _runs(app_db, ready.id) == []

    src = make_downloaded()
    started = _start(client, project_headers, src.id)
    assert started.status_code == 202, started.text
    _complete(app_db, started.json()["job_ids"][0])
    assert _runs(app_db, src.id) == []
    assert _blocked(app_db, src.id) == "ai_config_missing"


def test_double_start_creates_one_run(client, project_headers, make_downloaded, app_db):
    _connect(app_db)
    src = make_downloaded(proxy_path=PROXY)
    first = _start(client, project_headers, src.id)
    assert first.status_code == 202, first.text
    second = _start(client, project_headers, src.id)
    assert second.status_code == 200, second.text
    assert second.json()["started"] is False
    assert second.json()["ai_run_id"] == first.json()["ai_run_id"]
    # Even with the connection removed, an active run makes Start a no-op, not an error.
    with app_db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings())
    third = _start(client, project_headers, src.id)
    assert third.status_code == 200, third.text
    assert len(_runs(app_db, src.id)) == 1

    # A chain that finishes while a run is active never adds a second run.
    _connect(app_db, connection_id="connection-2")
    other = make_downloaded()
    chain = _start(client, project_headers, other.id)
    (proxy,) = _jobs(app_db, chain)
    with app_db.transaction() as tx:
        from frameflow.ai import runs
        from frameflow.db.repositories.sources import get_source_video

        runs.start_workflow_run(
            tx,
            source=get_source_video(tx.conn, other.id),
            settings=WorkflowSettings(ai_connection_id="connection-2"),
            note=None,
        )
    _complete(app_db, proxy.id)
    assert len(_runs(app_db, other.id)) == 1


def test_start_ready_starts_the_downloaded_sources_without_a_run(
    client, project_headers, make_downloaded, make_source_video, make_batch, app_db
):
    _connect(app_db)
    batch = make_batch(input_count=2)
    ready = make_downloaded(batch_id=batch.id)
    queued = make_source_video(batch_id=batch.id)
    r = client.post(f"/batches/{batch.id}/start-ready", headers=project_headers)
    assert r.status_code == 200, r.text
    results = {x["source_id"]: x for x in r.json()["results"]}
    assert set(results) == {ready.id}
    assert results[ready.id]["started"] and results[ready.id]["error_code"] is None
    assert [get_job(app_db.connection(), j).kind for j in results[ready.id]["job_ids"]] == [
        JobKind.proxy
    ]
    assert list_jobs(app_db.connection(), source_video_id=queued.id) == []

    # Once the AI run exists, the source is no longer "ready".
    _complete(app_db, results[ready.id]["job_ids"][0])
    assert len(_runs(app_db, ready.id)) == 1
    again = client.post(f"/batches/{batch.id}/start-ready", headers=project_headers).json()
    assert ready.id not in {x["source_id"] for x in again["results"]}


@pytest.mark.parametrize("start_from", ["extract", "tts"])
def test_stage_starts_are_gone(client, project_headers, make_downloaded, app_db, start_from):
    _connect(app_db)
    src = make_downloaded(proxy_path=PROXY)
    r = _start(client, project_headers, src.id, start_from=start_from)
    assert r.status_code == 422, r.text
    assert list_jobs(app_db.connection(), source_video_id=src.id) == []
    assert _runs(app_db, src.id) == []
    # The download icon on an already-downloaded source stays a no-op.
    noop = _start(client, project_headers, src.id, start_from="download")
    assert noop.status_code == 200 and noop.json()["started"] is False


def test_blocked_flag_clears_on_start_and_run_start(
    client, project_headers, make_downloaded, app_db
):
    """"AI config missing" shows until the next Start or any run start clears it."""
    from frameflow.ai.runs import start_workflow_run
    from frameflow.db.repositories.sources import get_source_video

    def status(source_id):
        got = client.get(f"/sources/{source_id}", headers=project_headers)
        assert got.status_code == 200, got.text
        return got.json()["workflow_status"]

    def block(source_id):
        with app_db.transaction() as tx:
            set_workflow_blocked(tx, source_id, "ai_config_missing")

    src = make_downloaded()
    block(src.id)
    assert status(src.id) == "ai_config_missing"
    started = _start(client, project_headers, src.id)
    assert started.status_code == 202, started.text
    assert _blocked(app_db, src.id) is None

    # Any run start (hand-off, continue, Editor AI tab) clears it.
    _connect(app_db)
    other = make_downloaded()
    block(other.id)
    with app_db.transaction() as tx:
        source = get_source_video(tx.conn, other.id)
        run_id = start_workflow_run(
            tx,
            source=source,
            settings=WorkflowSettings(ai_connection_id="connection"),
            note=None,
        )
    assert run_id and _blocked(app_db, other.id) is None
    assert status(other.id) == "ai_running"
