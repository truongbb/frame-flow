import json
from base64 import b64decode
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest
from frameflow.ai.contracts import AITurn
from frameflow.db.repositories import recap
from frameflow.domain.hashing import sha256_bytes, sha256_json
from frameflow.domain.recap import RecapArtifact, RecapItem
from frameflow.domain.types import new_id
from frameflow.errors import ErrorCode, FrameFlowError
from frameflow.jobs import recap_worker
from frameflow.jobs.handlers import CancelToken
from frameflow.media.extraction.backends import AsrCue, OcrResult, UsedModel
from frameflow.media.extraction.cues import Cue
from frameflow.media.tools import FfmpegTools
from frameflow.services.recap import understanding
from frameflow.services.recap.language import detect_source_language
from frameflow.services.recap.understanding import analyze_cues, recognize_asr
from PIL import Image


@pytest.mark.parametrize("language,text", [
    ("ja", "こんにちは"), ("ko", "안녕하세요"), ("zh", "你好"), ("vi", "Xin chào"),
])
def test_language_forwarding(language, text):
    calls = []

    class Backend:
        def transcribe(self, path, *, language, cancel, progress):
            calls.append(language)
            return [AsrCue(0, 1000, text, 0.9)]

    assert detect_source_language(text) == language
    cues, detected = recognize_asr(
        Backend(), Path("in.wav"), language=None, cancel=CancelToken(), duration_ms=1000,
    )
    assert calls == [None, language]
    assert detected == language
    assert cues == [Cue(0, 1000, text, 0.9)]


def test_no_audio_without_ocr_needs_review():
    result = analyze_cues("in.mp4", [])
    assert result.status == "needs_review"
    assert result.transcript == []
    assert result.error_code == "recap_no_transcript"


@pytest.mark.parametrize("confidence,status", [(0.9, "complete"), (0.2, "needs_review")])
def test_ocr_only_object_cue(confidence, status):
    cue = Cue(0, 1000, "Xin chào", confidence)
    result = analyze_cues("in.mp4", [cue], frames=[(0, bytes(32))], duration_ms=1000)
    assert result.language == "vi"
    assert result.transcript == [cue]
    assert result.status == status


@pytest.mark.parametrize("capabilities", [{}, {"media": True}, {"image": False}, {"image": None}, {"image": 1}])
def test_multimodal_requires_explicit_image_support(monkeypatch, capabilities):
    ctx = SimpleNamespace(app=object())
    monkeypatch.setattr("frameflow.ai.connections.get_connection", lambda *_: SimpleNamespace(capabilities=capabilities))
    monkeypatch.setattr("frameflow.ai.runtime.generate_turn", lambda *a, **kw: pytest.fail("sent media"))
    assert understanding.optional_multimodal(ctx, "connection", [(0, b"frame")]) is None


