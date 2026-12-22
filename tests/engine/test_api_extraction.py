import pytest
from extraction_fixtures import (
    FAKE_CATALOG,
    FakeAsrBackend,
    FakeSeparationBackend,
    apply_outcome_as_worker,
    enqueue,
    fake_backends,
    make_handler_ctx,
    register_source_file,
    save_config,
)
from frameflow.api.routes.tools import get_model_registry
from frameflow.db.editor_revision import cas_editor_revision
from frameflow.db.repositories.extractions import get_extraction
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job
from frameflow.db.repositories.segments import update_segment
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import JobKind, ReviewStatus
from frameflow.domain.segment import segment_content_hash
from frameflow.jobs.handlers import RECOVERY_HOOKS, get_handler
from frameflow.jobs.service import cancel_job
from frameflow.media.extraction.backends import AsrCue
from frameflow.media.extraction.handler import ExtractHandler
from frameflow.media.extraction.service import fail_interrupted_extractions
from frameflow.media.separation.handler import SeparateHandler
from media_fixtures import make_clip

pytestmark = pytest.mark.requires_ffmpeg
REGION = {"x": 0, "y": 0.8, "width": 1, "height": 0.2}


@pytest.fixture
def client(api_client, extract_setup):
    api_client.app.dependency_overrides[get_model_registry] = lambda: extract_setup.registry
    yield api_client
    api_client.app.dependency_overrides.clear()


@pytest.fixture
def downloaded_source_without_config(
    app_db, project, make_source_video, make_artifact, ffmpeg_tools, tmp_path
):
    clip = make_clip(ffmpeg_tools, tmp_path / "n.mp4", duration_s=2.0)
    return register_source_file(
        app_db, project, make_source_video(duration_ms=2000), clip, make_artifact=make_artifact
    )


def start(client, headers, source):
    cfg = client.get(f"/sources/{source.id}", headers=headers).json()["extraction_config"]
    return client.post(
        f"/sources/{source.id}/extract",
        json={"config_revision": cfg["revision"], "source_hash": source.source_hash},
        headers=headers,
    )


def test_put_extraction_config_creates_then_requires_revision(
    client, project_headers, downloaded_source_without_config
):
    src = downloaded_source_without_config
    url = f"/sources/{src.id}/extraction-config"
    body = {"expected_revision": None, "mode": "ocr", "region": REGION}
    r1 = client.put(url, json=body, headers=project_headers)
    assert (
        r1.status_code == 200
        and r1.json()["revision"] == 1
        and r1.json()["source_hash"] == src.source_hash
    )
    r2 = client.put(url, json=body, headers=project_headers)
    assert r2.status_code == 409 and r2.json()["code"] == "REVISION_CONFLICT"
    assert r2.json()["details"]["current_revision"] == 1
    r3 = client.put(
        url, json={**body, "expected_revision": 1, "sample_fps": 3.0}, headers=project_headers
    )
    assert r3.status_code == 200 and r3.json()["revision"] == 2 and r3.json()["sample_fps"] == 3.0


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"mode": "ocr", "region": None}, "body.region"),
        ({"sample_fps": 6.0}, "body.sample_fps"),
        ({"ocr_model_id": "fake-asr-1"}, "body.ocr_model_id"),
        ({"asr_model_id": "nope"}, "body.asr_model_id"),
    ],
)
def test_put_extraction_config_validation_errors(
    client, project_headers, downloaded_source, patch, field
):
    body = {"expected_revision": 1, "mode": "asr", "region": None, **patch}
    r = client.put(
        f"/sources/{downloaded_source.id}/extraction-config", json=body, headers=project_headers
    )
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"
    assert field in r.json()["field_errors"]


