"""Start by workflow mode and the chain → AI run hand-off (workflow modes, Task 5)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from frameflow.db.repositories.extractions import insert_extraction
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.localization import get_or_create_localization_run
from frameflow.db.repositories.segments import insert_segments
from frameflow.db.repositories.sources import get_source_video, set_active_extraction
from frameflow.db.repositories.workflow import (
    put_workflow_settings,
    set_source_workflow,
    set_workflow_blocked,
)
from frameflow.domain.enums import JobAttemptState, JobKind, JobState
from frameflow.domain.extraction import Extraction
from frameflow.domain.segment import Segment, segment_content_hash
from frameflow.domain.types import new_id
from frameflow.domain.workflow import WorkflowSettings
from frameflow.jobs.service import start_attempt, transition_job
from frameflow.media.localization.common import load_job_input
from test_api_setup import BOX, _put, _spec, _start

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


def _mode(app_db, source_id, mode, note=None):
    with app_db.transaction() as tx:
        set_source_workflow(tx, source_id, mode=mode, note=note)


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


def _activate(app_db, source_id, *, translated):
    """Give the source a new active extraction with one cue, translated or not."""
    text = "Xin chào" if translated else None
    with app_db.transaction() as tx:
        ext = Extraction(
            id=new_id(),
            source_video_id=source_id,
            mode="ocr",
            config_revision=1,
            status="no_content",
            created_at=tx.now_iso,
        )
        insert_extraction(tx, ext)
        set_active_extraction(tx, source_id, ext.id)
        insert_segments(
            tx,
            [
                Segment(
                    id=new_id(),
                    extraction_id=ext.id,
                    source_video_id=source_id,
                    ordinal=0,
                    start_ms=0,
                    end_ms=1000,
                    source_text="你好",
                    translated_text=text,
                    content_hash=segment_content_hash("你好", text, 0, 1000, True),
                    updated_at=tx.now_iso,
                )
            ],
        )
    return ext.id


def _froze_translate(app_db, job_id, extraction_id):
    """Record the extraction a translate job ran on (its frozen localization run)."""
    with app_db.transaction() as tx:
        get_or_create_localization_run(
            tx,
            job_id=job_id,
            resolved={"kind": "translate", "active_extraction_id": extraction_id},
        )


def _jobs(app_db, response):
    return [get_job(app_db.connection(), job_id) for job_id in response.json()["job_ids"]]


def test_manual_start_unchanged(client, project_headers, make_downloaded, app_db):
    # Explicit manual wins over an AI default, and behaves exactly like before.
    _connect(app_db)
    with app_db.transaction() as tx:
        put_workflow_settings(
            tx, WorkflowSettings(default_mode="ai_auto", ai_connection_id="connection")
        )
    for override in ("manual", None):
        src = make_downloaded()
        if override:
            _mode(app_db, src.id, override)
        else:
            with app_db.transaction() as tx:
                put_workflow_settings(tx, WorkflowSettings(ai_connection_id="connection"))
        assert (
            _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
            == 200
        )
        started = _start(client, project_headers, src.id, until="translated")
        assert started.status_code == 202, started.text
        jobs = _jobs(app_db, started)
        assert [j.kind for j in jobs] == [JobKind.proxy, JobKind.extract, JobKind.translate]
        assert started.json()["ai_run_id"] is None
        assert all("handoff" not in (get_job_input(app_db.connection(), j.id) or {}) for j in jobs)
        for job in jobs:
            _complete(app_db, job.id)
        assert _runs(app_db, src.id) == []
        # The manual voice check is untouched: voiced still needs a reference.
        src2 = make_downloaded()
        if override:
            _mode(app_db, src2.id, override)
        assert (
            _put(client, project_headers, src2.id, render_spec=_spec(subtitle_box=BOX)).status_code
            == 200
        )
        missing = _start(client, project_headers, src2.id, until="voiced")
        assert missing.status_code == 409 and "reference clip" in missing.json()["message"]


def test_ai_review_chain_stops_at_translate_then_starts_run(
    client, project_headers, make_downloaded, app_db
):
    _connect(app_db)
    src = make_downloaded()
    _mode(app_db, src.id, "ai_review", note="giữ tên riêng")
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    # No voice reference is needed: the AI does TTS and preview, the chain stops at translate.
    started = _start(client, project_headers, src.id, until="preview_rendered")
    assert started.status_code == 202, started.text
    jobs = _jobs(app_db, started)
    assert [j.kind for j in jobs] == [JobKind.proxy, JobKind.extract, JobKind.translate]
    assert jobs[-1].next_job_id is None
    last_input = get_job_input(app_db.connection(), jobs[-1].id)
    assert last_input["handoff"] == {"mode": "ai_review"}
    # The translate input itself is preserved and still loads for the translate handler.
    assert last_input["kind"] == "translate" and last_input["scope"] == "auto"
    ctx = SimpleNamespace(db=app_db, job=jobs[-1])
    assert load_job_input(ctx).kind == "translate"
    assert "source_start_chain_key" in get_job_input(app_db.connection(), jobs[0].id)
    for job in jobs[:-1]:
        _complete(app_db, job.id)
        assert _runs(app_db, src.id) == []
    _complete(app_db, jobs[-1].id)
    assert get_job(app_db.connection(), jobs[-1].id).state == JobState.completed
    runs = _runs(app_db, src.id)
    assert [(r["mode"], r["state"], r["goal"]) for r in runs] == [
        ("ai_review", "queued", "giữ tên riêng")
    ]
    kinds = {j.kind for j in list_jobs(app_db.connection(), source_video_id=src.id)}
    assert JobKind.tts not in kinds and JobKind.preview_render not in kinds
    assert _blocked(app_db, src.id) is None


def test_ai_auto_runs_only_download_proxy_then_run(
    client, project_headers, make_downloaded, make_source_video, app_db
):
    _connect(app_db)
    # Downloaded without a proxy and without any setup: only the proxy step, then the run.
    src = make_downloaded()
    _mode(app_db, src.id, "ai_auto")
    started = _start(client, project_headers, src.id, until="voiced")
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
    _mode(app_db, remote.id, "ai_auto")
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
    _mode(app_db, ready.id, "ai_auto")
    direct = _start(client, project_headers, ready.id)
    assert direct.status_code == 202, direct.text
    assert direct.json()["job_ids"] == []
    runs = _runs(app_db, ready.id)
    assert [r["mode"] for r in runs] == ["ai_auto"]
    assert direct.json()["ai_run_id"] == runs[0]["id"]
    assert list_jobs(app_db.connection(), source_video_id=ready.id) == []


def test_ai_auto_start_requires_download(client, project_headers, make_source_video, app_db):
    _connect(app_db)
    remote = make_source_video()
    _mode(app_db, remote.id, "ai_auto")
    r = _start(client, project_headers, remote.id)
    assert r.status_code == 409 and r.json()["code"] == "SOURCE_NOT_READY", r.text


def test_handoff_without_connection_marks_blocked_and_completes(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    _mode(app_db, src.id, "ai_auto")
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


def test_direct_ai_start_without_connection_is_refused(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded(proxy_path=PROXY)
    _mode(app_db, src.id, "ai_auto")
    r = _start(client, project_headers, src.id)
    assert r.status_code == 409 and r.json()["code"] == "AI_CONFIG_MISSING", r.text
    assert _runs(app_db, src.id) == []


def test_double_start_creates_one_run(client, project_headers, make_downloaded, app_db):
    _connect(app_db)
    src = make_downloaded(proxy_path=PROXY)
    _mode(app_db, src.id, "ai_auto")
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
    _mode(app_db, other.id, "ai_auto")
    chain = _start(client, project_headers, other.id)
    (proxy,) = _jobs(app_db, chain)
    with app_db.transaction() as tx:
        from frameflow.ai import runs
        from frameflow.db.repositories.sources import get_source_video
        from frameflow.domain.workflow import WorkflowMode

        runs.start_mode_run(
            tx,
            source=get_source_video(tx.conn, other.id),
            mode=WorkflowMode.ai_auto,
            settings=WorkflowSettings(ai_connection_id="connection-2"),
            note=None,
        )
    _complete(app_db, proxy.id)
    assert len(_runs(app_db, other.id)) == 1


def test_start_ready_includes_downloaded_ai_auto(
    client, project_headers, make_downloaded, make_batch, app_db
):
    _connect(app_db)
    batch = make_batch(input_count=4)
    auto = make_downloaded(batch_id=batch.id)
    review_unset = make_downloaded(batch_id=batch.id)
    review_ready = make_downloaded(batch_id=batch.id)
    manual_unset = make_downloaded(batch_id=batch.id)
    _mode(app_db, auto.id, "ai_auto")
    _mode(app_db, review_unset.id, "ai_review")
    _mode(app_db, review_ready.id, "ai_review")
    _mode(app_db, manual_unset.id, "manual")
    # ai_review needs today's setup but no voice reference.
    assert (
        _put(
            client, project_headers, review_ready.id, render_spec=_spec(subtitle_box=BOX)
        ).status_code
        == 200
    )
    r = client.post(
        f"/batches/{batch.id}/start-ready", json={"until": "voiced"}, headers=project_headers
    )
    assert r.status_code == 200, r.text
    results = {x["source_id"]: x for x in r.json()["results"]}
    assert set(results) == {auto.id, review_ready.id}
    assert all(x["started"] and x["error_code"] is None for x in results.values())
    assert [get_job(app_db.connection(), j).kind for j in results[auto.id]["job_ids"]] == [
        JobKind.proxy
    ]
    assert get_job(app_db.connection(), results[review_ready.id]["job_ids"][-1]).kind == (
        JobKind.translate
    )
    assert list_jobs(app_db.connection(), source_video_id=review_unset.id) == []
    assert list_jobs(app_db.connection(), source_video_id=manual_unset.id) == []

    # Once the AI run exists, the ai_auto source is no longer "ready".
    _complete(app_db, results[auto.id]["job_ids"][0])
    assert len(_runs(app_db, auto.id)) == 1
    again = client.post(
        f"/batches/{batch.id}/start-ready", json={"until": "voiced"}, headers=project_headers
    ).json()["results"]
    assert auto.id not in {x["source_id"] for x in again}


@pytest.mark.parametrize("mode", ["ai_review", "ai_auto"])
@pytest.mark.parametrize("start_from", ["extract", "translate", "tts"])
def test_stage_rerun_refused_in_ai_modes(
    client, project_headers, make_downloaded, app_db, mode, start_from
):
    _connect(app_db)
    src = make_downloaded(proxy_path=PROXY)
    _mode(app_db, src.id, mode)
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    r = _start(client, project_headers, src.id, start_from=start_from)
    assert r.status_code == 422, r.text
    assert r.json()["message"] == "Ask the AI to continue instead"
    assert list_jobs(app_db.connection(), source_video_id=src.id) == []
    assert _runs(app_db, src.id) == []
    # The download icon on an already-downloaded source stays a no-op.
    noop = _start(client, project_headers, src.id, start_from="download")
    assert noop.status_code == 200 and noop.json()["started"] is False


def test_blocked_ai_review_with_translation_done_starts_run_directly(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    _mode(app_db, src.id, "ai_review")
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    first = _start(client, project_headers, src.id, until="preview_rendered")
    assert first.status_code == 202, first.text
    chain = _jobs(app_db, first)
    # The translate job ran on the active extraction (handlers are not run in this test).
    extraction_id = _activate(app_db, src.id, translated=False)
    _froze_translate(app_db, chain[-1].id, extraction_id)
    for job in chain:
        _complete(app_db, job.id)
    assert _runs(app_db, src.id) == []
    assert _blocked(app_db, src.id) == "ai_config_missing"
    jobs_before = len(list_jobs(app_db.connection(), source_video_id=src.id))

    _connect(app_db)
    again = _start(client, project_headers, src.id, until="preview_rendered")
    assert again.status_code == 202, again.text
    body = again.json()
    assert body["job_ids"] == [] and body["ai_run_id"]
    # No extract/translate chain is rebuilt: the saved translation is kept.
    assert len(list_jobs(app_db.connection(), source_video_id=src.id)) == jobs_before
    assert [r["mode"] for r in _runs(app_db, src.id)] == ["ai_review"]
    assert _blocked(app_db, src.id) is None


def test_blocked_ai_review_ignores_translation_of_an_older_extraction(
    client, project_headers, make_downloaded, app_db
):
    """T7: a translate job that ran on a replaced extraction does not skip the chain."""
    src = make_downloaded()
    _mode(app_db, src.id, "ai_review")
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    first = _start(client, project_headers, src.id, until="preview_rendered")
    chain = _jobs(app_db, first)
    old = _activate(app_db, src.id, translated=False)
    _froze_translate(app_db, chain[-1].id, old)
    for job in chain:
        _complete(app_db, job.id)
    assert _blocked(app_db, src.id) == "ai_config_missing"
    _activate(app_db, src.id, translated=False)  # the user re-extracted after the block

    _connect(app_db)
    again = _start(client, project_headers, src.id, until="preview_rendered")
    assert again.status_code == 202, again.text
    kinds = [j.kind for j in _jobs(app_db, again)]
    assert JobKind.extract in kinds and kinds[-1] == JobKind.translate
    assert again.json()["ai_run_id"] is None


def test_ai_review_start_on_translated_source_continues_on_active_extraction(
    client, project_headers, make_downloaded, app_db
):
    """I1 / spec §5.6: Start on a video that already has subtitles + translation goes straight
    to the AI run on the active extraction, without a new extract → translate chain."""
    _connect(app_db)
    src = make_downloaded()
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    extraction_id = _activate(app_db, src.id, translated=True)
    _mode(app_db, src.id, "ai_review", note="giữ tên riêng")
    jobs_before = len(list_jobs(app_db.connection(), source_video_id=src.id))
    started = _start(client, project_headers, src.id, until="preview_rendered")
    assert started.status_code == 202, started.text
    body = started.json()
    assert body["job_ids"] == [] and body["ai_run_id"]
    assert len(list_jobs(app_db.connection(), source_video_id=src.id)) == jobs_before
    assert get_source_video(app_db.connection(), src.id).active_extraction_id == extraction_id
    assert [(r["mode"], r["goal"]) for r in _runs(app_db, src.id)] == [
        ("ai_review", "giữ tên riêng")
    ]
    # An untranslated source still gets the extract → translate draft first.
    fresh = make_downloaded()
    _mode(app_db, fresh.id, "ai_review")
    assert (
        _put(client, project_headers, fresh.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    chain = _start(client, project_headers, fresh.id, until="preview_rendered")
    assert [j.kind for j in _jobs(app_db, chain)][-1] == JobKind.translate


def test_blocked_flag_clears_on_manual_start_mode_change_and_run_start(
    client, project_headers, make_downloaded, app_db
):
    """I5: "Cần cấu hình AI" clears on a manual Start, a mode change and a run start, and is
    never shown for a video whose effective mode is manual."""
    from frameflow.ai.runs import start_mode_run

    def status(source_id):
        got = client.get(f"/sources/{source_id}", headers=project_headers)
        assert got.status_code == 200, got.text
        return got.json()["workflow_status"]

    def block(source_id):
        with app_db.transaction() as tx:
            set_workflow_blocked(tx, source_id, "ai_config_missing")

    # Manual effective mode: never shown; a manual Start clears the flag.
    src = make_downloaded()
    _mode(app_db, src.id, "manual")
    block(src.id)
    assert status(src.id) == "none"
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    started = _start(client, project_headers, src.id, until="translated")
    assert started.status_code == 202, started.text
    assert _blocked(app_db, src.id) is None

    # AI mode: shown; changing the mode clears it, re-saving the same mode does not.
    other = make_downloaded()
    _mode(app_db, other.id, "ai_auto")
    block(other.id)
    assert status(other.id) == "ai_config_missing"
    put_same = client.put(
        f"/sources/{other.id}/workflow",
        json={"mode": "ai_auto", "note": "x"},
        headers=project_headers,
    )
    assert put_same.status_code == 200, put_same.text
    assert _blocked(app_db, other.id) == "ai_config_missing"
    changed = client.put(
        f"/sources/{other.id}/workflow",
        json={"mode": "ai_review", "note": "x"},
        headers=project_headers,
    )
    assert changed.status_code == 200, changed.text
    assert _blocked(app_db, other.id) is None

    # Any run start (hand-off, continue, Editor AI tab) clears it.
    _connect(app_db)
    block(other.id)
    with app_db.transaction() as tx:
        source = get_source_video(tx.conn, other.id)
        run_id = start_mode_run(
            tx,
            source=source,
            mode="ai_review",
            settings=WorkflowSettings(ai_connection_id="connection"),
            note=None,
        )
    assert run_id and _blocked(app_db, other.id) is None
    assert status(other.id) == "ai_running"
