"""Offline end-to-end gate for the one-item AI Recap Studio flow."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from extraction_fixtures import FakeAsrBackend
from frameflow.ai.contracts import AITurn
from frameflow.db.repositories.localization import insert_provider_config_if_missing
from frameflow.domain.localization import ProviderConfig
from frameflow.jobs.recap_worker import RecapWorker
from frameflow.media.extraction.backends import AsrCue, BackendRegistry
from frameflow.providers.registry import AdapterSpec, ProviderRegistry
from frameflow.providers.runtime import LocalizationRuntime
from localization.fakes import FakeAudioOps, FakeTTS


@pytest.mark.requires_ffmpeg
def test_one_item_recap_transcript_script_narration_clip_and_assembly(
    app_context,
    api_client,
    project,
    project_headers,
    synthetic_media,
    monkeypatch,
):
    """A deterministic source reaches a downloadable final artifact end to end."""
    app = app_context
    app.settings = replace(app.settings, ai_recap_studio=True)
    app.model_registry = SimpleNamespace(
        default_model_id=lambda area: "fake-asr-1" if area == "asr" else None,
        get_spec=lambda model_id: SimpleNamespace(model_id=model_id, backend="fake-asr"),
        require_installed=lambda model_id: Path(app.settings.models_path),
    )

    tts = FakeTTS(ms_per_syllable=200)
    audio = FakeAudioOps()
    providers = ProviderRegistry()
    providers.register(
        AdapterSpec(
            adapter="fake_tts",
            capabilities=tts.capabilities.model_copy(update={"requires_key": False, "local": True}),
            build=lambda *_: tts,
        )
    )
    monkeypatch.setattr(
        "frameflow.providers.runtime._runtime",
        LocalizationRuntime(registry=providers, keystore=app.keystore, audio=audio),
    )
    with app.db.transaction() as tx:
        insert_provider_config_if_missing(
            tx,
            ProviderConfig(
                provider_id="test",
                adapter="fake_tts",
                role="tts",
                model="fake-model",
                updated_at=tx.now_iso,
            ),
        )

    asr = FakeAsrBackend(
        cues=[AsrCue(start_ms=0, end_ms=2000, text="Phim bat dau hom nay roi", confidence=0.95)],
        spec=app.model_registry.get_spec("fake-asr-1"),
    )
    backends = BackendRegistry()
    backends.register("asr", "fake-asr", lambda *_: asr, import_name="frameflow.tests.fake_asr")
    monkeypatch.setattr(
        "frameflow.services.recap.understanding.default_backend_registry", lambda: backends
    )
    from frameflow.services.recap.understanding import analyze_cues

    def fake_understand(ctx, item_id, *, connection_id=None):
        cues = asr.transcribe(
            Path("fake.wav"), language="vi", cancel=ctx.cancel, progress=lambda _: None
        )
        return analyze_cues(
            "synthetic.mp4",
            cues,
            frames=[(0, bytes([0]) * (320 * 180))],
            duration_ms=2000,
            language="vi",
            models=[asr.used],
        )

    monkeypatch.setattr("frameflow.services.recap.understanding.understand_item", fake_understand)

    connection = SimpleNamespace(model="fake-model", revision=1, capabilities={"image": True})
    monkeypatch.setattr("frameflow.ai.connections.get_connection", lambda *_: connection)
    script_scenes: list[dict] = []

    def generate_turn(_ctx, _connection_id, messages, _tools, expected_revision, timeout_s):
        assert timeout_s == 300
        assert expected_revision == 1
        if isinstance(messages[0]["content"], list):
            return AITurn({"content": "frames accepted"}, [], {})
        assert script_scenes
        segments = [
            {
                "scene_id": str(scene.get("scene_id") or index),
                "start_ms": scene["start_ms"],
                "end_ms": scene["end_ms"],
                "text": "Phim bat dau hom nay roi",
            }
            for index, scene in enumerate(script_scenes, 1)
        ]
        return AITurn({"content": json.dumps({"segments": segments})}, [], {})

    monkeypatch.setattr("frameflow.ai.runtime.generate_turn", generate_turn)
    monkeypatch.setattr("frameflow.services.recap.scripts.get_connection", lambda *_: connection)
    monkeypatch.setattr("frameflow.services.recap.scripts.generate_turn", generate_turn)

    source = Path(project.root_path) / "source.mp4"
    shutil.copyfile(synthetic_media["h264_mp4"], source)
    base = f"/projects/{project.id}/recap"
    created = api_client.post(
        base,
        headers=project_headers,
        json={"name": "Offline gate", "rights_acknowledged": True, "ai_connection_id": "fake-ai"},
    )
    assert created.status_code == 201, created.text
    recap_id = created.json()["id"]
    imported = api_client.post(
        f"{base}/{recap_id}/items/import",
        headers=project_headers,
        json={"path": str(source), "rights_acknowledged": True},
    )
    assert imported.status_code == 200, imported.text
    item_id = imported.json()[0]["id"]
    app.recap_worker = RecapWorker(app.db, app=app)

    def run_job(job_id: str):
        assert app.recap_worker.run_once()
        jobs = api_client.get(f"{base}/{recap_id}/jobs", headers=project_headers).json()
        job = next(job for job in jobs if job["id"] == job_id)
        assert job["status"] == "completed", f"job={job}"
        return job

    imported_job = api_client.get(f"{base}/{recap_id}/jobs", headers=project_headers).json()[0]
    run_job(imported_job["id"])
    understood = api_client.post(
        f"{base}/{recap_id}/items/{item_id}/understand", headers=project_headers
    )
    assert understood.status_code == 202, understood.text
    run_job(understood.json()["id"])
    transcript = api_client.get(
        f"{base}/{recap_id}/items/{item_id}/transcript", headers=project_headers
    )
    assert (
        transcript.status_code == 200 and transcript.json()[0]["text"] == "Phim bat dau hom nay roi"
    )
    scenes_response = api_client.get(
        f"{base}/{recap_id}/items/{item_id}/scenes", headers=project_headers
    )
    assert scenes_response.status_code == 200
    script_scenes = scenes_response.json()
    assert script_scenes and script_scenes[0]["start_ms"] == 0

    draft = api_client.post(
        f"{base}/{recap_id}/items/{item_id}/scripts",
        headers=project_headers,
        json={"style": "recap"},
    )
    assert draft.status_code == 200, draft.text
    script = draft.json()
    assert script["status"] in {"draft", "needs_review"}
    approved = api_client.put(
        f"{base}/{recap_id}/scripts/{script['id']}",
        headers=project_headers,
        json={"approve": True},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    voices = api_client.get(f"{base}/voices", headers=project_headers)
    assert voices.status_code == 200 and voices.json()
    voice_id = voices.json()[0]["voice_id"]
    narration = api_client.post(
        f"{base}/{recap_id}/items/{item_id}/narration",
        headers=project_headers,
        json={"script_id": approved.json()["id"], "voice_id": voice_id},
    )
    assert narration.status_code == 202, narration.text
    run_job(narration.json()["id"])
    narration_row = api_client.get(
        f"{base}/{recap_id}/items/{item_id}/narration", headers=project_headers
    )
    assert narration_row.status_code == 200
    narration_id = narration_row.json()["id"]
    assert narration_row.json()["duration_ms"] == 2000

    clip = api_client.post(
        f"{base}/{recap_id}/items/{item_id}/render",
        headers=project_headers,
        json={"narration_id": narration_id},
    )
    assert clip.status_code == 202, clip.text
    clip_job = run_job(clip.json()["id"])
    clip_download = api_client.get(
        f"{base}/{recap_id}/artifacts/{clip_job['checkpoint_artifact_id']}/download",
        headers=project_headers,
    )
    assert clip_download.status_code == 200 and clip_download.content

    timeline = api_client.put(
        f"{base}/{recap_id}/timeline",
        headers=project_headers,
        json={"item_order": [item_id]},
    )
    assert timeline.status_code == 200, timeline.text
    assembly = api_client.post(
        f"{base}/{recap_id}/assemble",
        headers=project_headers,
        json={"timeline_version": timeline.json()["version"]},
    )
    assert assembly.status_code == 202, assembly.text
    final_job = run_job(assembly.json()["id"])
    final = api_client.get(
        f"{base}/{recap_id}/artifacts/{final_job['checkpoint_artifact_id']}/download",
        headers=project_headers,
    )
    assert final.status_code == 200 and final.content
    assert final.headers["content-type"].startswith("video/")
    paths = [row[0] for row in app.db.connection().execute("SELECT rel_path FROM recap_artifacts")]
    assert paths and all(path.startswith(f"recap/{recap_id}/") for path in paths)
    assert app.db.connection().execute("SELECT count(*) FROM source_videos").fetchone()[0] == 0
