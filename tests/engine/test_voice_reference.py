"""Reference voices: upload validation (FFmpeg), freeze/remap at intake, retention, editor save."""

from __future__ import annotations

import io
import math
import wave

import pytest
from conftest import png_bytes
from frameflow.db.repositories.artifacts import get_artifact_for_project
from frameflow.db.repositories.sources import get_source_video
from frameflow.db.repositories.voices import get_voice
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.preset import default_preset_value
from frameflow.domain.types import new_id
from frameflow.jobs.cleanup import pinned_artifact_ids

pytestmark = pytest.mark.requires_ffmpeg

BV = "https://www.bilibili.com/video/BV1GJ411x7h7"
TRANSCRIPT = "Xin chào, đây là giọng mẫu."


def wav_bytes(seconds: float, *, rate: int = 44100, channels: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            v = int(8000 * math.sin(2 * math.pi * 220 * i / rate))
            frames += v.to_bytes(2, "little", signed=True) * channels
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _preset(api_client) -> dict:
    r = api_client.post("/presets", json=default_preset_value().model_dump(mode="json"))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(api_client, data, *, name="Giọng mẫu", transcript=TRANSCRIPT, ext="wav"):
    """Reference voices live in the library (``POST /voices``), not in a preset."""
    form = {"name": name}
    if transcript is not None:
        form["transcript"] = transcript
    return api_client.post("/voices", data=form, files={"file": (f"ref.{ext}", data)})


def _upload_preset_asset(api_client, preset_id, data, *, kind, ext):
    return api_client.post(
        f"/presets/{preset_id}/assets", data={"kind": kind}, files={"file": (f"a.{ext}", data)}
    )


def test_upload_normalizes_to_24k_mono_and_keeps_the_transcript(api_client, app_data_dir):
    r = _upload(api_client, wav_bytes(4.0), transcript=f"  {TRANSCRIPT} ")
    assert r.status_code == 201, r.text
    asset = r.json()
    assert asset["transcript"] == TRANSCRIPT
    stored = (app_data_dir / "voices" / f"{asset['id']}.wav").read_bytes()
    assert sha256_bytes(stored) == asset["sha256"]
    with wave.open(io.BytesIO(stored)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (24000, 1, 2)
        assert abs(w.getnframes() / 24000 - 4.0) < 0.05  # no trimming
    content = api_client.get(f"/voices/{asset['id']}/content")
    assert content.status_code == 200 and content.headers["content-type"] == "audio/wav"
    assert content.content == stored


def test_mp3_reference_is_served_as_playable_wav_with_range_support(
    api_client, app_data_dir, ffmpeg_tools, tmp_path
):
    """The UI bug "audio player shows Error" (44.1 kHz stereo 13.8 s MP3): the stored file is the
    normalized WAV, and the content route must label it audio/wav and honour Range requests."""
    import subprocess

    ffmpeg, _ = ffmpeg_tools.require()
    src = tmp_path / "src.wav"
    src.write_bytes(wav_bytes(13.8, rate=44100, channels=2))
    mp3 = tmp_path / "ref.mp3"
    cp = subprocess.run(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-i",
            str(src),
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(mp3),
        ],
        capture_output=True,
        check=False,
    )
    if cp.returncode != 0:
        pytest.skip("this FFmpeg build cannot encode MP3")
    r = _upload(api_client, mp3.read_bytes(), ext="mp3")
    assert r.status_code == 201, r.text
    asset = r.json()
    assert asset["needs_replacement"] is False
    stored = (app_data_dir / "voices" / f"{asset['id']}.wav").read_bytes()
    assert stored[:4] == b"RIFF" and stored[8:12] == b"WAVE"  # extension matches the bytes
    url = f"/voices/{asset['id']}/content"
    full = api_client.get(url)
    assert full.status_code == 200
    assert full.headers["content-type"] == "audio/wav"
    assert full.headers["accept-ranges"] == "bytes"
    assert full.content == stored
    part = api_client.get(url, headers={"Range": "bytes=0-43"})
    assert part.status_code == 206
    assert part.headers["content-type"] == "audio/wav"
    assert part.headers["content-range"] == f"bytes 0-43/{len(stored)}"
    assert part.content == stored[:44]


@pytest.mark.parametrize(
    ("data", "transcript", "field"),
    [
        (wav_bytes(1.0), TRANSCRIPT, "file"),  # too short
        (wav_bytes(16.5, rate=8000, channels=1), TRANSCRIPT, "file"),  # too long
        (png_bytes(), TRANSCRIPT, "file"),  # no audio
        (b"not audio at all", TRANSCRIPT, "file"),
        (wav_bytes(4.0), None, "transcript"),
        (wav_bytes(4.0), "   ", "transcript"),
        (wav_bytes(4.0), "x" * 501, "transcript"),
    ],
)
def test_upload_validation(api_client, app_data_dir, data, transcript, field):
    r = _upload(api_client, data, transcript=transcript)
    assert r.status_code == 422, r.text
    assert any(key.split(".")[-1] == field for key in r.json()["field_errors"])
    voices = app_data_dir / "voices"
    assert not voices.exists() or list(voices.iterdir()) == []


def test_upload_accepts_fast_vietnamese_reference_without_guessing_word_rate(api_client):
    transcript = (
        "Mình tin chắc là đến 90% anh em, đều thích ăn món đậu nưa, nhưng mọi người có biết "
        "nó được làm ra thế nào không? Chính là từ mấy cái củ đang nằm trong chậu của Nhị Oa nè. "
        "Hôm nay chúng ta cùng nhau chiến món đậu nưa tê cay nha. Chỗ khoai nưa này mình đã gọt "
        "vỏ hết rồi, giờ thì đem cắt thành hạt lựu thôi. Ai cũng bảo không mang găng tay là "
        "ngứa điên người luôn"
    )
    r = _upload(api_client, wav_bytes(13.82), transcript=transcript)
    assert r.status_code == 201, r.text
    assert r.json()["transcript"] == transcript


def test_watermark_upload_rejects_a_transcript(api_client):
    preset = _preset(api_client)
    r = api_client.post(
        f"/presets/{preset['id']}/assets",
        data={"kind": "watermark", "transcript": TRANSCRIPT},
        files={"file": ("a.png", png_bytes())},
    )
    assert r.status_code == 422 and "transcript" in r.json()["field_errors"]


def test_preset_references_must_be_voice_reference_assets(api_client):
    preset = _preset(api_client)
    wm = _upload_preset_asset(api_client, preset["id"], png_bytes(), kind="watermark", ext="png")
    value = default_preset_value().model_dump(mode="json")
    value["voice"]["reference_asset_id"] = wm.json()["id"]
    r = api_client.put(f"/presets/{preset['id']}", json={"expected_revision": 1, "value": value})
    assert r.status_code == 422 and "body.voice.reference_asset_id" in r.json()["field_errors"]
    value["voice"]["reference_asset_id"] = None
    value["voice"].update(
        reference_artifact_id=new_id(), reference_sha256="0" * 64, reference_text="x"
    )
    r = api_client.put(f"/presets/{preset['id']}", json={"expected_revision": 1, "value": value})
    assert r.status_code == 422 and "body.voice.reference_artifact_id" in r.json()["field_errors"]


def _preset_with_reference(api_client) -> tuple[dict, dict]:
    preset = _preset(api_client)
    asset = _upload(api_client, wav_bytes(4.0)).json()
    value = default_preset_value().model_dump(mode="json")
    value["voice"]["reference_asset_id"] = asset["id"]
    r = api_client.put(f"/presets/{preset['id']}", json={"expected_revision": 1, "value": value})
    assert r.status_code == 200, r.text
    assert r.json()["voice"]["reference_asset_id"] == asset["id"]
    return r.json(), asset


def test_batch_intake_freezes_the_reference_into_the_project(
    api_client, project, project_headers, app_db, project_root, app_data_dir
):
    _intake(api_client, project, project_headers, app_db, project_root, app_data_dir)


def _intake(api_client, project, project_headers, app_db, project_root, app_data_dir):
    preset, asset = _preset_with_reference(api_client)
    r = api_client.post(
        f"/projects/{project.id}/batches",
        json={"inputs": [{"kind": "url", "value": BV}], "preset_id": preset["id"]},
        headers=project_headers,
    )
    assert r.status_code == 201, r.text
    applied = r.json()["batch"]["applied_preset"]["voice"]
    assert applied["reference_asset_id"] is None
    artifact_id = applied["reference_artifact_id"]
    assert applied["reference_sha256"] == asset["sha256"]
    assert applied["reference_text"] == TRANSCRIPT
    source_id = r.json()["items"][0]["source_id"]
    source = get_source_video(app_db.connection(), source_id)
    voice = source.localization_settings.voice
    assert (voice.reference_artifact_id, voice.reference_sha256, voice.reference_text) == (
        artifact_id,
        asset["sha256"],
        TRANSCRIPT,
    )
    artifact = get_artifact_for_project(app_db.connection(), artifact_id, project.id)
    assert artifact.kind == "voice_reference" and artifact.sha256 == asset["sha256"]
    assert sha256_bytes((project_root / artifact.path).read_bytes()) == asset["sha256"]
    assert artifact_id in pinned_artifact_ids(app_db.connection(), project.id)
    # Content of the project copy is served to this project only.
    dl = api_client.get(f"/artifacts/{artifact_id}/download", headers=project_headers)
    assert dl.status_code == 200 and dl.headers["content-type"] == "audio/wav"
    # Deleting the preset leaves the library voice and the project copy alone.
    assert api_client.delete(f"/presets/{preset['id']}").status_code == 204
    assert get_voice(app_db.connection(), asset["id"]) is not None
    assert (app_data_dir / "voices" / f"{asset['id']}.wav").is_file()
    assert (project_root / artifact.path).is_file()
    return source_id, voice


def test_library_voice_survives_deleting_any_preset_that_uses_it(api_client, app_db, app_data_dir):
    preset, asset = _preset_with_reference(api_client)
    other = _preset(api_client)
    value = default_preset_value().model_dump(mode="json")
    value["voice"]["reference_asset_id"] = asset["id"]
    assert api_client.put(
        f"/presets/{other['id']}", json={"expected_revision": 1, "value": value}
    ).is_success
    path = app_data_dir / "voices" / f"{asset['id']}.wav"
    for doomed in (preset, other):
        assert api_client.delete(f"/presets/{doomed['id']}").status_code == 204
        assert get_voice(app_db.connection(), asset["id"]) is not None
        assert path.is_file()
    assert api_client.get(f"/voices/{asset['id']}/content").status_code == 200


def _editor_put(api_client, headers, source_id, settings):
    state = api_client.get(f"/sources/{source_id}/editor", headers=headers).json()
    return api_client.put(
        f"/sources/{source_id}/editor",
        json={
            "expected_editor_revision": state["editor_revision"],
            "expected_active_extraction_id": state["active_extraction_id"],
            "commands": [],
            "render_spec": state["render_spec"],
            "localization_settings": settings,
        },
        headers=headers,
    )


def test_editor_save_validates_the_reference(
    api_client, project, project_headers, app_db, project_root, app_data_dir
):
    source_id, _voice = _intake(
        api_client, project, project_headers, app_db, project_root, app_data_dir
    )
    settings = get_source_video(app_db.connection(), source_id).localization_settings
    base = settings.model_dump(mode="json")

    def with_voice(**update):
        data = {**base, "voice": {**base["voice"], **update}}
        return _editor_put(api_client, project_headers, source_id, data)

    r = with_voice(reference_text="Một câu khác")
    assert r.status_code == 422
    assert "localization_settings.voice.reference_text" in r.json()["field_errors"]
    r = with_voice(reference_sha256="f" * 64)
    assert r.status_code == 422
    r = with_voice(reference_artifact_id=new_id())
    assert r.status_code == 422
    r = with_voice(reference_asset_id=new_id())
    assert r.status_code == 422
    # Changing something else while keeping the frozen reference is accepted.
    r = with_voice(voice_id="reference")
    assert r.status_code == 200, r.text
    # Removing the reference is allowed (synthesis enqueue will then ask for one).
    r = with_voice(reference_artifact_id=None, reference_sha256=None, reference_text=None)
    assert r.status_code == 200, r.text
