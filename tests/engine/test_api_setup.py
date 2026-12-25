"""Per-video setup flow (plan B): one save, setup status, per-source Start, start-ready, voice."""

from __future__ import annotations

import pytest
from extraction_fixtures import register_source_file
from frameflow.api.routes.tools import get_model_registry
from frameflow.db.repositories.extractions import get_extraction_config
from frameflow.db.repositories.job_inputs import get_job_input
from frameflow.db.repositories.jobs import get_job, list_jobs
from frameflow.db.repositories.sources import get_source_video
from frameflow.domain.enums import AutoRunUntil, JobAttemptState, JobKind, JobState
from frameflow.domain.render import Mask, RenderSpecValue, normalize_subtitle_box_masks
from frameflow.domain.types import NormalizedRect, new_id
from frameflow.jobs.chains import chain_kinds_for_source
from frameflow.jobs.service import start_attempt, transition_job
from media_fixtures import make_clip
from test_voice_reference import TRANSCRIPT, wav_bytes

pytestmark = pytest.mark.requires_ffmpeg

BOX = {"x": 0.1, "y": 0.8, "width": 0.8, "height": 0.12}


# --- domain: subtitle box ↔ blur mask linkage ------------------------------------------


def _rect(**kw):
    return NormalizedRect(**{**BOX, **kw})


def test_box_creates_moves_and_removes_its_linked_mask_only():
    logo = Mask(
        id=new_id(), rect=_rect(x=0.0, y=0.0, width=0.2), mode="solid", fill_rgba="#000000FF"
    )
    created = normalize_subtitle_box_masks(RenderSpecValue(subtitle_box=_rect(), masks=[logo]))
    linked = created.subtitle_box_mask_id
    assert linked is not None
    mask = next(m for m in created.masks if m.id == linked)
    assert mask.mode == "blur" and mask.rect == _rect()
    assert normalize_subtitle_box_masks(created) == created  # idempotent

    # The user's choice of fill survives a move.
    solid = created.model_copy(
        update={
            "subtitle_box": _rect(y=0.1),
            "masks": [
                m.model_copy(
                    update={"mode": "solid", "blur_radius": None, "fill_rgba": "#112233FF"}
                )
                if m.id == linked
                else m
                for m in created.masks
            ],
        }
    )
    moved = normalize_subtitle_box_masks(solid)
    mask = next(m for m in moved.masks if m.id == linked)
    assert mask.rect == _rect(y=0.1) and mask.mode == "solid"

    removed = normalize_subtitle_box_masks(moved.model_copy(update={"subtitle_box": None}))
    assert removed.subtitle_box_mask_id is None
    assert removed.masks == [logo]


def test_chain_kinds_for_source_skips_download_existing_proxy_and_ready_separation(
    make_source_video,
):
    src = make_source_video(source_status="downloaded")
    spec = RenderSpecValue()
    assert chain_kinds_for_source(src, until=AutoRunUntil.voiced, render_spec=spec) == [
        JobKind.proxy,
        JobKind.extract,
        JobKind.translate,
        JobKind.tts,
    ]
    with_proxy = src.model_copy(update={"proxy_path": "sources/x/proxy.mp4"})
    music = spec.model_copy(
        update={"audio": spec.audio.model_copy(update={"music_mode": "background_only"})}
    )
    assert chain_kinds_for_source(
        with_proxy, until=AutoRunUntil.preview_rendered, render_spec=music
    ) == [JobKind.separate, JobKind.extract, JobKind.translate, JobKind.tts, JobKind.preview_render]
    assert JobKind.separate not in chain_kinds_for_source(
        with_proxy, until=AutoRunUntil.voiced, render_spec=music, separation_ready=True
    )


# --- API ------------------------------------------------------------------------------


@pytest.fixture
def client(api_client, extract_setup):
    api_client.app.dependency_overrides[get_model_registry] = lambda: extract_setup.registry
    yield api_client
    api_client.app.dependency_overrides.clear()


@pytest.fixture
def make_downloaded(app_db, project, make_source_video, make_artifact, ffmpeg_tools, tmp_path):
    count = iter(range(100))

    def make(**overrides):
        n = next(count)
        # Distinct bytes per source: a project rejects two sources with the same hash.
        clip = make_clip(ffmpeg_tools, tmp_path / f"n{n}.mp4", duration_s=2.0 + n / 10)
        src = make_source_video(duration_ms=2000, width=1920, height=1080, **overrides)
        return register_source_file(app_db, project, src, clip, make_artifact=make_artifact)

    return make


