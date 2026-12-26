"""vieneu_local with a fake engine: seeded chunk loop, missing model message, CPU recovery, seeding."""

from __future__ import annotations

import io
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig
from frameflow.errors import (
    LocalModelMissing,
    ModelNotInstalled,
)
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    ResourceSnapshot,
    configure_local_resources,
)
from frameflow.media.tts_local.chunking import split_text
from frameflow.providers import tts_vieneu
from frameflow.providers.base import ReferenceVoice, TTSRequest

LONG = " ".join(f"Câu thứ {i} " + "nội dung " * 6 + "." for i in range(8))
MISSING = "VieNeu-TTS is not installed. Open Models to install it"


def ref_wav(seconds: float = 3.0, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((1000).to_bytes(2, "little", signed=True) * int(seconds * rate))
    return buf.getvalue()


class FakeEngine:
    def __init__(self, log, *, oom_on: int | None = None):
        self.device = "cpu"
        self.log = log
        self.oom_on = oom_on
        self.closed = False

    def load_reference(self, path, transcript):
        self.log.append(("ref", Path(path).name, transcript))
        return transcript

    def infer_chunk(self, text, reference, *, seed):
        self.log.append(("chunk", text, {"seed": seed}))
        n = sum(1 for e in self.log if e[0] == "chunk")
        if self.oom_on == n:
            raise RuntimeError("MPS backend out of memory (fake)")
        return [0.5] * (9600 * max(1, len(text.split())))

    def encode(self, parts):
        frames = b"".join(
            int(v * 32767).to_bytes(2, "little", signed=True) for p in parts for v in p
        )
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(frames)
        return buf.getvalue()

    def close(self):
        self.closed = True


class FakeModels:
    def __init__(self, tmp: Path, *, installed: bool = True):
        self.dir = tmp / "vieneu-gen"
        self.dir.mkdir(exist_ok=True)
        self.installed = installed

    def state(self, model_id):
        return SimpleNamespace(status="installed" if self.installed else "not_installed")

    def pin(self, model_id):
        if not self.installed:
            raise ModelNotInstalled(model_id=model_id, status="not_installed")
        return SimpleNamespace(generation_rel_path="vieneu/generations/g1")

    def require_pinned(self, pinned):
        return self.dir


@pytest.fixture
def lease_policy():
    policy = LocalResourcePolicy(
        HeavyModelLease(start_timers=False, release_memory=lambda: None),
        resource_probe=lambda path: ResourceSnapshot(
            16 * 2**30, 8 * 2**30, 8 * 2**30, 0, 32 * 2**30
        ),
    )
    configure_local_resources(policy)
    yield policy
    configure_local_resources(None)


@pytest.fixture
def vieneu(tmp_path, lease_policy):
    log: list[tuple] = []
    state = {"oom_on": None}

    def load(directory):
        return FakeEngine(log, oom_on=state["oom_on"])

    runtime = tts_vieneu.VieneuRuntime(
        models=FakeModels(tmp_path),
        load_engine=load,
        extra_installed=lambda: True,
        policy=lambda: lease_policy,
    )
    tts_vieneu.configure_vieneu_runtime(runtime)
    yield SimpleNamespace(
        log=log,
        state=state,
        runtime=runtime,
        synth=tts_vieneu.VieneuSynthesizer(_config()),
    )
    tts_vieneu.configure_vieneu_runtime(tts_vieneu.VieneuRuntime())


def _config(**options) -> ProviderConfig:
    return ProviderConfig(
        provider_id="vieneu",
        role="tts",
        adapter="vieneu_local",
        model=None,
        options=options,
        updated_at="2026-12-20T00:00:00.000Z",
    )


def _request(
    tmp_path: Path, text: str = LONG, *, seed_variant: int = 0, options: dict | None = None
) -> TTSRequest:
    data = ref_wav()
    path = tmp_path / "ref.wav"
    path.write_bytes(data)
    return TTSRequest(
        provider_id="vieneu",
        adapter="vieneu_local",
        model=None,
        options=options or {},
        voice_id="reference",
        text=text,
        seed_variant=seed_variant,
        reference=ReferenceVoice(path=str(path), sha256=sha256_bytes(data), transcript="Xin chào"),
    )


def test_vieneu_synthesizes_chunks_with_seed(tmp_path, vieneu):
    assert len(split_text(LONG, 256)) > 1
    audio = vieneu.synth.synthesize(
        _request(tmp_path, seed_variant=1, options={}), idempotency_key=None
    )
    chunks = [e for e in vieneu.log if e[0] == "chunk"]
    assert len(chunks) > 1 and audio.data
    assert {e[2]["seed"] for e in chunks} == {43}
    assert all(len(e[1]) <= 256 for e in chunks)


def test_vieneu_default_seed_variant_uses_base_seed(tmp_path, vieneu):
    vieneu.synth.synthesize(_request(tmp_path), idempotency_key=None)
    assert {e[2]["seed"] for e in vieneu.log if e[0] == "chunk"} == {42}


def test_vieneu_missing_model_is_the_spec_message(tmp_path, vieneu):
    vieneu.runtime.models.installed = False
    with pytest.raises(LocalModelMissing, match=MISSING):
        tts_vieneu.VieneuSynthesizer(_config()).synthesize(_request(tmp_path), idempotency_key=None)
    state = tts_vieneu.vieneu_availability(_config())
    assert state.available is False and state.reason == "LOCAL_MODEL_MISSING"
    assert state.detail == MISSING


def test_vieneu_rejects_speed_option():
    assert tts_vieneu.VIENEU_ADAPTER_SPEC.validate_options({"speed": "1"}) == {"speed": ["Unknown option"]}


def test_missing_runtime_is_model_missing_at_probe_and_synthesis(tmp_path, vieneu, monkeypatch):
    monkeypatch.setattr(tts_vieneu, "platform_supported", lambda: True)
    vieneu.runtime.extra_installed = lambda: False
    state = tts_vieneu.vieneu_availability(_config())
    assert not state.available and state.reason == "LOCAL_MODEL_MISSING"
    assert state.detail == MISSING
    with pytest.raises(LocalModelMissing, match=MISSING):
        vieneu.synth.synthesize(_request(tmp_path), idempotency_key=None)
    assert vieneu.log == []


def test_unsupported_platform_remains_provider_unavailable(vieneu, monkeypatch):
    monkeypatch.setattr(tts_vieneu, "platform_supported", lambda: False)
    state = tts_vieneu.vieneu_availability(_config())
    assert not state.available and state.reason == "LOCAL_PROVIDER_UNAVAILABLE"
    assert state.detail == "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows"
