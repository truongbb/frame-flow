from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.db.repositories import recap as repo
from frameflow.db.repositories.localization import insert_provider_config_if_missing
from frameflow.domain.enums import RecapScriptStatus
from frameflow.domain.hashing import sha256_file
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.recap import (
    RecapArtifact,
    RecapItem,
    RecapProject,
    RecapScript,
    RecapUnderstanding,
)
from frameflow.domain.types import new_id
from frameflow.errors import ValidationFailed
from frameflow.jobs.recap_worker import RecapWorker
from frameflow.media.localization.wav import read_wav_info, wav_duration_ms
from frameflow.providers.registry import AdapterSpec, ProviderRegistry
from frameflow.providers.runtime import LocalizationRuntime
from frameflow.services.recap import narration, scripts
from frameflow.services.recap.jobs import cancel_recap_job, get_job
from localization.fakes import FakeAudioOps, FakeTTS


@pytest.fixture
def studio(app_context, project, monkeypatch):
    ctx = app_context
    ctx.settings = replace(ctx.settings, ai_recap_studio=True)
    registry = ProviderRegistry()
    tts = FakeTTS()
    ops = FakeAudioOps()
    spec = AdapterSpec(
        adapter="fake_tts",
        capabilities=tts.capabilities.model_copy(update={"requires_key": False, "local": True}),
        build=lambda *_: tts,
    )
    registry.register(spec)
    runtime = LocalizationRuntime(registry=registry, keystore=ctx.keystore, audio=ops)
    monkeypatch.setattr("frameflow.providers.runtime._runtime", runtime)
    rid, iid, aid, sid = (new_id() for _ in range(4))
    rel = f"recap/{rid}/items/{iid}/transcript.json"
    transcript = Path(project.root_path) / rel
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}")
    scenes = [
        {"scene_id": str(i), "start_ms": i * 1000, "end_ms": (i + 1) * 1000} for i in range(2)
    ]
    with ctx.db.transaction() as tx:
        insert_provider_config_if_missing(
            tx,
            ProviderConfig(
                provider_id="test",
                adapter="fake_tts",
                role="tts",
                model="model",
                updated_at=tx.now_iso,
            ),
        )
        repo.create_recap_project(
            tx,
            RecapProject(
                id=rid,
                project_id=project.id,
                name="test",
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )
        repo.insert_recap_item(
            tx,
            project.id,
            RecapItem(
                id=iid, recap_project_id=rid, ordinal=0, source_kind="local", duration_ms=2500
            ),
        )
        repo.insert_recap_artifact(
            tx,
            RecapArtifact(
                id=aid,
                project_id=project.id,
                recap_project_id=rid,
                item_id=iid,
                kind="transcript",
                rel_path=rel,
                sha256=sha256_file(transcript),
                size_bytes=2,
            ),
        )
        repo.insert_understanding(
            tx,
            project.id,
            rid,
            RecapUnderstanding(
                recap_item_id=iid,
                transcript_artifact_id=aid,
                scene_map={"scenes": scenes},
                model_id="local",
                config_hash="source",
            ),
        )
        repo.insert_script_version(
            tx,
            project.id,
            rid,
            RecapScript(
                id=sid,
                recap_item_id=iid,
                version=1,
                language="vi",
                style="recap",
                text="Đi. Đi.",
                scene_segments={
                    "segments": [dict(s, text="Đi.") for s in scenes],
                    "transcript_artifact_id": aid,
                    "transcript_sha256": sha256_file(transcript),
                },
                status=RecapScriptStatus.approved,
                created_at=tx.now_iso,
            ),
        )
    ctx.recap_worker = RecapWorker(ctx.db, app=ctx)
    return SimpleNamespace(
        ctx=ctx,
        conn=ctx.db.connection(),
        tts=tts,
        ops=ops,
        rid=rid,
        iid=iid,
        sid=sid,
        spec=spec,
        registry=registry,
        project=project,
        voice="test:vi-test-1",
    )


def queue(s, preview=False, **options):
    f = narration.preview_narration if preview else narration.synthesize_narration
    return f(s.iid, s.sid, s.voice, options, ctx=s.ctx)


def run(s, job):
    assert s.ctx.recap_worker.run_once()
    return get_job(s.conn, s.rid, job.id)


def test_cache_fit_duration_and_preview(studio):
    s = studio
    s.tts.ms_per_syllable = 1100
    preview = run(s, queue(s, preview=True))
    assert preview.status == "completed"
    assert len(s.tts.calls) == 1
    assert not s.conn.execute("SELECT * FROM recap_narrations").fetchall()
    full = run(s, queue(s))
    assert full.status == "completed"
    assert s.ops.stretch_calls == [1.1] * 3 and len(s.ops.normalize_calls) == 3
    result = narration.current_narration(s.ctx, s.iid)
    assert result.audio_artifact_id == full.checkpoint_artifact_id
    rel = s.conn.execute(
        "SELECT rel_path FROM recap_artifacts WHERE id=?", (result.audio_artifact_id,)
    ).fetchone()[0]
    path = Path(s.project.root_path) / rel
    assert wav_duration_ms(read_wav_info(path)) == 2500
    assert run(s, queue(s)).checkpoint_artifact_id == result.audio_artifact_id
    assert len(s.tts.calls) == 3
    assert run(s, queue(s, speed=1.1)).checkpoint_artifact_id != result.audio_artifact_id
    assert len(s.tts.calls) == 5
    assert s.conn.execute("SELECT count(*) FROM source_videos").fetchone()[0] == 0
    assert s.conn.execute("SELECT count(*) FROM provider_requests").fetchone()[0] == 0


def test_preview_overflow_preserves_narrated_item_and_cache_recovers_full_overflow(studio):
    s = studio
    original = run(s, queue(s))
    assert original.status == "completed"
    before = repo.list_recap_items(s.conn, s.project.id, s.rid)[0]
    assert before.status == "narrated"
    s.tts.ms_per_syllable = 1600
    assert run(s, queue(s, preview=True)).status == "needs_review"
    assert repo.list_recap_items(s.conn, s.project.id, s.rid)[0] == before
    assert run(s, queue(s, speed=1.05)).status == "needs_review"
    assert repo.list_recap_items(s.conn, s.project.id, s.rid)[0].error_code == "rewrite_required"
    calls = len(s.tts.calls)
    assert run(s, queue(s)).checkpoint_artifact_id == original.checkpoint_artifact_id
    assert len(s.tts.calls) == calls
    after = repo.list_recap_items(s.conn, s.project.id, s.rid)[0]
    assert after.status == "narrated" and not after.error_code and not after.error_message


@pytest.mark.parametrize("state", ["cancelled", "failed"])
def test_re_request_retries_an_inactive_job(studio, state):
    s = studio
    job = queue(s)
    if state == "cancelled":
        cancel_recap_job(s.ctx, s.rid, job.id)
    else:
        s.tts.script(raise_once=ValueError("test provider unavailable"))
        assert run(s, job).status == state
    retried = queue(s)
    assert retried.id == job.id and retried.status == "queued"
    assert run(s, retried).status == "completed"


@pytest.mark.parametrize("case", ["cancel", "edit", "overflow", "config"])
def test_no_late_or_truncated_audio(studio, case):
    s = studio
    job = queue(s)
    if case == "overflow":
        s.tts.ms_per_syllable = 1600
    elif case == "edit":
        s.tts.script(side_effect=lambda: scripts.edit_script(s.ctx, s.sid), side_effect_once=True)
    elif case == "config":
        s.conn.execute("UPDATE provider_settings SET model='changed' WHERE provider_id='test'")
    else:
        s.tts.script(side_effect=lambda: cancel_recap_job(s.ctx, s.rid, job.id))
    result = run(s, job)
    assert result.status == {"overflow": "needs_review", "cancel": "cancelled"}.get(case, "failed")
    if case == "overflow":
        item = repo.list_recap_items(s.conn, s.project.id, s.rid)[0]
        assert item.error_code == "rewrite_required" and "Shorten scene" in item.error_message
    if case == "edit":
        assert len(s.tts.calls) == 1
    if case == "config":
        assert not s.tts.calls
    assert not result.checkpoint_artifact_id
    assert not s.conn.execute("SELECT * FROM recap_artifacts WHERE kind='narration'").fetchall()
    assert not s.conn.execute("SELECT * FROM recap_narrations").fetchall()


def test_cloud_and_approval(studio):
    s = studio
    s.registry.register(
        replace(s.spec, capabilities=s.spec.capabilities.model_copy(update={"local": False}))
    )
    with pytest.raises(ValidationFailed, match="Consent"):
        queue(s)
    assert run(s, queue(s, allow_cloud=True)).status == "completed"
    scripts.edit_script(s.ctx, s.sid)
    with pytest.raises(ValidationFailed, match="approved"):
        queue(s, allow_cloud=True)


def test_scoped_routes(studio, api_client, project_headers):
    s = studio
    base = f"/projects/{s.project.id}/recap"
    url = f"{base}/{s.rid}/items/{s.iid}"
    response = api_client.get(base + "/voices", headers=project_headers)
    assert response.json()[0]["voice_id"] == s.voice
    body = {"script_id": s.sid, "voice_id": s.voice}
    assert (
        api_client.post(
            url + "/narration", headers=project_headers, json={**body, "voice_id": "missing"}
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            url.replace(s.iid, new_id()) + "/narration/preview", headers=project_headers, json=body
        ).status_code
        == 404
    )
    assert (
        api_client.put(url + "/mix", headers=project_headers, json={"original_muted": True}).json()[
            "original_volume"
        ]
        == 0
    )
    assert (
        api_client.post(url + "/narration", headers=project_headers, json=body).status_code == 202
    )
    assert s.ctx.recap_worker.run_once()
    assert api_client.get(url + "/narration", headers=project_headers).json()["status"] == "ready"


def test_script_route_rejects_invalid_approval_and_disabled_requests(
    studio, api_client, project_headers
):
    s = studio
    base = f"/projects/{s.project.id}/recap/{s.rid}"
    url = f"{base}/scripts/{s.sid}"
    for payload in ({"approve": "false"}, {"approve": 1}, {"approve": True, "text": "unreviewed"}):
        assert api_client.put(url, headers=project_headers, json=payload).status_code == 422
    s.ctx.settings = replace(s.ctx.settings, ai_recap_studio=False)
    for method, path in (
        ("PUT", url),
        ("POST", url + "/regenerate"),
        ("POST", f"{base}/items/{s.iid}/scripts"),
    ):
        response = api_client.request(method, path, headers=project_headers, json={})
        assert response.status_code == 409
    assert s.conn.execute("SELECT count(*) FROM recap_scripts").fetchone()[0] == 1
