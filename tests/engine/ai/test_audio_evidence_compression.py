"""Audio transport per protocol: FLAC for Gemini, MP3 for chat; persisted evidence stays WAV."""

import base64
import math
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import pytest
from frameflow.ai import evidence_batches, media_bridge
from frameflow.db.repositories.artifacts import list_artifacts
from frameflow.domain.enums import ArtifactKind
from frameflow.domain.hashing import sha256_file


def _voiced_wav(path: Path, seconds: int = 30) -> bytes:
    rate = 16_000
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        for n in range(rate * seconds):
            # A voiced, changing harmonic signal: this is deliberately not silence.
            t = n / rate
            value = int(11_000 * math.sin(2 * math.pi * (145 + 35 * math.sin(t / 3)) * t))
            out.writeframesraw(value.to_bytes(2, "little", signed=True))
    return path.read_bytes()


def _batch_count(blocks: list[dict[str, str]]) -> int:
    messages = [{"role": "user", "content": [{"type": "text", "text": "samples"}, *blocks]}]
    count = 0
    while True:
        _batch, selected, remaining = evidence_batches.select_batch(messages)
        count += 1
        if not remaining:
            return count
        evidence_batches.consume_batch(messages, selected)


@pytest.mark.requires_ffmpeg
def test_gemini_flac_is_lossless_and_smaller_than_saved_wav(tmp_path: Path) -> None:
    wav = tmp_path / "voice.wav"
    saved = _voiced_wav(wav)
    ffmpeg = Path(shutil.which("ffmpeg") or pytest.fail("ffmpeg is required"))
    block = media_bridge._audio_evidence_block(
        ffmpeg, wav, {"connection_snapshot": {"protocol": "gemini_native"}}
    )
    assert block["mime_type"] == "audio/flac"
    encoded = base64.b64decode(block["data_base64"])
    assert len(encoded) < len(saved)
    assert wav.read_bytes() == saved
    assert not wav.with_suffix(".flac").exists()

    decoded = tmp_path / "decoded.wav"
    subprocess.run(
        [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0", "-f", "wav", str(decoded)],
        input=encoded, check=True,
    )
    with wave.open(str(decoded), "rb") as out:
        assert out.getnchannels() == 1 and out.getframerate() == 16_000 and out.getsampwidth() == 2
        assert out.readframes(out.getnframes()) == saved[44:]


@pytest.mark.requires_ffmpeg
def test_official_openai_gets_mp3_in_a_third_of_the_batches(tmp_path: Path) -> None:
    from frameflow.ai.protocols import _chat_part

    wav = tmp_path / "voice.wav"
    saved = _voiced_wav(wav)
    ffmpeg = Path(shutil.which("ffmpeg") or pytest.fail("ffmpeg is required"))
    block = media_bridge._audio_evidence_block(
        ffmpeg, wav, {"connection_snapshot": {
            "protocol": "openai_chat_completions", "base_url": "https://api.openai.com/v1",
        }}
    )
    assert block["mime_type"] == "audio/mpeg"
    assert _chat_part(block)["input_audio"]["format"] == "mp3"
    assert wav.read_bytes() == saved and not wav.with_suffix(".mp3").exists()
    decoded = tmp_path / "decoded.wav"
    subprocess.run(
        [str(ffmpeg), "-loglevel", "error", "-y", "-f", "mp3", "-i", "pipe:0", str(decoded)],
        input=base64.b64decode(block["data_base64"]), check=True,
    )
    with wave.open(str(decoded), "rb") as out:
        assert out.getnchannels() == 1 and out.getframerate() == 16_000
        assert abs(out.getnframes() / 16_000 - 30) < 0.2  # nothing is cut off
    wav_block = {**block, "mime_type": "audio/wav", "data_base64": base64.b64encode(saved).decode()}
    assert (_batch_count([wav_block] * 6), _batch_count([block] * 6)) == (6, 2)


def test_other_protocols_keep_wav(tmp_path: Path) -> None:
    wav = tmp_path / "voice.wav"
    _voiced_wav(wav, seconds=1)
    ffmpeg = Path(shutil.which("ffmpeg") or pytest.fail("ffmpeg is required"))
    for run in ({}, {"connection_snapshot": {"protocol": "anthropic_messages"}}):
        block = media_bridge._audio_evidence_block(ffmpeg, wav, run)
        assert block["mime_type"] == "audio/wav"


def test_compatible_chat_gateway_gets_original_wav(tmp_path: Path) -> None:
    from frameflow.ai.protocols import _chat_part

    wav = tmp_path / "voice.wav"
    saved = _voiced_wav(wav, seconds=1)
    block = media_bridge._audio_evidence_block(
        Path("ffmpeg"), wav, {"connection_snapshot": {
            "protocol": "openai_chat_completions",
            "base_url": "https://api.openai.com.example/v1",
        }},
    )
    wire_audio = _chat_part(block)["input_audio"]
    assert wire_audio["format"] == "wav"
    assert base64.b64decode(wire_audio["data"]) == saved


@pytest.mark.parametrize("protocol", ["gemini_native", "openai_chat_completions"])
def test_failed_compression_falls_back_to_wav(
    tmp_path: Path, monkeypatch: Any, protocol: str
) -> None:
    wav = tmp_path / "voice.wav"
    _voiced_wav(wav, seconds=1)
    monkeypatch.setattr(
        media_bridge, "_run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, b"", b"failed")
    )
    block = media_bridge._audio_evidence_block(
        Path("ffmpeg"), wav, {"connection_snapshot": {
            "protocol": protocol, "base_url": "https://api.openai.com/v1",
        }}
    )
    assert block["mime_type"] == "audio/wav"


@pytest.mark.parametrize("mode", ["larger", "timeout"])
def test_unhelpful_flac_compression_falls_back_to_wav(
    tmp_path: Path, monkeypatch: Any, mode: str,
) -> None:
    wav = tmp_path / "voice.wav"
    saved = _voiced_wav(wav, seconds=1)
    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if mode == "timeout":
            raise subprocess.TimeoutExpired(argv, 15)
        Path(argv[-1]).write_bytes(b"0" * (len(saved) + 1))
        return subprocess.CompletedProcess(argv, 0, b"", b"")
    monkeypatch.setattr(media_bridge, "_run", run)
    block = media_bridge._audio_evidence_block(
        Path("ffmpeg"), wav, {"connection_snapshot": {"protocol": "gemini_native"}}
    )
    assert block["mime_type"] == "audio/wav"
    assert base64.b64decode(block["data_base64"]) == saved
    assert not wav.with_suffix(".flac").exists()


@pytest.mark.requires_ffmpeg
def test_flac_reduces_real_evidence_batch_count(tmp_path: Path) -> None:
    wav = tmp_path / "voice.wav"
    _voiced_wav(wav)
    ffmpeg = Path(shutil.which("ffmpeg") or pytest.fail("ffmpeg is required"))
    wav_block = {"type": "audio", "mime_type": "audio/wav", "data_base64": base64.b64encode(wav.read_bytes()).decode()}
    flac_block = media_bridge._audio_evidence_block(
        ffmpeg, wav, {"connection_snapshot": {"protocol": "gemini_native"}}
    )
    flac_block = {"type": "audio", "mime_type": flac_block["mime_type"], "data_base64": flac_block["data_base64"]}
    assert _batch_count([wav_block] * 4) > _batch_count([flac_block] * 4)
    assert _batch_count([flac_block] * 4) == 1


@pytest.mark.requires_ffmpeg
def test_excerpt_persists_original_wav_hash_and_actual_coverage(
    app_context: Any, make_source_video: Any, project: Any,
    tmp_path: Path, monkeypatch: Any,
) -> None:
    source = make_source_video(duration_ms=3000)
    incoming = tmp_path / "input.wav"
    _voiced_wav(incoming, seconds=3)
    monkeypatch.setattr(media_bridge, "_media_file", lambda *a: (project, source, incoming, None))
    evidence: list[tuple[Any, Any]] = []
    def save_evidence(ctx: Any, run: Any, artifact: Any, kind: Any, metadata: Any, subject: Any) -> str:
        evidence.append((artifact, metadata))
        return "evidence"
    monkeypatch.setattr(
        media_bridge, "_evidence",
        save_evidence,
    )
    result = media_bridge.audio_excerpt(
        app_context,
        {"id": "audio-compression-test", "connection_snapshot": {"protocol": "gemini_native"}},
        start_ms=500, end_ms=2500,
    )
    artifact, metadata = evidence[0]
    saved = Path(project.root_path) / artifact.path
    assert saved.suffix == ".wav" and saved.read_bytes()[:4] == b"RIFF"
    assert artifact.sha256 == sha256_file(saved)
    assert result["media"][0]["mime_type"] == "audio/flac"
    assert result["evidence_id"] == "evidence"
    assert result["coverage"] == {"start_ms": 500, "end_ms": 2500}
    assert metadata == {"start_ms": 500, "end_ms": 2500, "input_artifact_id": None, "candidate_id": None}
    assert len(list_artifacts(app_context.db.connection(), project.id, kind=ArtifactKind.voice)) == 1