def test_extract_returns_job_and_extraction_ids(client, project_headers, app_db, downloaded_source):
    r = start(client, project_headers, downloaded_source)
    assert r.status_code == 202
    conn = app_db.connection()
    job = get_job(conn, r.json()["job_id"])
    ext = get_extraction(conn, r.json()["extraction_id"])
    assert (job.kind, job.state) == ("extract", "queued")
    assert (ext.status, ext.job_id) == ("queued", job.id)


def test_extract_rejects_stale_revision_hash_and_unready_source(
    client, project_headers, downloaded_source, make_source_video, app_db
):
    url = f"/sources/{downloaded_source.id}/extract"
    r = client.post(
        url,
        json={"config_revision": 9, "source_hash": downloaded_source.source_hash},
        headers=project_headers,
    )
    assert (r.status_code, r.json()["code"]) == (409, "REVISION_CONFLICT")
    r = client.post(
        url, json={"config_revision": 1, "source_hash": "0" * 64}, headers=project_headers
    )
    assert (r.status_code, r.json()["code"]) == (409, "SOURCE_HASH_MISMATCH")
    pending = make_source_video()
    save_config(app_db, pending.id, mode="asr")
    r = client.post(
        f"/sources/{pending.id}/extract",
        json={"config_revision": 1, "source_hash": "0" * 64},
        headers=project_headers,
    )
    assert (r.status_code, r.json()["code"]) == (409, "SOURCE_NOT_READY")


def test_extract_rejects_uninstalled_model(
    api_client, project_headers, downloaded_source, fake_registry
):
    api_client.app.dependency_overrides[get_model_registry] = lambda: fake_registry
    try:
        r = start(api_client, project_headers, downloaded_source)
    finally:
        api_client.app.dependency_overrides.clear()
    assert (r.status_code, r.json()["code"]) == (409, "MODEL_NOT_INSTALLED")
    assert r.json()["details"]["model_id"] == "fake-asr-1"


def test_separate_enqueues_job_and_validates(
    client, project_headers, app_db, downloaded_source, make_source_video
):
    r = client.post(f"/sources/{downloaded_source.id}/separate", json={}, headers=project_headers)
    assert r.status_code == 202
    job = get_job(app_db.connection(), r.json()["job_id"])
    assert (job.kind, job.state) == ("separate", "queued")
    assert get_job_input(app_db.connection(), job.id)["request"]["policy"] == "required"
    r = client.post(
        f"/sources/{downloaded_source.id}/separate",
        json={"music_stream_index": -1},
        headers=project_headers,
    )
    assert r.status_code == 422
    r = client.post(
        f"/sources/{downloaded_source.id}/separate",
        json={"model_id": "fake-asr-1"},
        headers=project_headers,
    )
    assert r.status_code == 422 and "body.model_id" in r.json()["field_errors"]
    r = client.post(f"/sources/{make_source_video().id}/separate", json={}, headers=project_headers)
    assert (r.status_code, r.json()["code"]) == (409, "SOURCE_NOT_READY")


def test_default_separate_request_uses_detected_bgm_without_installed_model(
    api_client,
    project_headers,
    app_db,
    app_data_dir,
    project,
    make_source_video,
    make_artifact,
    ffmpeg_tools,
    fake_registry,
    tmp_path,
):
    clip = make_clip(ffmpeg_tools, tmp_path / "m.mkv", duration_s=2.0, music_track=True)
    src = register_source_file(
        app_db,
        project,
        make_source_video(duration_ms=2000),
        clip,
        make_artifact=make_artifact,
        name="original.mkv",
    )
    r = api_client.post(f"/sources/{src.id}/separate", json={}, headers=project_headers)
    assert r.status_code == 202
    backend = FakeSeparationBackend()
    handler = SeparateHandler(
        tools=ffmpeg_tools, registry=fake_registry, backends=fake_backends(separation=backend)
    )
    out = handler(
        make_handler_ctx(
            app_db, get_job(app_db.connection(), r.json()["job_id"]), app_data_dir=app_data_dir
        )
    )
    assert out.state == "completed" and backend.calls == []
    assert (
        get_source_video(app_db.connection(), src.id).separation_artifact_ids.vocals_artifact_id
        is None
    )


