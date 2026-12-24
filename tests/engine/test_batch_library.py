"""Batch names and pagination remain stable across project navigation/restarts."""


def test_batch_name_default_custom_and_project_numbering(api_client, project, project_headers, tmp_path):
    def create(index, name=None):
        path = tmp_path / f"clip-{index}.mp4"
        path.write_bytes(f"video {index}".encode())
        return api_client.post(
            f"/projects/{project.id}/batches", headers=project_headers,
            json={"name": name, "inputs": [{"kind": "file", "value": str(path)}]},
        )
    first = create(1)
    assert first.status_code == 201, first.text
    assert first.json()["batch"]["name"] == "Batch 1"
    custom = create(2, "  Channel December  ")
    assert custom.status_code == 201, custom.text
    assert custom.json()["batch"]["name"] == "Channel December"
    assert create(3, "   ").json()["batch"]["name"] == "Batch 3"
    saved = api_client.get(f"/batches/{custom.json()['batch']['id']}", headers=project_headers)
    assert saved.json()["batch"]["name"] == "Channel December"


def test_batch_library_pages_search_and_project_isolation(api_client, project, project_headers, make_batch, make_project):
    wanted = [make_batch(name=f"Channel {i}") for i in range(23)]
    other = make_project()
    make_batch(project_id=other.id, name="Other project")
    url = f"/projects/{project.id}/batches"
    page = api_client.get(url, params={"limit": 20}, headers=project_headers)
    assert page.status_code == 200, page.text
    data = page.json()
    assert data["total"] == 23 and len(data["items"]) == 20 and data["next_cursor"]
    tail = api_client.get(url, params={"limit": 20, "cursor": data["next_cursor"]}, headers=project_headers).json()
    assert tail["next_cursor"] is None and len(tail["items"]) == 3
    assert {b["id"] for b in data["items"] + tail["items"]} == {b.id for b in wanted}
    match = api_client.get(url, params={"search": "Channel 22"}, headers=project_headers).json()
    assert match["total"] == 1 and match["items"][0]["name"] == "Channel 22"
    malformed = api_client.get(url, params={"cursor": "invalid"}, headers=project_headers)
    assert malformed.status_code == 422
    foreign = api_client.get(f"/projects/{other.id}/batches", headers=project_headers)
    assert foreign.status_code == 404


def test_project_activity_excludes_created_pipeline_tails(api_client, project, make_job):
    make_job(project_id=project.id, kind="render", state="created")
    assert api_client.get("/projects?activity=rendering").json() == []
    make_job(project_id=project.id, kind="download", state="queued")
    assert [p["id"] for p in api_client.get("/projects?activity=downloading").json()] == [project.id]


def test_batch_library_numbered_pages_and_status_filter(api_client, project, project_headers, make_batch):
    for i in range(7):
        make_batch(name=f"Run {i}", status="failed" if i % 3 == 0 else "completed")
    url = f"/projects/{project.id}/batches"
    first = api_client.get(url, params={"limit": 3, "offset": 0}, headers=project_headers).json()
    third = api_client.get(url, params={"limit": 3, "offset": 6}, headers=project_headers).json()
    assert first["total"] == 7 and len(first["items"]) == 3 and first["next_cursor"]
    assert third["total"] == 7 and len(third["items"]) == 1 and third["next_cursor"] is None
    ids = {b["id"] for b in first["items"]} | {b["id"] for b in third["items"]}
    middle = api_client.get(url, params={"limit": 3, "offset": 3}, headers=project_headers).json()
    assert len(ids | {b["id"] for b in middle["items"]}) == 7
    failed = api_client.get(url, params={"status": "failed"}, headers=project_headers).json()
    assert failed["total"] == 3 and {b["status"] for b in failed["items"]} == {"failed"}
    both = api_client.get(url, params={"status": "failed", "search": "Run 6"}, headers=project_headers).json()
    assert both["total"] == 1 and both["items"][0]["name"] == "Run 6"
    bad = api_client.get(url, params={"status": "unknown"}, headers=project_headers)
    assert bad.status_code == 422


def test_source_list_offset_search_and_total(api_client, project, project_headers, make_batch, make_source_video):
    batch = make_batch(name="Clips", input_count=5)
    for i in range(5):
        make_source_video(batch_id=batch.id, title=f"Noodle vlog {i}", source_ref=f"ref-{i}")
    make_source_video(title="Other batch")
    url = f"/projects/{project.id}/sources"
    page = api_client.get(url, params={"batch_id": batch.id, "limit": 2, "offset": 4}, headers=project_headers).json()
    assert page["total"] == 5 and len(page["items"]) == 1
    found = api_client.get(url, params={"batch_id": batch.id, "search": "vlog 3"}, headers=project_headers).json()
    assert found["total"] == 1 and found["items"][0]["source"]["title"] == "Noodle vlog 3"
    by_ref = api_client.get(url, params={"batch_id": batch.id, "search": "REF-1"}, headers=project_headers).json()
    assert by_ref["total"] == 1


def test_project_summary_counts_batches_and_video_phases(
    api_client, app_db, project, project_headers, make_job, tmp_path
):
    empty = api_client.get(f"/projects/{project.id}/summary").json()
    assert empty == {
        "batch_count": 0, "video_count": 0, "completed_count": 0, "running_count": 0,
        "attention_count": 0, "failed_count": 0, "last_activity_at": project.updated_at,
    }
    paths = [tmp_path / f"clip-{i}.mp4" for i in range(5)]
    for i, path in enumerate(paths):
        path.write_bytes(f"video {i}".encode())
    for group in (paths[:2], paths[2:]):
        created = api_client.post(
            f"/projects/{project.id}/batches", headers=project_headers,
            json={"name": None, "inputs": [{"kind": "file", "value": str(p)} for p in group]},
        )
        assert created.status_code == 201, created.text
    # Adding a batch counts as activity before any job exists.
    added = api_client.get(f"/projects/{project.id}/summary").json()["last_activity_at"]
    newest = app_db.connection().execute("SELECT MAX(created_at) FROM batches").fetchone()[0]
    assert added >= newest
    sources = [row[0] for row in app_db.connection().execute("SELECT id FROM source_videos ORDER BY rowid")]
    jobs = [("render", "completed"), ("extract", "running"), ("extract", "waiting_review"), ("translate", "failed")]
    for source_id, (kind, state) in zip(sources, jobs, strict=False):
        make_job(kind=kind, state=state, project_id=project.id, source_video_id=source_id)
    summary = api_client.get(f"/projects/{project.id}/summary").json()
    assert summary.pop("last_activity_at") >= project.updated_at
    assert summary == {
        "batch_count": 2, "video_count": 5, "completed_count": 1, "running_count": 1,
        "attention_count": 1, "failed_count": 1,
    }
    missing = "00000000-0000-4000-8000-000000000000"
    assert api_client.get(f"/projects/{missing}/summary").status_code == 404