def _state(client, headers, source_id):
    detail = client.get(f"/sources/{source_id}", headers=headers).json()
    editor = client.get(f"/sources/{source_id}/editor", headers=headers).json()
    return detail, editor


def _put(client, headers, source_id, *, render_spec, cfg_rev=None, **extra):
    detail, _ = _state(client, headers, source_id)
    body = {
        "expected_editor_revision": detail["source"]["editor_revision"],
        "expected_active_extraction_id": detail["source"]["active_extraction_id"],
        "expected_extraction_config_revision": cfg_rev,
        "render_spec": render_spec,
        **extra,
    }
    return client.put(f"/sources/{source_id}/setup", json=body, headers=headers)


def _spec(**kw):
    return RenderSpecValue(**kw).model_dump(mode="json")


def test_setup_save_seeds_settings_writes_region_and_links_blur_mask(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    r = _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["extraction_config_revision"] == 1
    assert body["render_spec_revision"] == body["editor_revision"]
    assert body["localization_settings"] is not None  # seeded free defaults
    linked = body["render_spec"]["subtitle_box_mask_id"]
    assert [m["id"] for m in body["render_spec"]["masks"]] == [linked]
    config = get_extraction_config(app_db.connection(), src.id)
    assert config.mode == "ocr" and config.region.model_dump() == BOX

    # Re-sending what was stored is a no-op: no revision moves.
    again = _put(client, project_headers, src.id, render_spec=body["render_spec"], cfg_rev=1)
    assert again.status_code == 200, again.text
    assert {k: again.json()[k] for k in ("editor_revision", "extraction_config_revision")} == {
        "editor_revision": body["editor_revision"],
        "extraction_config_revision": 1,
    }

    # A style-only change bumps the editor revision but not the extraction config.
    styled = dict(body["render_spec"])
    styled["subtitle_style"] = {**styled["subtitle_style"], "font_size_px": 64}
    r2 = _put(client, project_headers, src.id, render_spec=styled, cfg_rev=1)
    assert r2.status_code == 200, r2.text
    assert r2.json()["editor_revision"] == body["editor_revision"] + 1
    assert r2.json()["extraction_config_revision"] == 1

    # Moving the box moves the OCR region (config revision +1) and the linked mask.
    moved = {**r2.json()["render_spec"], "subtitle_box": {**BOX, "y": 0.05}}
    r3 = _put(client, project_headers, src.id, render_spec=moved, cfg_rev=1)
    assert r3.status_code == 200, r3.text
    assert r3.json()["extraction_config_revision"] == 2
    mask = r3.json()["render_spec"]["masks"][0]
    assert mask["id"] == linked and mask["rect"]["y"] == 0.05


def test_setup_save_rejects_stale_revisions_mismatched_region_and_tiny_box(
    client, project_headers, make_downloaded
):
    src = make_downloaded()
    stale = _put(client, project_headers, src.id, render_spec=_spec(), cfg_rev=3)
    assert stale.status_code == 409
    assert stale.json()["details"]["current_extraction_config_revision"] is None
    mismatch = _put(
        client,
        project_headers,
        src.id,
        render_spec=_spec(subtitle_box=BOX),
        extraction_region={**BOX, "x": 0.0},
    )
    assert mismatch.status_code == 422
    tiny = _put(
        client, project_headers, src.id, render_spec=_spec(subtitle_box={**BOX, "height": 0.005})
    )
    assert tiny.status_code == 422


def test_setup_status_follows_download_setup_and_start(
    client, project_headers, make_downloaded, make_source_video
):
    queued = make_source_video()
    assert _state(client, project_headers, queued.id)[0]["setup_status"] == "downloading"
    src = make_downloaded()
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "needs_setup"
    # OCR without a box still needs setup.
    r = _put(client, project_headers, src.id, render_spec=_spec(), extraction_mode="ocr")
    assert r.status_code == 200, r.text
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "needs_setup"
    r = _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX), cfg_rev=1)
    assert r.status_code == 200, r.text
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "ready_to_start"