def _edit_and_wait(app_db, app_data_dir, src, extract_setup):
    from frameflow.db.repositories.segments import list_active_segments

    seg = list_active_segments(app_db.connection(), src.active_extraction_id)[0]
    with app_db.transaction() as tx:
        cas_editor_revision(
            tx,
            src.id,
            expected_editor_revision=src.editor_revision,
            expected_active_extraction_id=src.active_extraction_id,
        )
        update_segment(
            tx,
            seg.model_copy(
                update={
                    "source_text": "改过的",
                    "review_status": ReviewStatus.edited,
                    "user_edited_at": "2026-12-11T08:00:00.000Z",
                    "content_hash": segment_content_hash(
                        "改过的", None, seg.start_ms, seg.end_ms, True
                    ),
                }
            ),
        )
    job, ext = enqueue(app_db, src, registry=extract_setup.registry)
    out = extract_setup.handler(cues=[AsrCue(0, 900, "新的", 0.9)])(
        make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    )
    apply_outcome_as_worker(app_db, job.id, out)
    return job, ext


@pytest.fixture
def first_activated(app_db, app_data_dir, downloaded_source, extract_setup):
    job, _ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    out = extract_setup.handler(cues=[AsrCue(0, 1000, "你好", 0.9)])(
        make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    )
    apply_outcome_as_worker(app_db, job.id, out)
    return get_source_video(app_db.connection(), downloaded_source.id)


@pytest.fixture
def source_with_edits_and_waiting_replacement(app_db, app_data_dir, first_activated, extract_setup):
    job, ext = _edit_and_wait(app_db, app_data_dir, first_activated, extract_setup)
    return get_source_video(app_db.connection(), first_activated.id), ext, job


def _activate(client, headers, src, ext_id, **kw):
    body = {
        "expected_active_extraction_id": src.active_extraction_id,
        "expected_editor_revision": src.editor_revision,
        **kw,
    }
    return client.post(
        f"/sources/{src.id}/extractions/{ext_id}/activate", json=body, headers=headers
    )


def test_activate_maps_errors(
    client, project_headers, app_db, source_with_edits_and_waiting_replacement
):
    src, ext, _ = source_with_edits_and_waiting_replacement
    r = _activate(client, project_headers, src, ext.id)
    assert (r.status_code, r.json()["code"]) == (409, "EDITS_WOULD_BE_REPLACED")
    assert len(r.json()["details"]["edited_segment_ids"]) == 1
    r = _activate(
        client,
        project_headers,
        src,
        ext.id,
        expected_editor_revision=src.editor_revision - 1,
        replace_edited=True,
    )
    assert (r.status_code, r.json()["code"]) == (409, "REVISION_CONFLICT")
    r = _activate(client, project_headers, src, src.active_extraction_id, replace_edited=True)
    assert (r.status_code, r.json()["code"]) == (409, "INVALID_STATE_TRANSITION")


def test_activate_success_and_detail_pending_cycle(
    client, project_headers, app_db, source_with_edits_and_waiting_replacement
):
    src, ext, job = source_with_edits_and_waiting_replacement
    body = client.get(f"/sources/{src.id}", headers=project_headers).json()
    assert (
        body["pending_extraction"]["id"] == ext.id
        and body["pending_extraction"]["status"] == "complete"
    )
    assert body["source"]["active_extraction_id"] == src.active_extraction_id
    r = _activate(client, project_headers, src, ext.id, replace_edited=True)
    assert r.status_code == 200 and r.json() == {
        "source_video_id": src.id,
        "active_extraction_id": ext.id,
        "editor_revision": src.editor_revision + 1,
    }
    body = client.get(f"/sources/{src.id}", headers=project_headers).json()
    assert body["pending_extraction"] is None and body["source"]["active_extraction_id"] == ext.id
    assert get_job(app_db.connection(), job.id).state == "completed"


