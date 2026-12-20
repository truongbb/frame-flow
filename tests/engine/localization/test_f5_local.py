"""f5_local with a fake engine: chunk loop, cancellation, OOM, identity, memory policy."""

from __future__ import annotations

import io
import os
import sys
import wave
from pathlib import Path

import pytest
from frameflow.db.repositories.artifacts import insert_artifact
from frameflow.db.repositories.localization import get_localization_run, replace_provider_configs
from frameflow.db.repositories.sources import get_source_video, set_localization_settings
from frameflow.domain.artifact import Artifact
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.preset import FittingOptions, VoiceSettings
from frameflow.domain.types import new_id
from frameflow.errors import (
    ArtifactMissing,
    AssetInvalid,
    LocalModelMissing,
    LocalProviderUnavailable,
    ModelNotInstalled,
    TtsLocalFailed,
    TtsLocalOom,
)
from frameflow.jobs.handlers import CancelToken, JobCancelled
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    ResourceSnapshot,
    configure_local_resources,
)
from frameflow.media.localization.fitting import raw_tts_key
from frameflow.media.localization.voice_deps import check_voice_dependencies
from frameflow.media.models import catalog
from frameflow.media.tts_local import identity
from frameflow.media.tts_local.chunking import split_text
from frameflow.providers import translation_ollama as ollama
from frameflow.providers import tts_f5
from frameflow.providers.base import ReferenceVoice, TTSRequest

from localization.conftest import LLM, TTS
from localization.helpers import new_tts_job, provider_rows, set_translations
from localization.ollama_fake import FakeOllama