@pytest.mark.parametrize("state", [JobState.queued, JobState.running])
def test_active_voice_takes_precedence_over_historical_waiting_review(
    client, project_headers, make_downloaded, app_db, state
):
    from frameflow.jobs.service import create_job, enqueue_job

    src = make_downloaded()
    with app_db.transaction() as tx:
        old = create_job(tx, kind=JobKind.tts, project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="a" * 64)
        enqueue_job(tx, old.id)
        start_attempt(tx, old.id)
        transition_job(tx, old.id, JobState.waiting_review, attempt_state=JobAttemptState.completed, error_code="DEPENDENCIES_STALE")
        current = create_job(tx, kind=JobKind.tts, project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="b" * 64)
        enqueue_job(tx, current.id)
        if state == JobState.running:
            start_attempt(tx, current.id)
    detail, _ = _state(client, project_headers, src.id)
    assert detail["setup_status"] == "processing"
    assert detail["review"]["job_id"] == current.id


def _start(client, headers, source_id, **override):
    detail, _ = _state(client, headers, source_id)
    body = {
        "expected_editor_revision": detail["source"]["editor_revision"],
        "expected_extraction_config_revision": (detail["extraction_config"] or {}).get("revision"),
        "until": "voiced",
        **override,
    }
    return client.post(f"/sources/{source_id}/start", json=body, headers=headers)


def test_review_vietsub_run_ends_at_translation_without_creating_voice_jobs(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    saved = _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX))
    assert saved.status_code == 200
    # A reference voice is unnecessary until the user chooses to continue to TTS.
    started = _start(client, project_headers, src.id, until="translated")
    assert started.status_code == 202, started.text
    jobs = [get_job(app_db.connection(), job_id) for job_id in started.json()["job_ids"]]
    assert jobs[-1].kind == JobKind.translate
    assert jobs[-1].next_job_id is None
    assert all(job.kind not in (JobKind.tts, JobKind.preview_render) for job in jobs)
    # Completing translation cannot release any downstream voice work.
    for job in jobs:
        with app_db.transaction() as tx:
            start_attempt(tx, job.id)
            transition_job(tx, job.id, JobState.completed, attempt_state=JobAttemptState.completed)
    assert all(job.kind not in (JobKind.tts, JobKind.preview_render) for job in list_jobs(app_db.connection(), source_video_id=src.id))
    detail, _ = _state(client, project_headers, src.id)
    assert detail["review"]["state"] == "needs_attention"
    assert detail["review"]["reasons"] == ["VIETSUB_REVIEW_REQUIRED"]


def test_download_icon_starts_only_its_source_and_is_idempotent(client, project_headers, make_source_video, app_db):
    source = make_source_video(platform="rednote", source_ref="https://www.xiaohongshu.com/explore/abc")
    other = make_source_video()
    first = _start(client, project_headers, source.id, start_from="download")
    assert first.status_code == 202, first.text
    jobs = [get_job(app_db.connection(), job_id) for job_id in first.json()["job_ids"]]
    assert [job.kind for job in jobs] == [JobKind.download, JobKind.proxy]
    assert [job.state for job in jobs] == [JobState.queued, JobState.created]
    assert list_jobs(app_db.connection(), source_video_id=other.id) == []
    again = _start(client, project_headers, source.id, start_from="download")
    assert again.status_code == 200 and again.json()["started"] is False
    assert set(again.json()["job_ids"]) == set(first.json()["job_ids"])


