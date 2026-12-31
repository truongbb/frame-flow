"""GET /attention: the videos across all projects that wait for a human."""

from frameflow.ai.connections import create_connection
from frameflow.api.schemas.ai_connections import AIConnectionCreate
from frameflow.domain.types import new_id


def add_run(app_context, source, state, run_id=None):
    view = create_connection(app_context, AIConnectionCreate(label="T", model="m"))
    run_id = run_id or new_id()
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
            "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,"
            "created_at,updated_at) VALUES(?,?,?,?,1,'{}',1,?,'x',1,1,'ai_auto',?,?)",
            (run_id, source.project_id, source.id, view.id, state, tx.now_iso, tx.now_iso),
        )
    return run_id


def items(api_client):
    r = api_client.get("/attention")
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_nothing_waits_when_there_are_no_videos(api_client, project):
    assert items(api_client) == []


def test_idle_and_working_videos_are_left_out(api_client, make_source_video, make_job):
    done = make_source_video(source_status="downloaded")
    make_job(source_video_id=done.id, kind="render", state="completed")
    busy = make_source_video(source_status="downloaded")
    make_job(source_video_id=busy.id, kind="tts", state="running")
    make_source_video()
    assert items(api_client) == []


def test_failed_video_asks_for_a_retry(api_client, project, make_source_video):
    source = make_source_video(
        source_status="failed", error_code="SOURCE_UNAVAILABLE", title="Clip"
    )
    [item] = items(api_client)
    assert item["project_id"] == project.id and item["project_name"] == project.name
    assert item["source_id"] == source.id and item["title"] == "Clip"
    assert item["kind"] == "failed" and item["key"]


def test_failed_job_and_waiting_job(api_client, make_source_video, make_job):
    failed = make_source_video(source_status="downloaded")
    make_job(source_video_id=failed.id, kind="tts", state="failed")
    waiting = make_source_video(source_status="downloaded")
    make_job(source_video_id=waiting.id, kind="extract", state="waiting_review")
    by_source = {i["source_id"]: i["kind"] for i in items(api_client)}
    assert by_source == {failed.id: "failed", waiting.id: "failed"}


def test_ai_waiting_for_the_user_needs_review(api_client, app_context, make_source_video):
    source = make_source_video(source_status="downloaded")
    add_run(app_context, source, "waiting_review", run_id="run-a")
    [item] = items(api_client)
    assert item["kind"] == "needs_review" and item["key"] == "needs_review:run-a:waiting_review"


def test_finished_ai_run_awaits_preview_approval(
    api_client, app_context, make_source_video, make_job
):
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="preview_render", state="completed")
    add_run(app_context, source, "completed")
    [item] = items(api_client)
    assert item["kind"] == "approve"


def test_failed_ai_run(api_client, app_context, make_source_video):
    source = make_source_video(source_status="downloaded")
    add_run(app_context, source, "failed", run_id="run-f")
    [item] = items(api_client)
    assert item["kind"] == "ai_failed" and item["key"] == "ai_failed:run-f"


def test_missing_ai_configuration(api_client, app_db, make_source_video):
    source = make_source_video(source_status="downloaded")
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE source_videos SET workflow_blocked='ai_config_missing' WHERE id=?", (source.id,)
        )
    [item] = items(api_client)
    assert item["kind"] == "ai_config" and item["source_id"] == source.id


def test_a_running_ai_run_is_not_attention(api_client, app_context, make_source_video):
    source = make_source_video(source_status="downloaded")
    add_run(app_context, source, "running")
    assert items(api_client) == []


def test_a_new_occurrence_changes_the_key(api_client, app_context, make_source_video):
    source = make_source_video(source_status="downloaded")
    add_run(app_context, source, "failed", run_id="run-1")
    first = items(api_client)[0]["key"]
    assert items(api_client)[0]["key"] == first
    add_run(app_context, source, "failed", run_id="run-2")
    assert items(api_client)[0]["key"] != first


def test_covers_every_project_without_a_project_header(
    api_client, project, make_project, make_source_video
):
    other = make_project(name="Other")
    make_source_video(source_status="failed", error_code="SOURCE_UNAVAILABLE")
    make_source_video(
        source_status="failed", error_code="SOURCE_UNAVAILABLE", project_id=other.id
    )
    found = {(i["project_id"], i["project_name"]) for i in items(api_client)}
    assert found == {(project.id, project.name), (other.id, "Other")}


def test_requires_authentication(unauthenticated_client):
    assert unauthenticated_client.get("/attention").status_code in (401, 403)


def test_a_job_the_user_cancelled_is_not_attention(api_client, app_db, make_source_video, make_job):
    source = make_source_video(source_status="downloaded")
    job = make_job(source_video_id=source.id, kind="extract", state="running")
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job.id,))
    assert items(api_client) == []


def test_a_finished_run_with_a_current_final_render_is_left_out(
    api_client, app_context, app_db, make_source_video, make_job
):
    import json

    source = make_source_video(source_status="downloaded")
    add_run(app_context, source, "completed")
    render = make_job(source_video_id=source.id, kind="render", state="completed")
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO render_snapshots VALUES(?,?,?,?,?,?,?)",
            (
                "snap-current",
                source.project_id,
                source.id,
                1,
                json.dumps({"editor_revision": source.editor_revision}),
                "0" * 64,
                tx.now_iso,
            ),
        )
        tx.conn.execute(
            "UPDATE jobs SET input_json=? WHERE id=?",
            (json.dumps({"snapshot_id": "snap-current"}), render.id),
        )
    # Not even a candidate: its (undecodable here) snapshot is never opened.
    assert items(api_client) == []
