"""The derived phase of a video and its roll-up on batches."""

import pytest
from frameflow.ai.connections import create_connection
from frameflow.api.schemas.ai_connections import AIConnectionCreate
from frameflow.api.schemas.sources import SourceSummaryModel
from frameflow.db.repositories.jobs import list_jobs
from frameflow.services.source_view import batch_progress, build_source_summary, source_phase


@pytest.fixture
def phase_of(app_db):
    def read(source):
        conn = app_db.connection()
        phase = source_phase(conn, source)
        assert build_source_summary(conn, source).phase == phase
        return phase

    return read


def insert_run(app_context, source, state, mode="ai_auto"):
    view = create_connection(app_context, AIConnectionCreate(label="T", model="m"))
    with app_context.db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_runs(id,project_id,source_id,connection_id,connection_revision,"
            "connection_snapshot,expected_editor_revision,state,step,max_turns,max_repairs,mode,"
            "created_at,updated_at) VALUES('r1',?,?,?,1,'{}',1,?,'x',1,1,?,?,?)",
            (source.project_id, source.id, view.id, state, mode, tx.now_iso, tx.now_iso),
        )


@pytest.mark.parametrize(("state", "shown"), [("waiting_review", 5), ("failed", 5), ("queued", None)])
def test_card_shows_how_often_a_stopped_ai_run_retried(
    app_context, app_db, make_source_video, state, shown
):
    source = make_source_video(source_status="downloaded")
    insert_run(app_context, source, state)
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE ai_runs SET checkpoint='{\"auto_retries_used\": 5}'")
    conn = app_db.connection()
    summary = SourceSummaryModel.of(build_source_summary(conn, source))
    assert summary.ai_run is not None and summary.ai_run.auto_retries_used == shown


def test_media_only(make_source_video, make_job, phase_of):
    assert phase_of(make_source_video()) == "waiting"
    assert phase_of(make_source_video(source_status="failed", error_code="SOURCE_UNAVAILABLE")) == (
        "failed"
    )
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="download", state="completed")
    assert phase_of(source) == "downloaded"
    make_job(source_video_id=source.id, kind="separate", state="completed")
    assert phase_of(source) == "downloaded"


@pytest.mark.parametrize("state", ["queued", "running"])
@pytest.mark.parametrize(
    ("kind", "phase"),
    [
        ("download", "downloading"),
        ("proxy", "downloading"),
        ("separate", "extracting"),
        ("extract", "extracting"),
        ("translate", "translating"),
        ("tts", "voicing"),
        ("preview_render", "previewing"),
        ("render", "rendering"),
    ],
)
def test_working_job_decides(make_source_video, make_job, phase_of, kind, phase, state):
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="render", state="completed")
    make_job(source_video_id=source.id, kind=kind, state=state)
    assert phase_of(source) == phase


@pytest.mark.parametrize(
    ("kind", "phase"),
    [
        ("extract", "extracted"),
        ("translate", "translated"),
        ("tts", "voiced"),
        ("preview_render", "previewed"),
        ("render", "completed"),
    ],
)
def test_last_completed_stage(make_source_video, make_job, phase_of, kind, phase):
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="download", state="completed")
    make_job(source_video_id=source.id, kind=kind, state="completed")
    assert phase_of(source) == phase


def test_chain_tail_does_not_hide_the_running_step(make_source_video, make_job, phase_of):
    source = make_source_video(source_status="downloaded")
    tail = make_job(source_video_id=source.id, kind="render")
    make_job(source_video_id=source.id, kind="translate", state="running", next_job_id=tail.id)
    assert phase_of(source) == "translating"


@pytest.mark.parametrize(
    ("state", "phase"),
    [("waiting_review", "needs_review"), ("cancelled", "needs_review"), ("failed", "failed")],
)
def test_stopped_step(app_db, make_source_video, make_job, phase_of, state, phase):
    source = make_source_video(source_status="downloaded")
    tail = make_job(source_video_id=source.id, kind="render")
    job = make_job(
        source_video_id=source.id,
        kind="extract",
        state="queued" if state == "cancelled" else state,
        next_job_id=tail.id,
    )
    if state == "cancelled":
        with app_db.transaction() as tx:
            tx.conn.execute("UPDATE jobs SET state='cancelled' WHERE id=?", (job.id,))
    assert len(list_jobs(app_db.connection(), source_video_id=source.id)) == 2
    assert phase_of(source) == phase