@pytest.mark.parametrize("start_from,expected", [("translate", ["translate", "tts", "preview_render"]), ("tts", ["tts", "preview_render"])])
@pytest.mark.parametrize("paused_reason", [None, "DEPENDENCIES_STALE", "TTS_OVERFLOW", "PROVIDER_OUTCOME_UNKNOWN"])
def test_step_start_reuses_extraction_and_queues_following_steps(client, project_headers, make_downloaded, make_artifact, app_db, start_from, expected, paused_reason):
    from frameflow.db.repositories.extractions import insert_extraction
    from frameflow.db.repositories.sources import set_active_extraction
    from frameflow.domain.extraction import Extraction

    src = make_downloaded()
    saved = _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX))
    assert saved.status_code == 200
    artifact = make_artifact(kind="extraction", rel_path=f"extractions/{new_id()}.json", content=b"{}", source_video_id=src.id)
    with app_db.transaction() as tx:
        ext = Extraction(id=new_id(), source_video_id=src.id, mode="ocr", config_revision=1, status="complete", result_artifact_id=artifact.id, created_at=tx.now_iso)
        insert_extraction(tx, ext)
        set_active_extraction(tx, src.id, ext.id)
    revision = get_source_video(app_db.connection(), src.id).editor_revision
    ref = client.post(f"/sources/{src.id}/voice-reference", data={"expected_editor_revision": str(revision), "transcript": TRANSCRIPT}, files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")}, headers=project_headers)
    assert ref.status_code == 200, ref.text
    paused = None
    if paused_reason:
        from frameflow.jobs.service import create_job, enqueue_job

        with app_db.transaction() as tx:
            tail = create_job(tx, kind=JobKind.preview_render, project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="a" * 64)
            paused = create_job(tx, kind=JobKind.tts, project_id=src.project_id, source_video_id=src.id, input_snapshot_hash="b" * 64, next_job_id=tail.id)
            enqueue_job(tx, paused.id)
            start_attempt(tx, paused.id)
            transition_job(tx, paused.id, JobState.waiting_review, attempt_state=JobAttemptState.completed, error_code=paused_reason)
    started = _start(client, project_headers, src.id, start_from=start_from, until="preview_rendered")
    if paused and (start_from != "translate" or paused_reason == "PROVIDER_OUTCOME_UNKNOWN"):
        assert started.status_code == 200, started.text
        assert started.json()["started"] is False
        assert get_job(app_db.connection(), paused.id).state == "waiting_review"
        return
    assert started.status_code == 202, started.text
    if paused:
        assert get_job(app_db.connection(), paused.id).state == "cancelled"
    jobs = [get_job(app_db.connection(), job_id) for job_id in started.json()["job_ids"]]
    assert [job.kind for job in jobs] == expected
    assert jobs[0].state == JobState.queued
    assert all(job.state == JobState.created for job in jobs[1:])
    assert get_source_video(app_db.connection(), src.id).active_extraction_id == ext.id


def test_start_requires_setup_freezes_extract_input_and_is_idempotent(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    incomplete = _start(client, project_headers, src.id)
    assert incomplete.status_code == 409
    assert incomplete.json()["code"] == "DEPENDENCIES_STALE"
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    stale = _start(client, project_headers, src.id, expected_editor_revision=0)
    assert stale.status_code == 409

    missing_reference = _start(client, project_headers, src.id)
    assert missing_reference.status_code == 409
    assert "reference clip" in missing_reference.json()["message"]
    assert not list_jobs(app_db.connection(), source_video_id=src.id)
    rev = get_source_video(app_db.connection(), src.id).editor_revision
    reference = client.post(
        f"/sources/{src.id}/voice-reference",
        data={"expected_editor_revision": str(rev), "transcript": TRANSCRIPT},
        files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")}, headers=project_headers,
    )
    assert reference.status_code == 200, reference.text

    first = _start(client, project_headers, src.id)
    assert first.status_code == 202, first.text
    assert first.json()["started"] is True
    jobs = {get_job(app_db.connection(), j).kind: j for j in first.json()["job_ids"]}
    assert set(jobs) == {"proxy", "extract", "translate", "tts"}
    frozen = get_job_input(app_db.connection(), jobs["extract"])["resolved_input"]
    assert frozen["config_revision"] == 1 and frozen["region"] == BOX
    head = get_job_input(app_db.connection(), first.json()["job_ids"][0])
    assert "source_start_chain_key" in head

    again = _start(client, project_headers, src.id)
    assert again.status_code == 200
    assert again.json()["started"] is False
    assert set(again.json()["job_ids"]) == set(first.json()["job_ids"])
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "processing"


def test_failed_chain_tail_does_not_block_a_new_start(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    assert (
        _put(client, project_headers, src.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    rev = get_source_video(app_db.connection(), src.id).editor_revision
    assert client.post(
        f"/sources/{src.id}/voice-reference",
        data={"expected_editor_revision": str(rev), "transcript": TRANSCRIPT},
        files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")}, headers=project_headers,
    ).status_code == 200
    first = _start(client, project_headers, src.id)
    head = first.json()["job_ids"][0]
    with app_db.transaction() as tx:
        start_attempt(tx, head)
        transition_job(
            tx,
            head,
            JobState.failed,
            attempt_state=JobAttemptState.failed,
            error_code="PROXY_FAILED",
        )
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "failed"
    retry = _start(client, project_headers, src.id)
    assert retry.status_code == 202, retry.text
    assert set(retry.json()["job_ids"]).isdisjoint(first.json()["job_ids"])


def test_start_ready_starts_only_ready_sources(
    client, project_headers, make_downloaded, make_batch, app_db
):
    batch = make_batch(input_count=2)
    ready = make_downloaded(batch_id=batch.id)
    unset = make_downloaded(batch_id=batch.id)
    before = client.get(f"/batches/{batch.id}", headers=project_headers).json()["batch"]["revision"]
    assert (
        _put(client, project_headers, ready.id, render_spec=_spec(subtitle_box=BOX)).status_code
        == 200
    )
    detail = client.get(f"/sources/{ready.id}", headers=project_headers).json()
    reference = client.post(
        f"/sources/{ready.id}/voice-reference",
        data={"expected_editor_revision": str(detail["source"]["editor_revision"]), "transcript": TRANSCRIPT},
        files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")}, headers=project_headers,
    )
    assert reference.status_code == 200, reference.text
    view = client.get(f"/batches/{batch.id}", headers=project_headers).json()
    assert {s["source"]["id"]: s["setup_status"] for s in view["sources"]} == {
        ready.id: "ready_to_start",
        unset.id: "needs_setup",
    }
    # A setup save bumps the batch revision so an open batch view adopts the new status.
    assert view["batch"]["revision"] > before
    r = client.post(
        f"/batches/{batch.id}/start-ready", json={"until": "voiced"}, headers=project_headers
    )
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert [(x["source_id"], x["started"]) for x in results] == [(ready.id, True)]
    assert list_jobs(app_db.connection(), source_video_id=unset.id) == []


def test_source_voice_reference_upload_and_clear(client, project_headers, make_downloaded, app_db):
    src = make_downloaded()
    rev = get_source_video(app_db.connection(), src.id).editor_revision
    r = client.post(
        f"/sources/{src.id}/voice-reference",
        data={"expected_editor_revision": str(rev), "transcript": TRANSCRIPT},
        files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")},
        headers=project_headers,
    )
    assert r.status_code == 200, r.text
    voice = r.json()["localization_settings"]["voice"]
    assert voice["reference_text"] == TRANSCRIPT and voice["reference_artifact_id"]
    assert r.json()["editor_revision"] == rev + 1
    stored = get_source_video(app_db.connection(), src.id).localization_settings
    assert stored.voice.reference_artifact_id == voice["reference_artifact_id"]

    # The frozen reference passes the setup save's reference validation.
    saved = _put(
        client,
        project_headers,
        src.id,
        render_spec=_spec(),
        localization_settings=r.json()["localization_settings"],
    )
    assert saved.status_code == 200, saved.text

    stale = client.delete(
        f"/sources/{src.id}/voice-reference",
        params={"expected_editor_revision": rev},
        headers=project_headers,
    )
    assert stale.status_code == 409
    current = get_source_video(app_db.connection(), src.id).editor_revision
    cleared = client.delete(
        f"/sources/{src.id}/voice-reference",
        params={"expected_editor_revision": current},
        headers=project_headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["localization_settings"]["voice"]["reference_artifact_id"] is None


def test_source_voice_reference_uses_the_selected_video_engine(
    client, project_headers, make_downloaded, app_db
):
    src = make_downloaded()
    selected = client.put(
        f"/sources/{src.id}/voice-engine",
        json={"voice_engine": "vieneu"},
        headers=project_headers,
    )
    assert selected.status_code == 200, selected.text
    revision = get_source_video(app_db.connection(), src.id).editor_revision
    uploaded = client.post(
        f"/sources/{src.id}/voice-reference",
        data={"expected_editor_revision": str(revision), "transcript": TRANSCRIPT},
        files={"file": ("ref.wav", wav_bytes(4.0), "audio/wav")},
        headers=project_headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["localization_settings"]["voice"]["provider"] == "vieneu"


def test_advanced_extraction_edit_bumps_the_batch_revision(
    client, project_headers, make_downloaded, make_batch
):
    batch = make_batch(input_count=1)
    src = make_downloaded(batch_id=batch.id)
    url = f"/batches/{batch.id}"
    before = client.get(url, headers=project_headers).json()["batch"]["revision"]
    r = client.put(
        f"/sources/{src.id}/extraction-config",
        json={"expected_revision": None, "mode": "asr", "region": None},
        headers=project_headers,
    )
    assert r.status_code == 200, r.text
    view = client.get(url, headers=project_headers).json()
    assert view["batch"]["revision"] > before


def test_ai_auto_video_is_ready_to_start_without_setup(
    client, project_headers, make_downloaded, app_db
):
    """AI auto picks every parameter itself: a downloaded video is ready, not "needs setup"."""
    from frameflow.db.repositories.workflow import set_source_workflow

    src = make_downloaded()
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "needs_setup"
    with app_db.transaction() as tx:
        set_source_workflow(tx, src.id, mode="ai_auto", note=None)
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "ready_to_start"
    with app_db.transaction() as tx:
        set_source_workflow(tx, src.id, mode="ai_review", note=None)
    assert _state(client, project_headers, src.id)[0]["setup_status"] == "needs_setup"


@pytest.mark.parametrize("kind", ["download", "proxy"])
def test_finished_download_is_not_ready_to_render(
    client, project_headers, make_job, app_db, kind
):
    from frameflow.services.source_view import compute_source_review

    job = make_job(kind=kind, state="completed")
    conn = app_db.connection()
    source = get_source_video(conn, job.source_video_id)
    review = compute_source_review(conn, source)
    assert review.state == "pending"


# --- applied preset ----------------------------------------------------------------------


def test_applied_preset_records_without_editor_bump(
    client, project_headers, make_source_video, make_preset, app_db
):
    src = make_source_video()
    preset = make_preset(name="Kênh A")
    before = get_source_video(app_db.connection(), src.id)
    assert before.preset_id is None

    r = client.put(
        f"/sources/{src.id}/applied-preset",
        json={"preset_id": preset.id, "preset_revision": preset.revision},
        headers=project_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"preset_id": preset.id, "preset_revision": preset.revision}
    after = get_source_video(app_db.connection(), src.id)
    assert (after.preset_id, after.preset_revision) == (preset.id, preset.revision)
    assert after.editor_revision == before.editor_revision
    assert after.localization_settings == before.localization_settings


def test_applied_preset_unknown_preset_404(client, project_headers, make_source_video, app_db):
    src = make_source_video()
    r = client.put(
        f"/sources/{src.id}/applied-preset",
        json={"preset_id": new_id(), "preset_revision": 1},
        headers=project_headers,
    )
    assert r.status_code == 404 and r.json()["message"] == "Preset not found"
    assert get_source_video(app_db.connection(), src.id).preset_id is None


def test_applied_preset_rejects_a_revision_the_preset_never_had(
    client, project_headers, make_source_video, make_preset, app_db
):
    src = make_source_video()
    preset = make_preset()
    r = client.put(
        f"/sources/{src.id}/applied-preset",
        json={"preset_id": preset.id, "preset_revision": preset.revision + 1},
        headers=project_headers,
    )
    assert r.status_code == 422 and "preset_revision" in r.json()["field_errors"]
    assert get_source_video(app_db.connection(), src.id).preset_id is None


def test_applied_preset_unknown_source_404(client, project_headers, make_preset):
    preset = make_preset()
    r = client.put(
        f"/sources/{new_id()}/applied-preset",
        json={"preset_id": preset.id, "preset_revision": preset.revision},
        headers=project_headers,
    )
    assert r.status_code == 404


def test_source_detail_has_preset_fields(client, project, project_headers, make_preset):
    preset = make_preset(name="Frozen")
    created = client.post(
        f"/projects/{project.id}/batches",
        json={
            "inputs": [{"kind": "url", "value": "https://www.bilibili.com/video/BV1GJ411x7h7"}],
            "preset_id": preset.id,
        },
        headers=project_headers,
    )
    assert created.status_code == 201, created.text
    batch = created.json()["batch"]
    source_id = created.json()["items"][0]["source_id"]
    detail = client.get(f"/sources/{source_id}", headers=project_headers).json()
    assert detail["preset_id"] == batch["preset_id"] == preset.id
    assert detail["preset_revision"] == batch["preset_revision"] == preset.revision
    assert detail["source"]["preset_id"] == preset.id