def test_source_routes_reject_cross_project_source(client, make_project, downloaded_source):
    other = {"X-FrameFlow-Project": make_project().id}
    sid = downloaded_source.id
    calls = [
        client.put(
            f"/sources/{sid}/extraction-config",
            json={"expected_revision": 1, "mode": "asr"},
            headers=other,
        ),
        client.post(
            f"/sources/{sid}/extract",
            json={"config_revision": 1, "source_hash": downloaded_source.source_hash},
            headers=other,
        ),
        client.post(f"/sources/{sid}/separate", json={}, headers=other),
        client.post(
            f"/sources/{sid}/extractions/{sid}/activate",
            json={"expected_active_extraction_id": None, "expected_editor_revision": 1},
            headers=other,
        ),
    ]
    assert [(c.status_code, c.json()["code"]) for c in calls] == [(404, "NOT_FOUND")] * 4


def test_source_detail_extraction_config_null_then_saved(
    client, project_headers, downloaded_source_without_config
):
    url = f"/sources/{downloaded_source_without_config.id}"
    assert client.get(url, headers=project_headers).json()["extraction_config"] is None
    client.put(
        f"{url}/extraction-config",
        json={"expected_revision": None, "mode": "asr", "region": None},
        headers=project_headers,
    )
    cfg = client.get(url, headers=project_headers).json()["extraction_config"]
    assert (cfg["revision"], cfg["mode"], cfg["sample_fps"], cfg["ocr_merge_gap_ms"]) == (
        1,
        "asr",
        2.0,
        750,
    )


def test_source_detail_pending_extraction_for_no_content(
    client, project_headers, app_db, app_data_dir, downloaded_source, extract_setup
):
    job, ext = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    out = extract_setup.handler(cues=[])(make_handler_ctx(app_db, job, app_data_dir=app_data_dir))
    apply_outcome_as_worker(app_db, job.id, out)
    body = client.get(f"/sources/{downloaded_source.id}", headers=project_headers).json()
    assert (
        body["pending_extraction"]["id"] == ext.id
        and body["pending_extraction"]["status"] == "no_content"
    )
    assert body["source"]["active_extraction_id"] is None
    assert body["pending_extraction_id"] == ext.id
    items = client.get(
        f"/projects/{downloaded_source.project_id}/sources", headers=project_headers
    ).json()["items"]
    item = next(row for row in items if row["source"]["id"] == downloaded_source.id)
    assert item["pending_extraction_id"] == ext.id
    assert "pending_extraction" not in item


def test_source_detail_pending_extraction_null_cases(
    client, project_headers, app_db, first_activated, extract_setup, app_data_dir
):
    url = f"/sources/{first_activated.id}"
    assert (
        client.get(url, headers=project_headers).json()["pending_extraction"] is None
    )  # auto-activated
    job, _ = _edit_and_wait(app_db, app_data_dir, first_activated, extract_setup)
    with app_db.transaction() as tx:
        cancel_job(tx, job.id)  # keep the old set (R17)
    assert client.get(url, headers=project_headers).json()["pending_extraction"] is None


def test_source_detail_pending_null_for_unsupported(
    client, project_headers, app_db, app_data_dir, downloaded_source, extract_setup
):
    from frameflow.media.probe import MediaProbe, SubtitleStreamInfo

    save_config(app_db, downloaded_source.id, mode="embedded")
    job, _ = enqueue(app_db, downloaded_source, registry=extract_setup.registry)
    pgs = SubtitleStreamInfo(
        index=1,
        subtitle_index=0,
        codec_name="hdmv_pgs_subtitle",
        language=None,
        title=None,
        kind="image",
    )
    probe = lambda *a, **k: MediaProbe(
        format_names=("mp4",),
        duration_ms=3000,
        video=None,
        audio=(),
        subtitle_stream_count=1,
        subtitle_streams=(pgs,),
    )
    out = extract_setup.handler(probe=probe)(
        make_handler_ctx(app_db, job, app_data_dir=app_data_dir)
    )
    apply_outcome_as_worker(app_db, job.id, out)
    assert (
        client.get(f"/sources/{downloaded_source.id}", headers=project_headers).json()[
            "pending_extraction"
        ]
        is None
    )