@pytest.mark.parametrize("backend,error", [
    ("asr", None),
    ("ocr", None),
    ("asr", ErrorCode.PROVIDER_OUTCOME_UNKNOWN),
    ("asr", ErrorCode.PROVIDER_AUTH_FAILED),
])
def test_understanding_worker_and_transcript_routes(
    app_context, project, project_headers, api_client, monkeypatch, backend, error,
):
    app = app_context
    app.settings = replace(app.settings, ai_recap_studio=True)
    settings = {"rights_acknowledged": True}
    connection_id = new_id()
    if backend == "asr":
        settings["ai_connection_id"] = connection_id
    response = api_client.post(f"/projects/{project.id}/recap", headers=project_headers, json=settings)
    assert response.status_code == 201
    rid = response.json()["id"]
    assert response.json()["settings"] == settings
    iid = new_id()
    rel = f"recap/{rid}/items/{iid}/normalized.mp4"
    video = Path(project.root_path) / rel
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"normalized media")
    with app.db.transaction() as tx:
        recap.insert_recap_item(tx, project.id, RecapItem(
            id=iid, recap_project_id=rid, ordinal=0, source_kind="local",
        ))
        artifact = RecapArtifact(
            id=new_id(), project_id=project.id, recap_project_id=rid, item_id=iid,
            kind="video", rel_path=rel, sha256=sha256_bytes(video.read_bytes()), size_bytes=video.stat().st_size,
        )
        recap.insert_recap_artifact(tx, artifact)
        tx.conn.execute("UPDATE recap_items SET source_artifact_id=? WHERE id=?", (artifact.id, iid))

    path = f"/projects/{project.id}/recap/{rid}/items/{iid}"
    assert api_client.get(path + "/transcript", headers=project_headers).status_code == 404
    queued = api_client.post(path + "/understand", headers=project_headers)
    assert queued.status_code == 202
    job_id = queued.json()["id"]
    frame = bytes(range(256)) * 225
    def run(argv, *, cancel, cwd, timeout_s):
        if argv[0] == "ffprobe":
            assert Path(argv[-1]) == video
            streams = [{"codec_type":"video","codec_name":"h264","index":0,"width":320,"height":180}]
            if backend == "asr":
                streams.append({"codec_type":"audio","codec_name":"aac","index":1,"tags":{"language":"jpn"}})
            payload = {"format":{"duration":"1.0"}, "streams":streams}
            return CompletedProcess(argv, 0, json.dumps(payload).encode(), b"")
        assert argv[0] == "ffmpeg" and str(video) in argv
        Path(argv[-1]).write_bytes(frame if "rawvideo" in argv else b"test wav")
        return CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(recap_worker, "run_cancellable_subprocess", run)
    monkeypatch.setattr(understanding, "resolve_ffmpeg_tools", lambda _: FfmpegTools(Path("ffmpeg"),Path("ffprobe")))
    app.model_registry = SimpleNamespace(default_model_id=lambda area: area, get_spec=lambda area: area,
                                        require_installed=lambda _: video.parent)
    def transcribe(wav, *, language, cancel, progress):
        assert backend == "asr" and language == "ja" and wav.read_bytes() == b"test wav"
        return [AsrCue(0, 1000, "こんにちは", 0.9)]
    def recognize(image):
        assert backend == "ocr" and image.shape == (180,320) and image.tobytes() == frame
        return OcrResult("Xin chào", 0.9)
    used = UsedModel(backend, "test", backend, "1", "cpu")
    backends = SimpleNamespace(
        load_asr=lambda *_: (SimpleNamespace(used=used, transcribe=transcribe), []),
        load_ocr=lambda *_: SimpleNamespace(used=used, recognize=recognize),
    )
    monkeypatch.setattr(understanding, "default_backend_registry", lambda: backends)
    calls = []
    def get_connection(context, selected):
        assert backend == "asr" and context is app and selected == connection_id
        return SimpleNamespace(capabilities={"image":True}, revision=7)
    def generate_turn(context, selected, messages, tools, expected_revision, timeout_s):
        assert timeout_s == 300
        assert context is app and selected == connection_id and tools == [] and expected_revision == 7
        calls.append(messages)
        if error:
            raise FrameFlowError(error, "private provider details", status_code=502)
        return AITurn({"content":"private provider details"}, [], {})
    monkeypatch.setattr("frameflow.ai.connections.get_connection", get_connection)
    monkeypatch.setattr("frameflow.ai.runtime.generate_turn", generate_turn)
    assert recap_worker.RecapWorker(app.db, app=app).run_once()
    conn = app.db.connection()
    attempt = conn.execute("SELECT * FROM recap_job_attempts WHERE job_id=?", (job_id,)).fetchone()
    expected_code = {None:None, ErrorCode.PROVIDER_OUTCOME_UNKNOWN:"unknown_provider_outcome",
                     ErrorCode.PROVIDER_AUTH_FAILED:"multimodal_provider_failed"}[error]
    assert attempt["error_code"] == expected_code
    state = conn.execute("SELECT status FROM recap_jobs WHERE id=?", (job_id,)).fetchone()[0]
    assert state == ("needs_review" if error else "completed")
    result = recap.get_understanding(conn, project.id, rid, iid)
    assert result.model_id == backend and "private provider details" not in str(result.scene_map)
    if backend == "asr":
        assert len(calls) == 1 and calls[0][0]["role"] == "user"
        prompt, picture = calls[0][0]["content"]
        assert prompt["type"] == "text" and prompt["text"]
        assert picture["type"] == "image" and picture["mime_type"] == "image/png"
        with Image.open(BytesIO(b64decode(picture["data_base64"], validate=True))) as image:
            assert image.size == (320,180) and image.tobytes() == frame
        ref = sha256_json({"connection_id":connection_id,"revision":7,"messages":calls[0]})
        assert result.scene_map["provider_request_id"] == attempt["provider_request_id"] == ref
    else:
        assert not calls and attempt["provider_request_id"] is None

    stored = conn.execute("SELECT * FROM recap_artifacts WHERE id=? AND kind='transcript'",
                          (result.transcript_artifact_id,)).fetchone()
    data = (Path(project.root_path) / stored["rel_path"]).read_bytes()
    assert stored["sha256"] == sha256_bytes(data) and stored["size_bytes"] == len(data)
    transcript = json.loads(data)
    assert transcript["language"] == ("ja" if backend == "asr" else "vi")
    assert transcript["cues"][0]["text"] == ("こんにちは" if backend == "asr" else "Xin chào")
    assert api_client.get(path + "/transcript", headers=project_headers).json() == transcript["cues"]
    assert api_client.get(path + "/scenes", headers=project_headers).json() == result.scene_map["scenes"]