def ref_wav(seconds: float = 3.0, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((1000).to_bytes(2, "little", signed=True) * int(seconds * rate))
    return buf.getvalue()


class FakeEngine:
    def __init__(self, log, *, oom_on: int | None = None, cancel_after: CancelToken | None = None):
        self.device = "cpu"
        self.log = log
        self.oom_on = oom_on
        self.cancel_after = cancel_after
        self.closed = False

    def load_reference(self, path, transcript):
        self.log.append(("ref", Path(path).name, transcript))
        return transcript

    def infer_chunk(self, text, reference, *, speed):
        self.log.append(("chunk", text, speed))
        n = sum(1 for e in self.log if e[0] == "chunk")
        if self.oom_on == n:
            raise RuntimeError("MPS backend out of memory (fake)")
        if self.cancel_after is not None:
            self.cancel_after.cancel()
        # 200 ms per word (encoded at the canonical 48 kHz: FakeAudioOps does not resample).
        return [0.5] * (9600 * max(1, len(text.split())))

    def encode(self, parts):
        frames = b"".join(
            int(v * 32767).to_bytes(2, "little", signed=True) for p in parts for v in p
        )
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(frames)
        return buf.getvalue()

    def close(self):
        self.closed = True


class FakeModels:
    def __init__(self, tmp: Path, *, installed: bool = True):
        self.dir = tmp / "f5-gen"
        self.dir.mkdir(exist_ok=True)
        self.installed = installed
        self.pins = 0

    def state(self, model_id):
        from types import SimpleNamespace

        return SimpleNamespace(status="installed" if self.installed else "not_installed")

    def pin(self, model_id):
        from types import SimpleNamespace

        if not self.installed:
            raise ModelNotInstalled(model_id=model_id, status="not_installed")
        self.pins += 1
        return SimpleNamespace(generation_rel_path="f5/generations/g1")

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
def f5(tmp_path, lease_policy):
    log: list[tuple] = []
    loads: list[Path] = []
    state = {"engine": None, "oom_on": None, "cancel_after": None}

    def load(directory):
        loads.append(directory)
        engine = FakeEngine(log, oom_on=state["oom_on"], cancel_after=state["cancel_after"])
        state["engine"] = engine
        return engine

    runtime = tts_f5.F5Runtime(
        models=FakeModels(tmp_path),
        load_engine=load,
        extra_installed=lambda: True,
        policy=lambda: lease_policy,
    )
    tts_f5.configure_f5_runtime(runtime)
    yield type("F5", (), {"log": log, "loads": loads, "state": state, "runtime": runtime})
    tts_f5.configure_f5_runtime(tts_f5.F5Runtime())


def _config(**options) -> ProviderConfig:
    return ProviderConfig(
        provider_id="f5",
        role="tts",
        adapter="f5_local",
        model=None,
        options=options,
        updated_at="2026-12-13T00:00:00.000Z",
    )


def _request(
    tmp_path: Path, text: str, *, data: bytes | None = None, options: dict | None = None
) -> TTSRequest:
    data = data or ref_wav()
    path = tmp_path / "ref.wav"
    path.write_bytes(data)
    return TTSRequest(
        provider_id="f5",
        adapter="f5_local",
        model=None,
        options=options or {},
        voice_id="reference",
        text=text,
        reference=ReferenceVoice(path=str(path), sha256=sha256_bytes(data), transcript="Xin chào"),
    )


# --- chunking ---------------------------------------------------------------------------------


def test_split_text_prefers_punctuation_then_whitespace_then_hard_split():
    assert split_text("  Một câu.   Hai câu! ") == ["Một câu. Hai câu!"]
    long_clause = "Một, " + "a" * 118
    assert split_text(long_clause) == ["Một,", "a" * 118]
    words = " ".join(["từ"] * 70)  # 209 characters, no punctuation
    chunks = split_text(words)
    assert all(len(c) <= 120 for c in chunks) and " ".join(chunks) == words
    assert split_text("x" * 250) == ["x" * 120, "x" * 120, "x" * 10]
    sentences = ". ".join([f"Câu số {i} dài vừa phải" for i in range(12)]) + "."
    chunks = split_text(sentences)
    assert all(len(c) <= 120 for c in chunks) and len(chunks) > 1
    assert split_text("   ") == []


# --- adapter ----------------------------------------------------------------------------------


def test_synthesis_runs_chunks_sequentially_with_cancel_checks(tmp_path, f5):
    synth = tts_f5.F5Synthesizer(_config(speed="0.8"))
    text = " ".join(["từ"] * 70)
    cancel = CancelToken()
    audio = synth.synthesize(
        _request(tmp_path, text, options={"speed": "0.8"}), idempotency_key=None, cancel=cancel
    )
    chunks = [e for e in f5.log if e[0] == "chunk"]
    assert len(chunks) == 2 and {e[2] for e in chunks} == {0.8}
    assert f5.log[0] == ("ref", "ref.wav", "Xin chào")
    assert audio.container == "wav" and audio.body_sha256 == sha256_bytes(audio.data)
    assert synth.billing_units(_request(tmp_path, "x")) == 0.0
    # The engine stays resident: a second call reuses it.
    synth.synthesize(_request(tmp_path, "Một."), idempotency_key=None)
    assert len(f5.loads) == 1 and f5.runtime.models.pins == 1


def test_synthesis_without_speed_uses_vietnamese_checkpoint_rate(tmp_path, f5):
    synth = tts_f5.F5Synthesizer(_config())
    synth.synthesize(_request(tmp_path, "Xin chào bạn."), idempotency_key=None)
    assert [event[2] for event in f5.log if event[0] == "chunk"] == [0.65]


def test_default_speed_change_does_not_reuse_slow_audio_cache(monkeypatch):
    voice = _voice()
    monkeypatch.setattr(identity, "DEFAULT_SPEED", 0.65)
    old_default_key = raw_tts_key(text="Xin chào", config=_config(), voice=voice)
    explicit_slow_key = raw_tts_key(text="Xin chào", config=_config(speed="0.65"), voice=voice)
    monkeypatch.setattr(identity, "DEFAULT_SPEED", 1.0)
    assert raw_tts_key(text="Xin chào", config=_config(), voice=voice) != old_default_key
    assert (
        raw_tts_key(text="Xin chào", config=_config(speed="0.65"), voice=voice) == explicit_slow_key
    )


def test_cancel_between_chunks_stops_after_the_running_chunk(tmp_path, f5):
    cancel = CancelToken()
    f5.state["cancel_after"] = cancel
    synth = tts_f5.F5Synthesizer(_config())
    with pytest.raises(JobCancelled):
        synth.synthesize(
            _request(tmp_path, " ".join(["từ"] * 70)), idempotency_key=None, cancel=cancel
        )
    assert len([e for e in f5.log if e[0] == "chunk"]) == 1


def test_out_of_memory_releases_the_lease_and_is_user_actionable(tmp_path, f5, lease_policy):
    f5.state["oom_on"] = 1
    synth = tts_f5.F5Synthesizer(_config())
    with pytest.raises(TtsLocalOom, match="Metal.*generating voice"):
        synth.synthesize(_request(tmp_path, "Một."), idempotency_key=None)
    assert lease_policy.lease.resident is None and f5.state["engine"].closed


def test_model_load_oom_reports_metal_loading_stage_without_native_exception(
    tmp_path, f5, lease_policy
):
    def out_of_memory(_):
        raise RuntimeError("MPS backend out of memory: private native details")

    f5.runtime.load_engine = out_of_memory
    with pytest.raises(TtsLocalOom, match="Metal.*loading the voice model") as error:
        tts_f5.F5Synthesizer(_config()).synthesize(_request(tmp_path, "Một."), idempotency_key=None)
    assert "private native details" not in str(error.value)
    assert lease_policy.lease.resident is None


def test_metal_oom_recovers_on_cpu_without_regenerating_finished_chunks(tmp_path, f5, lease_policy):
    from types import SimpleNamespace

    from frameflow.media.local_resources import job_resource_scope

    original_load = f5.runtime.load_engine
    f5.state["oom_on"] = 2

    def load_metal(directory):
        engine = original_load(directory)
        engine.device = "mps"
        return engine

    cpu = FakeEngine(f5.log)
    f5.runtime.load_engine = load_metal
    f5.runtime.load_cpu_engine = lambda _: cpu
    text = " ".join(f"Câu thứ {i} " + "nội dung " * 6 + "." for i in range(6))
    chunks = split_text(text)
    ctx = SimpleNamespace(
        job=SimpleNamespace(kind="tts"),
        project_root=tmp_path,
        cancel=CancelToken(),
        progress=lambda *_: None,
    )
    with job_resource_scope(ctx):
        audio = tts_f5.F5Synthesizer(_config()).synthesize(
            _request(tmp_path, text), idempotency_key=None
        )
    assert audio.data and cpu.closed
    assert [event[1] for event in f5.log if event[0] == "chunk"] == [
        chunks[0],
        chunks[1],
        *chunks[1:],
    ]


def test_critical_memory_pressure_refuses_f5_before_model_load(tmp_path, f5, lease_policy):
    from types import SimpleNamespace

    lease_policy.resource_probe = lambda path: SimpleNamespace(
        available_memory_bytes=512 * 2**20,
        total_memory_bytes=16 * 2**30,
        swap_total_bytes=8 * 2**30,
        swap_used_bytes=7.5 * 2**30,
        free_disk_bytes=32 * 2**30,
        memory_pressure="critical",
        dynamic_swap=True,
    )
    with pytest.raises(TtsLocalOom, match="memory"):
        tts_f5.F5Synthesizer(_config()).synthesize(_request(tmp_path, "Một."), idempotency_key=None)
    assert f5.loads == [] and f5.log == []


def test_memory_pressure_between_chunks_stops_and_releases_resident_engine(
    tmp_path, f5, lease_policy
):
    healthy = ResourceSnapshot(16 * 2**30, 8 * 2**30, 8 * 2**30, 0, 32 * 2**30)
    pressure = ResourceSnapshot(
        16 * 2**30, 2**30, 8 * 2**30, 0, 32 * 2**30, memory_pressure="critical"
    )
    lease_policy.resource_probe = lambda _: (
        pressure if any(e[0] == "chunk" for e in f5.log) else healthy
    )
    with pytest.raises(TtsLocalOom):
        tts_f5.F5Synthesizer(_config()).synthesize(
            _request(tmp_path, " ".join(["từ"] * 70)), idempotency_key=None
        )
    assert len([e for e in f5.log if e[0] == "chunk"]) == 1
    assert lease_policy.lease.resident is None and f5.state["engine"].closed


def test_other_engine_failures_are_tts_local_failed(tmp_path, f5, caplog):
    def broken(directory):
        raise ValueError("boom")

    f5.runtime.load_engine = broken
    with pytest.raises(TtsLocalFailed, match=r"loading the voice model \(ValueError\)"):
        tts_f5.F5Synthesizer(_config()).synthesize(_request(tmp_path, "Một."), idempotency_key=None)
    assert any(record.exc_info is not None for record in caplog.records)


def test_f5_refuses_reference_over_15s_before_inference(tmp_path, f5):
    synth = tts_f5.F5Synthesizer(_config())
    request = _request(tmp_path, "Một.", data=ref_wav(16.0))
    with pytest.raises(AssetInvalid, match="3 to 15 seconds"):
        synth.synthesize(request, idempotency_key=None)
    assert not [e for e in f5.log if e[0] in ("ref", "chunk")]


def test_f5_refuses_reference_under_3s_before_inference(tmp_path, f5):
    request = _request(tmp_path, "Một.", data=ref_wav(2.0))
    with pytest.raises(AssetInvalid):
        tts_f5.F5Synthesizer(_config()).synthesize(request, idempotency_key=None)
    assert not [e for e in f5.log if e[0] in ("ref", "chunk")]


def test_f5_accepts_reference_at_the_15s_limit(tmp_path, f5):
    request = _request(tmp_path, "Một.", data=ref_wav(15.0))
    tts_f5.F5Synthesizer(_config()).synthesize(request, idempotency_key=None)
    assert any(e[0] == "chunk" for e in f5.log)


def test_missing_model_extra_or_reference(tmp_path, f5):
    synth = tts_f5.F5Synthesizer(_config())
    request = _request(tmp_path, "Một.")
    with pytest.raises(ArtifactMissing):
        synth.synthesize(
            request.model_copy(
                update={"reference": request.reference.model_copy(update={"sha256": "0" * 64})}
            ),
            idempotency_key=None,
        )
    with pytest.raises(TtsLocalFailed):
        synth.synthesize(request.model_copy(update={"reference": None}), idempotency_key=None)
    f5.runtime.models.installed = False
    with pytest.raises(LocalModelMissing):
        tts_f5.F5Synthesizer(_config()).synthesize(request, idempotency_key=None)
    f5.runtime.extra_installed = lambda: False
    with pytest.raises(LocalProviderUnavailable):
        tts_f5.F5Synthesizer(_config()).synthesize(request, idempotency_key=None)


def test_availability_is_cheap_and_never_imports_torch(tmp_path, f5):
    before = "torch" in sys.modules
    assert tts_f5.f5_availability(_config()).available is True
    f5.runtime.models.installed = False
    state = tts_f5.f5_availability(_config())
    assert state.available is False and state.reason == "LOCAL_MODEL_MISSING"
    f5.runtime.extra_installed = lambda: False
    state = tts_f5.f5_availability(_config())
    assert state.reason == "LOCAL_PROVIDER_UNAVAILABLE"
    assert ("torch" in sys.modules) == before


def test_speed_option_is_validated():
    assert tts_f5.F5_ADAPTER_SPEC.validate_options({"speed": "0.65"}) == {}
    assert tts_f5.F5_ADAPTER_SPEC.validate_options({"speed": "fast"})["speed"]
    assert tts_f5.F5_ADAPTER_SPEC.validate_options({"speed": "9"})["speed"]


# --- catalog and identity -----------------------------------------------------------------------


def test_catalog_entry_matches_the_evidence():
    spec = identity.f5_catalog_spec(None)
    assert spec is not None and spec.area == "tts" and spec.backend == "f5-tts"
    files = {f.rel_path: (f.url, f.sha256, f.size_bytes) for f in spec.files}
    rev = "57ebac495a15cbbe7f8eff2f7e42df5320995105"
    assert files["model_last.pt"][1:] == (
        "b57eccca05a7b9e31d672efd6796de842208574e1fef8e068794428dd9771371",
        1348597231,
    )
    assert files["vocab.txt"][0].endswith(f"{rev}/config.json")
    assert files["vocab.txt"][1:] == (
        "031ab4b5cab593dfba597551159b7d6594f2cb6acf2fabf5897d56c3e695d2ea",
        11337,
    )
    assert files["vocos/pytorch_model.bin"][1:] == (
        "97ec976ad1fd67a33ab2682d29c0ac7df85234fae875aefcc5fb215681a91b2a",
        54365991,
    )
    assert files["vocos/config.yaml"][1:] == (
        "da9033922f969a47f0c160010226919e59f27761fd5066f3828d46de6650b0fc",
        461,
    )
    assert "0feb3fdd929bcd6649e0e7c5a688cf7dd012ef21" in files["vocos/config.yaml"][0]
    assert "NC" in spec.license


def _voice(**update) -> VoiceSettings:
    return VoiceSettings(
        provider="f5",
        reference_artifact_id=new_id(),
        reference_sha256="a" * 64,
        reference_text="Xin chào",
    ).model_copy(update=update)


def test_identity_is_content_based_and_static(monkeypatch):
    config = _config()
    voice = _voice()
    key = raw_tts_key(text="Một", config=config, voice=voice)
    # The artifact copy (a new project artifact ID) does not change the identity...
    assert raw_tts_key(text="Một", config=config, voice=_voice()) == key
    # ...but the reference audio, transcript, options or catalog content do.
    assert (
        raw_tts_key(
            text="Một", config=config, voice=voice.model_copy(update={"reference_sha256": "b" * 64})
        )
        != key
    )
    assert (
        raw_tts_key(
            text="Một", config=config, voice=voice.model_copy(update={"reference_text": "Chào"})
        )
        != key
    )
    assert raw_tts_key(text="Một", config=_config(speed="0.8"), voice=voice) != key
    # An explicit default rate has the same synthesis identity as the implicit rate.
    ident = identity.synthesis_identity(_config(speed=str(identity.DEFAULT_SPEED)), voice)
    assert ident == identity.synthesis_identity(config, voice)
    spec = identity.f5_catalog_spec(None)
    bumped = tuple(
        s if s is not spec else catalog.ModelSpec(**{**s.__dict__, "version": "next"})
        for s in catalog.MODEL_CATALOG
    )
    monkeypatch.setattr(identity, "MODEL_CATALOG", bumped)
    assert raw_tts_key(text="Một", config=config, voice=voice) != key


def test_paid_raw_keys_are_unchanged():
    from frameflow.domain.hashing import sha256_json

    config = ProviderConfig(
        provider_id="azure",
        role="tts",
        adapter="azure_tts",
        model=None,
        options={"region": "x"},
        updated_at="2026-12-13T00:00:00.000Z",
    )
    voice = VoiceSettings(provider="azure", voice_id="vi-VN-HoaiMyNeural")
    assert raw_tts_key(text="a", config=config, voice=voice) == sha256_json(
        {
            "text": "a",
            "provider_id": "azure",
            "adapter": "azure_tts",
            "model": None,
            "options": {"region": "x"},
            "voice_id": "vi-VN-HoaiMyNeural",
            "format": "wav_s16le_48000_mono_v1",
        }
    )


# --- handler end to end -------------------------------------------------------------------------


@pytest.fixture
def f5_source(app_db, localized_source, localization_runtime, project, project_root, f5):
    localization_runtime.registry.register(tts_f5.F5_ADAPTER_SPEC)

    def make(cues, *, fitting=None, reference_text="Xin chào"):
        src, segs = localized_source(cues, fitting=fitting)
        data = ref_wav()
        rel = f"assets/{new_id()}.wav"
        (project_root / "assets").mkdir(exist_ok=True)
        (project_root / rel).write_bytes(data)
        with app_db.transaction() as tx:
            art = insert_artifact(
                tx,
                Artifact(
                    id=new_id(),
                    project_id=project.id,
                    source_video_id=None,
                    kind="voice_reference",
                    path=rel,
                    sha256=sha256_bytes(data),
                    size_bytes=len(data),
                    producer_step="preset_freeze",
                    producer_config_hash="0" * 64,
                    created_at=tx.now_iso,
                ),
            )
            current = get_source_video(tx.conn, src.id).localization_settings
            voice = VoiceSettings(
                provider=TTS,
                voice_id="reference",
                reference_artifact_id=art.id,
                reference_sha256=art.sha256,
                reference_text=reference_text,
            )
            set_localization_settings(tx, src.id, current.model_copy(update={"voice": voice}))
            configs = [
                ProviderConfig(
                    provider_id=TTS,
                    role="tts",
                    adapter="f5_local",
                    model=None,
                    updated_at=tx.now_iso,
                )
            ]
            replace_provider_configs(tx, configs)
        return src, segs

    return make


@pytest.mark.parametrize(
    "reference_text",
    ["Xin chào", "Mình tin chắc là đến chín mươi phần trăm anh em đều thích ăn món đậu nưa"],
)
def test_tts_job_synthesizes_from_the_frozen_project_reference(
    app_db, f5_source, run_job, f5, reference_text
):
    src, segs = f5_source([(0, 3000, "一")], reference_text=reference_text)
    set_translations(app_db, segs, ["Xin chao ban"])
    job = new_tts_job(app_db, src, None)
    outcome = run_job(job.id)
    assert outcome.state == "completed", outcome
    assert provider_rows(app_db) == []
    assert [e[0] for e in f5.log] == ["ref", "chunk"]
    report = check_voice_dependencies(app_db.connection(), src.id)
    assert report.ready
    frozen = get_localization_run(app_db.connection(), job.id)
    settings = get_source_video(app_db.connection(), src.id).localization_settings
    assert frozen["synthesis_identity"]["reference_sha256"] == settings.voice.reference_sha256
    # Refit-only (segment_ids=[]) needs neither the engine nor the reference audio.
    f5.runtime.models.installed = False
    f5.runtime.extra_installed = lambda: False
    loads = len(f5.loads)
    assert run_job(new_tts_job(app_db, src, []).id).state == "completed"
    assert len(f5.loads) == loads
    assert check_voice_dependencies(app_db.connection(), src.id).ready


def test_missing_frozen_reference_fails_without_synthesis(
    app_db, f5_source, run_job, f5, project_root
):
    src, segs = f5_source([(0, 3000, "一")])
    set_translations(app_db, segs, ["Xin chao"])
    for wav in (project_root / "assets").glob("*.wav"):
        wav.unlink()
    with pytest.raises(Exception) as info:
        run_job(new_tts_job(app_db, src, None).id)
    assert getattr(info.value, "code", None) in ("ARTIFACT_MISSING", "PATH_OUTSIDE_PROJECT")
    assert f5.loads == []


def test_shortening_inside_a_tts_job_moves_memory_f5_ollama_f5(
    app_db, f5_source, run_job, f5, lease_policy, localization_runtime
):
    """R2-6: F5 -> Ollama (F5 released) -> F5 (Ollama unloaded before the reload)."""
    fake = FakeOllama(models={"m1:latest": "d" * 64}).start()
    try:
        lease_policy.ollama_unload = ollama.OllamaDaemon(fake.url).unload_all
        localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
        src, segs = f5_source(
            [(1000, 2000, "一"), (2300, 4000, "二")], fitting=FittingOptions(auto_shorten=True)
        )
        with app_db.transaction() as tx:
            replace_provider_configs(
                tx,
                [
                    ProviderConfig(
                        provider_id=TTS,
                        role="tts",
                        adapter="f5_local",
                        model=None,
                        updated_at=tx.now_iso,
                    ),
                    ProviderConfig(
                        provider_id=LLM,
                        role="translation",
                        adapter="ollama_local",
                        model="m1",
                        options={"base_url": fake.url},
                        updated_at=tx.now_iso,
                    ),
                ],
            )
        set_translations(app_db, segs, ["a b c d e f g h i j", "k"])
        job = new_tts_job(app_db, src, None)
        outcome = run_job(job.id)
        assert outcome.state == "completed", outcome
        assert len(fake.chats()) == 1 and fake.chats()[0]["model"] == f"frameflow-{job.id}"
        # Loaded for the long line, released for Ollama, reloaded for the shortened line.
        assert len(f5.loads) == 2
        unloads = [b for m, p, b in fake.requests if p == "/api/generate"]
        # Release once before F5 reload, then explicitly unload at job cleanup.
        assert unloads == [{"model": f"frameflow-{job.id}", "keep_alive": 0}] * 2
        assert f"frameflow-{job.id}:latest" not in fake.models
        assert provider_rows(app_db) == []
    finally:
        fake.stop()


def test_multiple_overflows_batch_model_switches(
    app_db, f5_source, run_job, f5, lease_policy, localization_runtime
):
    """R2-6: F5 -> Ollama (F5 released) -> F5 (Ollama unloaded before the reload)."""
    fake = FakeOllama(models={"m1:latest": "d" * 64}).start()
    chunk_counts = []
    fake.on_chat = lambda body: chunk_counts.append(sum(e[0] == "chunk" for e in f5.log))
    try:
        lease_policy.ollama_unload = ollama.OllamaDaemon(fake.url).unload_all
        localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
        src, segs = f5_source(
            [(1000, 2000, "一"), (2300, 3300, "二")],
            fitting=FittingOptions(auto_shorten=True, allow_gap_borrow=False),
        )
        with app_db.transaction() as tx:
            replace_provider_configs(
                tx,
                [
                    ProviderConfig(
                        provider_id=TTS,
                        role="tts",
                        adapter="f5_local",
                        model=None,
                        updated_at=tx.now_iso,
                    ),
                    ProviderConfig(
                        provider_id=LLM,
                        role="translation",
                        adapter="ollama_local",
                        model="m1",
                        options={"base_url": fake.url},
                        updated_at=tx.now_iso,
                    ),
                ],
            )
        set_translations(app_db, segs, ["a b c d e f g h i j", "k l m n o p q r s t"])
        job = new_tts_job(app_db, src, None)
        outcome = run_job(job.id)
        assert outcome.state == "completed", outcome
        assert len(fake.chats()) == 2 and fake.chats()[0]["model"] == f"frameflow-{job.id}"
        # Loaded for the long line, released for Ollama, reloaded for the shortened line.
        assert chunk_counts == [
            2,
            2,
        ]  # all original voices, then all shortening, then shortened voices
        assert len(f5.loads) == 2
        unloads = [b for m, p, b in fake.requests if p == "/api/generate"]
        # Release once before F5 reload, then explicitly unload at job cleanup.
        assert unloads == [{"model": f"frameflow-{job.id}", "keep_alive": 0}] * 2
        assert f"frameflow-{job.id}:latest" not in fake.models
        assert provider_rows(app_db) == []
    finally:
        fake.stop()


def test_alternating_translate_and_tts_jobs_share_memory(lease_policy):
    lease = lease_policy.lease
    loads = []
    for _ in range(2):
        with lease.use("f5", lambda: loads.append(1) or object()):
            pass
        lease_policy.before_ollama_call()
        assert lease.resident is None
    assert len(loads) == 2


def test_cancelled_mid_sequence_leaves_no_engine_in_use(lease_policy):
    lease = lease_policy.lease
    with pytest.raises(JobCancelled), lease.use("f5", object):
        raise JobCancelled()
    assert lease.release() is True and lease.resident is None


# --- opt-in real model --------------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("FRAMEFLOW_TEST_MODELS_DIR"), reason="set FRAMEFLOW_TEST_MODELS_DIR"
)
def test_real_f5_one_sentence_offline(tmp_path):  # pragma: no cover - opt-in
    from frameflow.media.tts_local.engine import F5Engine

    root = Path(os.environ["FRAMEFLOW_TEST_MODELS_DIR"])
    ref = Path(os.environ.get("FRAMEFLOW_TEST_F5_REFERENCE", root / "reference.wav"))
    transcript = (ref.with_suffix(".txt")).read_text(encoding="utf-8")
    engine = F5Engine.load(root)
    reference = engine.load_reference(ref, transcript)
    data = engine.encode([engine.infer_chunk("Bánh bao to vừa hấp xong.", reference, speed=0.65)])
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 24000 and w.getnframes() > 0


def test_voice_enqueue_needs_the_frozen_reference(
    api_client, project_headers, app_db, f5_source, localized_source, keystore
):
    src, segs = f5_source([(0, 3000, "一")])
    body = {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]}
    r = api_client.post(f"/sources/{src.id}/voice", json=body, headers=project_headers)
    assert r.status_code == 202, r.text  # keyless: empty keystore is fine
    bare, bare_segs = localized_source([(0, 3000, "二")])  # settings without a reference
    body = {"expected_editor_revision": bare.editor_revision, "segment_ids": [bare_segs[0].id]}
    r = api_client.post(f"/sources/{bare.id}/voice", json=body, headers=project_headers)
    assert r.status_code == 422
    assert "localization_settings.voice.reference_artifact_id" in r.json()["field_errors"]
    # Refit-only needs no reference.
    body["segment_ids"] = []
    r = api_client.post(f"/sources/{bare.id}/voice", json=body, headers=project_headers)
    assert r.status_code == 202, r.text
