"""The voice library API: upload, list, edit, delete and serve reference voices."""

from __future__ import annotations

import io
import math
import wave

import pytest
from frameflow.db.repositories.presets import get_preset
from frameflow.db.repositories.voices import get_voice, insert_voice
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.preset import default_preset_value
from frameflow.domain.types import new_id
from frameflow.domain.voice import Voice
from frameflow.errors import ValidationFailed

TRANSCRIPT = "Xin chào, đây là giọng mẫu."


def wav_bytes(seconds: float, *, rate: int = 24000, channels: int = 1) -> bytes:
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


def _assert_no_files(directory):
    """Nothing at all is left, temporary upload files included."""
    assert not directory.exists() or list(directory.iterdir()) == []


def _upload(api_client, data, *, name="Giọng A", transcript=TRANSCRIPT):
    form = {"name": name}
    if transcript is not None:
        form["transcript"] = transcript
    return api_client.post("/voices", data=form, files={"file": ("ref.wav", data)})


def insert_voice_row(
    app_db, app_data_dir, *, seconds=5.0, name="Giọng B", rel_dir="voices", write=True, rel=None
):
    """A library row (and its file) without going through the FFmpeg upload path."""
    content = wav_bytes(seconds)
    vid = new_id()
    rel = rel or f"{rel_dir}/{vid}.wav"
    if write:
        (app_data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (app_data_dir / rel).write_bytes(content)
    with app_db.transaction() as tx:
        return insert_voice(
            tx,
            Voice(
                id=vid,
                name=name,
                rel_path=rel,
                sha256=sha256_bytes(content),
                size_bytes=len(content),
                transcript="Xin chào",
                created_at=tx.now_iso,
                updated_at=tx.now_iso,
            ),
        )


def _preset_using(api_client, voice_id):
    created = api_client.post("/presets", json=default_preset_value().model_dump(mode="json"))
    assert created.status_code == 201, created.text
    value = default_preset_value().model_dump(mode="json")
    value["name"] = "Dùng giọng"
    value["voice"]["reference_asset_id"] = voice_id
    r = api_client.put(
        f"/presets/{created.json()['id']}", json={"expected_revision": 1, "value": value}
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.requires_ffmpeg
def test_upload_list_put_delete_voice(api_client, app_data_dir):
    r = _upload(api_client, wav_bytes(4.0), name="  Giọng A ", transcript=f" {TRANSCRIPT} ")
    assert r.status_code == 201, r.text
    voice = r.json()
    assert voice["name"] == "Giọng A" and voice["transcript"] == TRANSCRIPT
    assert voice["needs_replacement"] is False and voice["used_by"] == []
    assert abs(voice["duration_ms"] - 4000) < 50
    path = app_data_dir / "voices" / f"{voice['id']}.wav"
    assert path.is_file() and sha256_bytes(path.read_bytes()) == voice["sha256"]
    assert set(voice) == {
        "id", "name", "transcript", "sha256", "duration_ms", "needs_replacement",
        "used_by", "created_at", "updated_at",
    }  # fmt: skip

    listed = api_client.get("/voices").json()
    assert [v["id"] for v in listed] == [voice["id"]]
    assert listed[0]["sha256"] == voice["sha256"] and listed[0]["duration_ms"] is not None

    put = api_client.put(
        f"/voices/{voice['id']}", json={"name": "Giọng mới", "transcript": "Câu mới"}
    )
    assert put.status_code == 200, put.text
    assert put.json()["name"] == "Giọng mới" and put.json()["transcript"] == "Câu mới"
    assert api_client.get("/voices").json()[0]["name"] == "Giọng mới"
    bad = api_client.put(f"/voices/{voice['id']}", json={"name": "", "transcript": "x"})
    assert bad.status_code == 422
    assert api_client.put(f"/voices/{voice['id']}", json={"name": "x"}).status_code == 422
    assert (
        api_client.put(f"/voices/{new_id()}", json={"name": "x", "transcript": "y"}).status_code
        == 404
    )

    content = api_client.get(f"/voices/{voice['id']}/content")
    assert content.status_code == 200 and content.headers["content-type"] == "audio/wav"
    assert content.content == path.read_bytes()

    assert api_client.delete(f"/voices/{voice['id']}").status_code == 204
    assert not path.exists()
    assert api_client.get("/voices").json() == []
    assert api_client.delete(f"/voices/{voice['id']}").status_code == 404


@pytest.mark.requires_ffmpeg
@pytest.mark.parametrize(
    ("data", "transcript", "name", "field"),
    [
        (wav_bytes(1.0), TRANSCRIPT, "A", "file"),  # too short
        (wav_bytes(16.5), TRANSCRIPT, "A", "file"),  # too long
        (wav_bytes(4.0), None, "A", "transcript"),
        (wav_bytes(4.0), "   ", "A", "transcript"),
        (wav_bytes(4.0), "x" * 501, "A", "transcript"),
        (wav_bytes(4.0), TRANSCRIPT, "   ", "name"),
        (wav_bytes(4.0), TRANSCRIPT, "n" * 121, "name"),
        (wav_bytes(4.0), TRANSCRIPT, "\0a", "name"),
        (wav_bytes(4.0), "\0a", "A", "transcript"),
    ],
)
def test_upload_rejects_out_of_range_clip_and_bad_fields(
    api_client, app_data_dir, data, transcript, name, field
):
    r = _upload(api_client, data, name=name, transcript=transcript)
    assert r.status_code == 422, r.text
    assert any(key.split(".")[-1] == field for key in r.json()["field_errors"])
    _assert_no_files(app_data_dir / "voices")
    assert api_client.get("/voices").json() == []


@pytest.mark.requires_ffmpeg
def test_upload_leaves_no_file_when_the_row_cannot_be_saved(api_client, app_data_dir, monkeypatch):
    from frameflow.api.routes import voices as routes

    def refuse(*_args, **_kwargs):
        raise ValidationFailed("the row was refused")

    monkeypatch.setattr(routes, "insert_voice", refuse)
    assert _upload(api_client, wav_bytes(4.0)).status_code == 422
    assert (app_data_dir / "voices").is_dir()  # the clip had been stored
    _assert_no_files(app_data_dir / "voices")


@pytest.mark.parametrize("body", [{"name": "\0a"}, {"transcript": "\0a"}])
def test_edit_rejects_a_nul_character(api_client, app_db, app_data_dir, body):
    voice = insert_voice_row(app_db, app_data_dir)
    r = api_client.put(f"/voices/{voice.id}", json={"name": "x", "transcript": "y", **body})
    assert r.status_code == 422, r.text
    assert list(r.json()["field_errors"]) == list(body)
    assert get_voice(app_db.connection(), voice.id) == voice


def test_list_reports_needs_replacement_and_used_by(api_client, app_db, app_data_dir):
    ok = insert_voice_row(app_db, app_data_dir, seconds=5.0, name="ok")
    long_ = insert_voice_row(app_db, app_data_dir, seconds=16.0, name="long")
    short = insert_voice_row(app_db, app_data_dir, seconds=2.0, name="short")
    gone = insert_voice_row(app_db, app_data_dir, seconds=5.0, name="gone", write=False)
    legacy = insert_voice_row(
        app_db, app_data_dir, name="legacy", rel_dir=f"presets/{new_id()}/assets"
    )
    preset = _preset_using(api_client, ok.id)
    by_id = {v["id"]: v for v in api_client.get("/voices").json()}
    assert {k: v["needs_replacement"] for k, v in by_id.items()} == {
        ok.id: False,
        long_.id: True,
        short.id: True,
        gone.id: True,
        legacy.id: False,
    }
    assert by_id[gone.id]["duration_ms"] is None
    assert by_id[ok.id]["used_by"] == [preset["name"]] and by_id[long_.id]["used_by"] == []
    # A migrated voice keeps its place under presets/ and is still served.
    assert api_client.get(f"/voices/{legacy.id}/content").status_code == 200


def test_delete_voice_clears_preset_reference(api_client, app_db, app_data_dir):
    voice = insert_voice_row(app_db, app_data_dir)
    preset = _preset_using(api_client, voice.id)
    assert api_client.delete(f"/voices/{voice.id}").status_code == 204
    assert get_voice(app_db.connection(), voice.id) is None
    assert not (app_data_dir / voice.rel_path).exists()
    after = get_preset(app_db.connection(), preset["id"])
    assert after.voice.reference_asset_id is None and after.revision == preset["revision"] + 1


def test_content_rejects_path_outside_roots(api_client, app_db, app_data_dir):
    (app_data_dir / "logs" / "secret.wav").write_bytes(wav_bytes(4.0))
    outside = insert_voice_row(
        app_db, app_data_dir, rel="logs/secret.wav", write=False, name="outside"
    )
    assert api_client.get(f"/voices/{outside.id}/content").status_code == 404
    assert api_client.get(f"/voices/{new_id()}/content").status_code == 404


def test_list_survives_malformed_or_out_of_root_rel_paths(api_client, app_db, app_data_dir):
    (app_data_dir / "logs" / "secret.wav").write_bytes(wav_bytes(5.0))
    (app_data_dir.parent / "x.wav").write_bytes(wav_bytes(5.0))
    good = insert_voice_row(app_db, app_data_dir, name="good")
    dots = insert_voice_row(app_db, app_data_dir, rel="../x.wav", write=False, name="dots")
    outside = insert_voice_row(app_db, app_data_dir, rel="logs/secret.wav", write=False, name="out")
    absolute = insert_voice_row(app_db, app_data_dir, rel="/etc/hosts", write=False, name="abs")
    r = api_client.get("/voices")
    assert r.status_code == 200, r.text
    by_id = {v["id"]: v for v in r.json()}
    assert by_id[good.id]["needs_replacement"] is False
    for bad in (dots, outside, absolute):
        assert by_id[bad.id]["needs_replacement"] is True and by_id[bad.id]["duration_ms"] is None
        assert api_client.get(f"/voices/{bad.id}/content").status_code == 404


def test_delete_never_unlinks_a_file_outside_the_voice_roots(api_client, app_db, app_data_dir):
    secret = app_data_dir / "logs" / "secret.wav"
    secret.write_bytes(wav_bytes(5.0))
    outside = app_data_dir.parent / "x.wav"
    outside.write_bytes(wav_bytes(5.0))
    for rel in ("logs/secret.wav", "../x.wav"):
        row = insert_voice_row(app_db, app_data_dir, rel=rel, write=False)
        assert api_client.delete(f"/voices/{row.id}").status_code == 204
        assert get_voice(app_db.connection(), row.id) is None
    assert secret.is_file() and outside.is_file()


def test_delete_does_not_follow_a_symlink_out_of_the_roots(api_client, app_db, app_data_dir):
    target = app_data_dir / "logs" / "target.wav"
    target.write_bytes(wav_bytes(5.0))
    link = app_data_dir / "voices" / "link.wav"
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(target)
    row = insert_voice_row(app_db, app_data_dir, rel="voices/link.wav", write=False)
    assert api_client.get(f"/voices/{row.id}/content").status_code == 404
    assert api_client.delete(f"/voices/{row.id}").status_code == 204
    assert target.is_file()


def test_a_library_folder_linked_elsewhere_is_not_trusted(api_client, app_db, app_data_dir, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    target = outside / "target.wav"
    target.write_bytes(wav_bytes(5.0))
    root = app_data_dir / "voices"
    if root.exists():
        root.rmdir()
    root.symlink_to(outside, target_is_directory=True)
    row = insert_voice_row(app_db, app_data_dir, rel="voices/target.wav", write=False)
    assert api_client.get(f"/voices/{row.id}/content").status_code == 404
    assert api_client.delete(f"/voices/{row.id}").status_code == 204
    assert target.is_file()


def test_content_404_for_missing_or_changed_file(api_client, app_db, app_data_dir):
    gone = insert_voice_row(app_db, app_data_dir, write=False)
    assert api_client.get(f"/voices/{gone.id}/content").status_code == 404
    changed = insert_voice_row(app_db, app_data_dir)
    (app_data_dir / changed.rel_path).write_bytes(b"RIFFx")
    assert api_client.get(f"/voices/{changed.id}/content").status_code == 404