def test_a_superseded_waiting_job_does_not_hold_the_phase(make_source_video, make_job, phase_of):
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="tts", state="waiting_review")
    assert phase_of(source) == "needs_review"
    make_job(source_video_id=source.id, kind="translate", state="completed")
    make_job(source_video_id=source.id, kind="tts", state="completed")
    assert phase_of(source) == "voiced"


@pytest.mark.parametrize(
    ("state", "phase"),
    [
        ("waiting_job", "ai_running"),
        ("waiting_review", "needs_review"),
        ("waiting_auth", "needs_review"),
        ("completed", "awaiting_approval"),
        ("failed", "extracted"),
    ],
)
def test_ai_run(app_context, make_source_video, make_job, phase_of, state, phase):
    source = make_source_video(source_status="downloaded")
    make_job(source_video_id=source.id, kind="extract", state="completed")
    insert_run(app_context, source, state)
    assert phase_of(source) == phase
    make_job(source_video_id=source.id, kind="tts", state="running")
    assert phase_of(source) == "voicing"


@pytest.mark.parametrize(
    ("phases", "phase", "rendered"),
    [
        ([], "waiting", 0),
        (["completed", "rendering", "extracting", "needs_review"], "extracting", 1),
        (["completed", "ai_running"], "ai_running", 1),
        (["needs_review", "awaiting_approval", "waiting"], "needs_review", 0),
        (["awaiting_approval", "downloaded", "failed"], "awaiting_approval", 0),
        (["failed", "failed"], "failed", 0),
        (["failed", "completed"], "completed", 1),
        (["completed", "translated", "downloaded"], "downloaded", 1),
    ],
)
def test_batch_roll_up(phases, phase, rendered):
    progress = batch_progress(phases)
    assert (progress.phase, progress.rendered_count) == (phase, rendered)


def test_batches_expose_and_filter_by_phase(
    api_client, project, project_headers, make_batch, make_source_video, make_job
):
    batches = []
    for i in range(5):
        batch = make_batch(name=f"Run {i}", status="running")
        batches.append(batch)
        done = make_source_video(batch_id=batch.id, source_ref=f"a{i}", source_status="downloaded")
        make_job(source_video_id=done.id, kind="download", state="completed")
        if i % 2 == 0:
            make_job(source_video_id=done.id, kind="render", state="completed")
    empty = make_batch(name="Empty")
    url = f"/projects/{project.id}/batches"

    def get(**params):
        response = api_client.get(url, params=params, headers=project_headers)
        assert response.status_code == 200, response.text
        return response.json()

    items = {b["id"]: b for b in get()["items"]}
    assert [(items[b.id]["phase"], items[b.id]["rendered_count"]) for b in batches] == [
        ("completed", 1),
        ("downloaded", 0),
        ("completed", 1),
        ("downloaded", 0),
        ("completed", 1),
    ]
    assert items[batches[1].id]["status"] == "running"
    assert (items[empty.id]["phase"], items[empty.id]["rendered_count"]) == ("waiting", 0)

    first = get(phase="completed", limit=2, offset=0)
    second = get(phase="completed", limit=2, offset=2)
    assert first["total"] == second["total"] == 3
    assert len(first["items"]) == 2 and len(second["items"]) == 1
    assert first["next_cursor"] and second["next_cursor"] is None
    after = get(phase="completed", limit=2, cursor=first["next_cursor"])
    assert after["items"] == second["items"] and after["total"] == 3
    assert {b["phase"] for b in first["items"] + second["items"]} == {"completed"}
    assert get(phase="completed", search="Run 4")["total"] == 1
    assert get(phase="downloaded", status="created")["total"] == 0
    assert api_client.get(url, params={"phase": "x"}, headers=project_headers).status_code == 422

    view = api_client.get(f"/batches/{batches[0].id}", headers=project_headers).json()
    assert (view["phase"], view["rendered_count"]) == ("completed", 1)
    sources = api_client.get(
        f"/projects/{project.id}/sources",
        params={"batch_id": batches[1].id},
        headers=project_headers,
    ).json()
    assert [s["phase"] for s in sources["items"]] == ["downloaded"]
