"""GET /ai-quota-status: is the workflow's AI connection out of quota."""

from frameflow.ai.connections import create_connection, set_enabled
from frameflow.api.schemas.ai_connections import AIConnectionCreate
from frameflow.db.repositories.workflow import put_workflow_settings
from frameflow.domain.types import new_id
from frameflow.domain.workflow import WorkflowSettings


def connect(app_context, label):
    return create_connection(app_context, AIConnectionCreate(label=label, model="m"))


def select(app_context, connection_id):
    with app_context.db.transaction() as tx:
        put_workflow_settings(tx, WorkflowSettings(ai_connection_id=connection_id))


def add_run(app_context, source, connection_id, state):
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
            "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,"
            "created_at,updated_at) VALUES(?,?,?,?,1,'{}',1,?,'x',1,1,'ai_auto',?,?)",
            (new_id(), source.project_id, source.id, connection_id, state, tx.now_iso, tx.now_iso),
        )


def status(api_client):
    r = api_client.get("/ai-quota-status")
    assert r.status_code == 200, r.text
    return r.json()


def test_not_exhausted_without_runs(api_client, app_context):
    a = connect(app_context, "Key A")
    select(app_context, a.id)
    body = status(api_client)
    assert body["exhausted"] is False and body["runs_affected"] == 0
    assert body["connection_id"] == a.id and body["label"] == "Key A"
    assert body["since"] is None


def test_not_exhausted_without_a_workflow_connection(api_client, app_context):
    connect(app_context, "Key A")
    body = status(api_client)
    assert body["exhausted"] is False and body["connection_id"] is None
    assert body["enabled_connections"] == 1


def test_waiting_quota_run_on_the_workflow_connection_is_exhausted(
    api_client, app_context, make_source_video
):
    a = connect(app_context, "Key A")
    select(app_context, a.id)
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "waiting_quota")
    body = status(api_client)
    assert body["exhausted"] is True
    assert body["connection_id"] == a.id and body["label"] == "Key A"
    assert body["runs_affected"] == 1 and body["since"]


def test_only_quota_waits_of_the_selected_connection_count(
    api_client, app_context, make_source_video
):
    a = connect(app_context, "Key A")
    b = connect(app_context, "Key B")
    select(app_context, a.id)
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "running")
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "waiting_auth")
    add_run(app_context, make_source_video(source_status="downloaded"), b.id, "waiting_quota")
    assert status(api_client)["exhausted"] is False
    # Choosing the connection that is out of quota raises the alert; leaving it clears it.
    select(app_context, b.id)
    assert status(api_client)["exhausted"] is True
    select(app_context, a.id)
    assert status(api_client)["exhausted"] is False


def test_counts_runs_across_projects_and_ignores_ended_runs(
    api_client, app_context, make_source_video
):
    a = connect(app_context, "Key A")
    select(app_context, a.id)
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "waiting_quota")
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "waiting_quota")
    add_run(app_context, make_source_video(source_status="downloaded"), a.id, "failed")
    assert status(api_client)["runs_affected"] == 2


def test_counts_only_enabled_connections(api_client, app_context):
    a = connect(app_context, "Key A")
    connect(app_context, "Key B")
    c = connect(app_context, "Key C")
    select(app_context, a.id)
    assert status(api_client)["enabled_connections"] == 3
    set_enabled(app_context, c.id, False)
    assert status(api_client)["enabled_connections"] == 2
