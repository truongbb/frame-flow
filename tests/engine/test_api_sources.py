import pytest
from frameflow.domain.types import new_id


def test_list_sources_pages_newest_first(
    api_client, project, project_headers, make_source_video, frozen_clock
):
    ids = []
    for _ in range(3):
        ids.append(make_source_video().id)
        frozen_clock.advance(1)
    r1 = api_client.get(f"/projects/{project.id}/sources?limit=2", headers=project_headers).json()
    assert [i["source"]["id"] for i in r1["items"]] == ids[:0:-1] and r1["next_cursor"]
    r2 = api_client.get(
        f"/projects/{project.id}/sources?limit=2&cursor={r1['next_cursor']}",
        headers=project_headers,
    ).json()
    assert [i["source"]["id"] for i in r2["items"]] == [ids[0]] and r2["next_cursor"] is None


def test_list_sources_filters_by_batch_and_status(
    api_client, project, project_headers, make_source_video, make_batch
):
    b = make_batch()
    a = make_source_video(batch_id=b.id)
    c = make_source_video(source_status="failed")
    r = api_client.get(
        f"/projects/{project.id}/sources?batch_id={b.id}", headers=project_headers
    ).json()
    assert [i["source"]["id"] for i in r["items"]] == [a.id]
    r = api_client.get(
        f"/projects/{project.id}/sources?status=failed", headers=project_headers
    ).json()
    assert [i["source"]["id"] for i in r["items"]] == [c.id]


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=201", "cursor=%25%25%25", "status=bogus", "batch_id=x"]
)
def test_list_sources_invalid_query_422(api_client, project, project_headers, query):
    r = api_client.get(f"/projects/{project.id}/sources?{query}", headers=project_headers)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"


def test_list_sources_path_project_must_match_header(api_client, make_project, project_headers):
    other = make_project()
    assert (
        api_client.get(f"/projects/{other.id}/sources", headers=project_headers).status_code == 404
    )


def test_get_source_includes_artifact_ids_review_and_jobs(
    api_client, app_db, project_headers, make_source_video, make_artifact, make_job, frozen_clock
):
    from frameflow.db.repositories.sources import update_source_video

    s = make_source_video()
    src = make_artifact(
        kind="source", rel_path=f"sources/{s.id}/g/original.mp4", content=b"v", source_video_id=s.id
    )
    thumb = make_artifact(
        kind="thumbnail",
        rel_path=f"sources/{s.id}/g/thumbnail.jpg",
        content=b"t",
        source_video_id=s.id,
    )
    with app_db.transaction() as tx:
        update_source_video(
            tx,
            s.id,
            source_status="downloaded",
            source_path=src.path,
            thumbnail_path=thumb.path,
        )
    j1 = make_job(kind="download", source_video_id=s.id, state="completed")
    frozen_clock.advance(1)
    j2 = make_job(kind="proxy", source_video_id=s.id, state="queued")
    body = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert body["source_artifact_id"] == src.id and body["thumbnail_artifact_id"] == thumb.id
    assert body["proxy_artifact_id"] is None and body["active_extraction_status"] is None
    assert body["source_size_bytes"] == 1
    assert body["review"]["state"] == "processing"
    assert [j["id"] for j in body["jobs"]] == [j2.id, j1.id]


def test_get_source_size_is_null_before_the_video_is_downloaded(
    api_client, project_headers, make_source_video
):
    s = make_source_video()
    body = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert body["source_size_bytes"] is None
    listed = api_client.get(f"/projects/{s.project_id}/sources", headers=project_headers).json()
    assert "source_size_bytes" not in listed["items"][0]


def test_summary_current_job_is_latest_non_terminal_job(
    api_client, project_headers, make_source_video, make_job, frozen_clock
):
    s = make_source_video()
    make_job(kind="download", source_video_id=s.id, state="completed")
    frozen_clock.advance(1)
    run = make_job(kind="extract", source_video_id=s.id, state="running")
    frozen_clock.advance(1)
    make_job(kind="translate", source_video_id=s.id, state="created")
    body = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert body["current_job"]["id"] == run.id
    done = make_source_video()
    make_job(kind="download", source_video_id=done.id, state="completed")
    assert (
        api_client.get(f"/sources/{done.id}", headers=project_headers).json()["current_job"] is None
    )


def test_summary_latest_render_reports_job_state_and_revision(
    api_client, project_headers, make_source_video, make_job, frozen_clock
):
    s = make_source_video()
    assert (
        api_client.get(f"/sources/{s.id}", headers=project_headers).json()["latest_render"] is None
    )
    make_job(kind="render", source_video_id=s.id, state="completed")
    frozen_clock.advance(1)
    newer = make_job(kind="render", source_video_id=s.id, state="queued")
    frozen_clock.advance(1)
    make_job(kind="preview_render", source_video_id=s.id, state="queued")
    lr = api_client.get(f"/sources/{s.id}", headers=project_headers).json()["latest_render"]
    assert (lr["job_id"], lr["state"], lr["revision"], lr["snapshot_id"]) == (
        newer.id,
        "queued",
        newer.revision,
        None,
    )


def test_summary_latest_render_reads_snapshot_id_from_job_input(
    api_client, app_db, project, project_headers, make_source_video, make_job
):
    from frameflow.db.repositories.job_inputs import set_job_input  # M3, migration 0005

    s = make_source_video()
    job = make_job(kind="render", source_video_id=s.id, state="queued")
    sid = new_id()
    with app_db.transaction() as tx:
        set_job_input(tx, job.id, {"snapshot_id": sid, "purpose": "final"})
    detail = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert detail["latest_render"]["snapshot_id"] == sid
    listed = api_client.get(f"/projects/{project.id}/sources", headers=project_headers).json()
    item = next(i for i in listed["items"] if i["source"]["id"] == s.id)
    assert item["latest_render"]["snapshot_id"] == sid


def test_get_source_other_project_404(api_client, make_project, make_source_video, project_headers):
    other = make_project()
    s = make_source_video(project_id=other.id)
    assert api_client.get(f"/sources/{s.id}", headers=project_headers).status_code == 404
