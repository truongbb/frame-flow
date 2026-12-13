from frameflow.db.repositories.jobs import get_job
from frameflow.domain.enums import JobKind
from frameflow.domain.hashing import sha256_json
from frameflow.jobs.service import create_job, enqueue_job, start_attempt


def test_render_enqueue_and_preview(api_client, project_headers, render_ready_source):
    src = render_ready_source.source
    for route, kind in [("render", "render"), ("preview-render", "preview_render")]:
        r = api_client.post(
            f"/sources/{src.id}/{route}",
            json={"expected_editor_revision": src.editor_revision},
            headers=project_headers,
        )
        assert r.status_code == 202, r.text
        data = r.json()
        assert set(data) == {"snapshot_id", "job_id", "job_revision"}
        j = api_client.get(f"/jobs/{data['job_id']}", headers=project_headers).json()
        assert j["kind"] == kind and j["snapshot_id"] == data["snapshot_id"]


def test_render_revision_and_scope(api_client, project_headers, render_ready_source, make_project):
    src = render_ready_source.source
    r = api_client.post(
        f"/sources/{src.id}/render", json={"expected_editor_revision": 99}, headers=project_headers
    )
    assert r.status_code == 409 and r.json()["code"] == "REVISION_CONFLICT"
    other = make_project()
    assert (
        api_client.post(
            f"/sources/{src.id}/render",
            json={"expected_editor_revision": src.editor_revision},
            headers={"X-FrameFlow-Project": other.id},
        ).status_code
        == 404
    )


def test_job_cancel_signals_after_commit(
    api_client, app_context, app_db, project, project_headers, make_source_video
):
    src = make_source_video()
    with app_db.transaction() as tx:
        job = enqueue_job(
            tx,
            create_job(
                tx,
                kind=JobKind.proxy,
                project_id=project.id,
                source_video_id=src.id,
                input_snapshot_hash=sha256_json({}),
            ).id,
        )
        start_attempt(tx, job.id)
    calls = []

    class Worker:
        def wake(self):
            calls.append("wake")

        def request_cancel(self, jid):
            assert get_job(app_db.connection(), jid).state == "cancelled"
            calls.append(jid)

    app_context.worker = Worker()
    r = api_client.post(f"/jobs/{job.id}/cancel", headers=project_headers)
    assert r.status_code == 200 and r.json()["active_attempt_id"] is None
    assert job.id in calls
    assert (
        api_client.post(f"/jobs/{job.id}/retry", json={}, headers=project_headers).json()["state"]
        == "queued"
    )


def test_projectless_job_visible(api_client, project_headers, app_db):
    with app_db.transaction() as tx:
        j = create_job(
            tx,
            kind=JobKind.tool_update,
            project_id=None,
            source_video_id=None,
            input_snapshot_hash=sha256_json({}),
        )
    assert api_client.get(f"/jobs/{j.id}", headers=project_headers).status_code == 200


def test_openapi_has_routes(api_client):
    schema = api_client.app.openapi()
    assert "/sources/{source_id}/render" in schema["paths"]
    assert "JobView" in schema["components"]["schemas"]
