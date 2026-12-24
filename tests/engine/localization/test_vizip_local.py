"""vizip_local with a fake engine: seeded chunk loop, missing model message, CPU recovery, seeding."""

from __future__ import annotations

import io
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.db.repositories.localization import list_provider_configs
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig
from frameflow.errors import (
    LocalModelMissing,
    LocalProviderUnavailable,
    ModelNotInstalled,
    TtsLocalOom,
)
from frameflow.jobs.handlers import CancelToken
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    ResourceSnapshot,
    configure_local_resources,
)
from frameflow.media.localization.provider_settings import seed_default_providers
from frameflow.media.models.catalog import VIZIP_MODEL_ID
from frameflow.media.tts_local.chunking import split_text
from frameflow.providers import tts_vizip
from frameflow.providers.base import ReferenceVoice, TTSRequest

LONG = " ".join(f"Câu thứ {i} " + "nội dung " * 6 + "." for i in range(8))
MISSING = "ViZipVoice is not installed. Open Models to install it"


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

    def infer_chunk(self, text, reference, *, speed, seed):
        self.log.append(("chunk", text, {"speed": speed, "seed": seed}))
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
        self.dir = tmp / "vizip-gen"
        self.dir.mkdir(exist_ok=True)
        self.installed = installed

    def state(self, model_id):
        return SimpleNamespace(status="installed" if self.installed else "not_installed")

    def pin(self, model_id):
        if not self.installed:
            raise ModelNotInstalled(model_id=model_id, status="not_installed")
        return SimpleNamespace(generation_rel_path="vizip/generations/g1")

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
def vizip(tmp_path, lease_policy):
    log: list[tuple] = []
    state = {"oom_on": None}

    def load(directory):
        return FakeEngine(log, oom_on=state["oom_on"])

    runtime = tts_vizip.VizipRuntime(
        models=FakeModels(tmp_path),
        load_engine=load,
        extra_installed=lambda: True,
        policy=lambda: lease_policy,
    )
    tts_vizip.configure_vizip_runtime(runtime)
    yield SimpleNamespace(
        log=log,
        state=state,
        runtime=runtime,
        synth=tts_vizip.VizipSynthesizer(_config()),
    )
    tts_vizip.configure_vizip_runtime(tts_vizip.VizipRuntime())


def _config(**options) -> ProviderConfig:
    return ProviderConfig(
        provider_id="vizip",
        role="tts",
        adapter="vizip_local",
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
        provider_id="vizip",
        adapter="vizip_local",
        model=None,
        options=options or {},
        voice_id="reference",
        text=text,
        seed_variant=seed_variant,
        reference=ReferenceVoice(path=str(path), sha256=sha256_bytes(data), transcript="Xin chào"),
    )


def test_vizip_synthesizes_chunks_with_seed(tmp_path, vizip):
    assert len(split_text(LONG, 200)) > 1
    audio = vizip.synth.synthesize(
        _request(tmp_path, seed_variant=1, options={"speed": "1.2"}), idempotency_key=None
    )
    chunks = [e for e in vizip.log if e[0] == "chunk"]
    assert len(chunks) > 1 and audio.data
    assert {e[2]["seed"] for e in chunks} == {667}
    assert {e[2]["speed"] for e in chunks} == {1.2}
    assert all(len(e[1]) <= 200 for e in chunks)


def test_vizip_default_seed_variant_uses_base_seed(tmp_path, vizip):
    vizip.synth.synthesize(_request(tmp_path), idempotency_key=None)
    assert {e[2]["seed"] for e in vizip.log if e[0] == "chunk"} == {666}


def test_vizip_missing_model_is_the_spec_message(tmp_path, vizip):
    vizip.runtime.models.installed = False
    with pytest.raises(LocalModelMissing, match=MISSING):
        tts_vizip.VizipSynthesizer(_config()).synthesize(_request(tmp_path), idempotency_key=None)
    state = tts_vizip.vizip_availability(_config())
    assert state.available is False and state.reason == "LOCAL_MODEL_MISSING"
    assert state.detail == MISSING


def test_vizip_missing_extra_reports_the_extra_hint(tmp_path, vizip):
    vizip.runtime.extra_installed = lambda: False
    state = tts_vizip.vizip_availability(_config())
    assert state.reason == "LOCAL_PROVIDER_UNAVAILABLE"
    assert state.detail == "ViZipVoice libraries are still installing. Try again shortly"
    with pytest.raises(LocalProviderUnavailable):
        tts_vizip.VizipSynthesizer(_config()).synthesize(_request(tmp_path), idempotency_key=None)


def test_vizip_availability_is_cheap_and_never_imports_torch(tmp_path, vizip):
    before = "torch" in sys.modules
    assert tts_vizip.vizip_availability(_config()).available is True
    assert ("torch" in sys.modules) == before


def test_vizip_speed_option_is_validated():
    spec = tts_vizip.VIZIP_ADAPTER_SPEC
    assert spec.validate_options({"speed": "1.0"}) == {}
    assert spec.validate_options({"speed": "fast"})["speed"]
    assert spec.validate_options({"speed": "9"})["speed"]


def test_vizip_metal_oom_recovers_on_cpu(tmp_path, vizip, lease_policy):
    from frameflow.media.local_resources import job_resource_scope

    original_load = vizip.runtime.load_engine
    vizip.state["oom_on"] = 2

    def load_metal(directory):
        engine = original_load(directory)
        engine.device = "mps"
        return engine

    cpu = FakeEngine(vizip.log)
    vizip.runtime.load_engine = load_metal
    vizip.runtime.load_cpu_engine = lambda _: cpu
    text = " ".join(f"Câu thứ {i} " + "nội dung " * 12 + "." for i in range(12))
    chunks = split_text(text, 200)
    assert len(chunks) > 2
    ctx = SimpleNamespace(
        job=SimpleNamespace(kind="tts"),
        project_root=tmp_path,
        cancel=CancelToken(),
        progress=lambda *_: None,
    )
    with job_resource_scope(ctx):
        audio = tts_vizip.VizipSynthesizer(_config()).synthesize(
            _request(tmp_path, text), idempotency_key=None
        )
    assert audio.data and cpu.closed
    assert [e[1] for e in vizip.log if e[0] == "chunk"] == [chunks[0], chunks[1], *chunks[1:]]


def test_vizip_oom_without_recovery_scope_reports_metal(tmp_path, vizip):
    vizip.state["oom_on"] = 1
    with pytest.raises(TtsLocalOom, match="Metal|memory"):
        vizip.synth.synthesize(_request(tmp_path), idempotency_key=None)


def test_default_providers_include_the_existing_engines(app_db):
    seed_default_providers(app_db)
    adapters = {c.provider_id: c.adapter for c in list_provider_configs(app_db.connection())}
    assert adapters["f5"] == "f5_local" and adapters["vizip"] == "vizip_local"
    vizip_row = next(
        c for c in list_provider_configs(app_db.connection()) if c.provider_id == "vizip"
    )
    assert vizip_row.role == "tts" and vizip_row.model == VIZIP_MODEL_ID