def test_source_list_items_have_no_extraction_fields(
    client, project, project_headers, downloaded_source
):
    items = client.get(f"/projects/{project.id}/sources", headers=project_headers).json()["items"]
    assert items and all(
        "extraction_config" not in i and "pending_extraction" not in i for i in items
    )


def test_install_media_services_registers_handlers_and_probes(
    app_context, app_db, make_source_video
):
    from frameflow.db.repositories.extractions import insert_extraction
    from frameflow.domain.extraction import Extraction
    from frameflow.domain.types import new_id
    from frameflow.media.models.handler import ModelInstallHandler
    from frameflow.media.setup import install_media_services

    src = make_source_video()
    with app_db.transaction() as tx:
        running = insert_extraction(
            tx,
            Extraction(
                id=new_id(),
                source_video_id=src.id,
                mode="asr",
                config_revision=1,
                status="running",
                created_at=tx.now_iso,
            ),
        )
    registry = install_media_services(
        app_context, catalog=FAKE_CATALOG, backends=fake_backends(asr=FakeAsrBackend())
    )
    install_media_services(app_context, catalog=FAKE_CATALOG, backends=fake_backends())
    assert RECOVERY_HOOKS.count(fail_interrupted_extractions) == 1
    assert (
        get_extraction(app_db.connection(), running.id).status == "running"
    )  # registered, not run
    assert isinstance(get_handler(JobKind.extract), ExtractHandler)
    assert isinstance(get_handler(JobKind.separate), SeparateHandler)
    assert isinstance(get_handler(JobKind.model_install), ModelInstallHandler)
    from frameflow.ml_runtime.handler import RuntimeInstallHandler, collect_runtime_garbage

    assert isinstance(get_handler(JobKind.runtime_install), RuntimeInstallHandler)
    assert RECOVERY_HOOKS.count(collect_runtime_garbage) == 1
    assert app_context.model_registry is not registry or registry.catalog == FAKE_CATALOG
    probes = app_context.probes.backend_probes
    assert set(probes) >= {"ocr", "asr", "separation"}
    assert (
        probes["asr"]().status == "unavailable" and probes["asr"]().detail == "model not installed"
    )
    assert [m.model_id for m in app_context.probes.live_models()] == [
        s.model_id for s in FAKE_CATALOG
    ]


def test_extract_handler_is_usable_through_route_job(
    client, project_headers, app_db, app_data_dir, downloaded_source, extract_setup
):
    r = start(client, project_headers, downloaded_source)
    job = get_job(app_db.connection(), r.json()["job_id"])
    handler = ExtractHandler(
        tools=extract_setup.tools,
        registry=extract_setup.registry,
        backends=fake_backends(asr=FakeAsrBackend([AsrCue(0, 500, "好", 0.9)])),
    )
    out = handler(make_handler_ctx(app_db, job, app_data_dir=app_data_dir))
    assert out.state == "completed"
    assert (
        get_source_video(app_db.connection(), downloaded_source.id).active_extraction_id
        == r.json()["extraction_id"]
    )


def test_extract_accepts_any_merge_gap_the_config_route_accepts(
    client, project_headers, downloaded_source
):
    body = {"expected_revision": 1, "mode": "asr", "region": None, "ocr_merge_gap_ms": 10_000}
    r = client.put(
        f"/sources/{downloaded_source.id}/extraction-config", json=body, headers=project_headers
    )
    assert r.status_code == 200
    assert start(client, project_headers, downloaded_source).status_code == 202
