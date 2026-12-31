"""Retry from a step: start_from "translate" | "voice" | "preview" on POST /sources/{id}/start."""

from __future__ import annotations

import json

import pytest
from frameflow.db.repositories.jobs import list_jobs
from frameflow.db.repositories.sources import update_source_video
from frameflow.domain.enums import JobKind
from frameflow.domain.segment import segment_content_hash
from render_fixtures import stale_voice
from test_workflow_start import _connect

pytestmark = pytest.mark.requires_ffmpeg


def _start(api_client, headers, source, **extra):
    return api_client.post(
        f"/sources/{source.id}/start",
        json={"expected_editor_revision": source.editor_revision, **extra},
        headers=headers,
    )


def _runs(app_db, source_id):
    return [
        dict(r)
        for r in app_db.connection().execute(
            "SELECT id, checkpoint FROM ai_runs WHERE source_id=?", (source_id,)
        )
    ]


def _with_proxy(app_db, source):
    with app_db.transaction() as tx:
        return update_source_video(
            tx, source.id, proxy_path=f"sources/{source.id}/proxy.mp4", source_hash="a" * 64
        )


def test_preview_creates_a_preview_render_and_no_ai_run(
    api_client, project_headers, render_ready_source, app_db
):
    src = render_ready_source.source
    r = _start(api_client, project_headers, src, start_from="preview")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["started"] is True and body["ai_run_id"] is None and len(body["job_ids"]) == 1
    jobs = list_jobs(app_db.connection(), source_video_id=src.id)
    assert [(j.id, j.kind) for j in jobs] == [(body["job_ids"][0], JobKind.preview_render)]
    assert _runs(app_db, src.id) == []

    # Repeating it while the preview job is live is idempotent.
    again = _start(api_client, project_headers, src, start_from="preview")
    assert again.status_code == 200 and again.json()["job_ids"] == body["job_ids"]
    assert again.json()["started"] is False
    assert len(list_jobs(app_db.connection(), source_video_id=src.id)) == 1


def test_preview_with_a_stale_voice_is_a_409(
    api_client, project_headers, render_ready_source, app_db
):
    src = render_ready_source.source
    stale_voice(app_db, render_ready_source.voice_artifacts[0])
    r = _start(api_client, project_headers, src, start_from="preview")
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "DEPENDENCIES_STALE"
    assert r.json()["details"]["causes"] == ["voice"]  # the app tells voice apart from other causes
    assert list_jobs(app_db.connection(), source_video_id=src.id) == []
    assert _runs(app_db, src.id) == []


def test_preview_checks_the_editor_revision(
    api_client, project_headers, render_ready_source
):
    src = render_ready_source.source
    r = api_client.post(
        f"/sources/{src.id}/start",
        json={"expected_editor_revision": src.editor_revision + 5, "start_from": "preview"},
        headers=project_headers,
    )
    assert r.status_code == 409 and r.json()["code"] == "REVISION_CONFLICT"


def test_voice_start_queues_a_run_that_records_the_step(
    api_client, project_headers, render_ready_source, app_db
):
    _connect(app_db)
    src = _with_proxy(app_db, render_ready_source.source)
    r = _start(api_client, project_headers, src, start_from="voice")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["started"] is True and body["ai_run_id"] and body["job_ids"] == []
    (run,) = _runs(app_db, src.id)
    assert run["id"] == body["ai_run_id"]
    assert json.loads(run["checkpoint"])["start_from"] == "voice"

    # A second click returns the active run instead of queueing another.
    again = _start(api_client, project_headers, src, start_from="voice")
    assert again.status_code == 200 and again.json()["ai_run_id"] == run["id"]
    assert len(_runs(app_db, src.id)) == 1


def test_voice_start_needs_translated_subtitles(
    api_client, project_headers, render_ready_source, app_db
):
    _connect(app_db)
    src = _with_proxy(app_db, render_ready_source.source)
    with app_db.transaction() as tx:
        for seg in render_ready_source.segments:
            tx.conn.execute(
                "UPDATE segments SET translated_text='', content_hash=? WHERE id=?",
                (segment_content_hash(seg.source_text, "", seg.start_ms, seg.end_ms, True), seg.id),
            )
    r = _start(api_client, project_headers, src, start_from="voice")
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "DEPENDENCIES_STALE"
    assert _runs(app_db, src.id) == []


@pytest.mark.parametrize("start_from", [None, "translate"])
def test_default_and_translate_are_the_full_run(
    api_client, project_headers, render_ready_source, app_db, start_from
):
    _connect(app_db)
    src = _with_proxy(app_db, render_ready_source.source)
    extra = {} if start_from is None else {"start_from": start_from}
    r = _start(api_client, project_headers, src, **extra)
    assert r.status_code == 202, r.text
    (run,) = _runs(app_db, src.id)
    assert "start_from" not in json.loads(run["checkpoint"])


def test_unknown_start_from_is_a_422(api_client, project_headers, render_ready_source):
    r = _start(api_client, project_headers, render_ready_source.source, start_from="export")
    assert r.status_code == 422
