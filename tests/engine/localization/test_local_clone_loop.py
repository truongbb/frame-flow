"""The shared local-clone synthesis loop, driven by a recipe other than F5's."""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.localization import ProviderConfig
from frameflow.errors import ErrorCode, LocalModelMissing, LocalProviderUnavailable
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    ResourceSnapshot,
)
from frameflow.providers.base import ReferenceVoice, TTSRequest
from frameflow.providers.tts_local_clone import (
    CloneRecipe,
    LocalCloneSynthesizer,
    clone_availability,
)

from localization.test_f5_local import FakeModels, ref_wav


class KwargsEngine:
    def __init__(self, log: list[tuple]):
        self.device = "cpu"
        self.log = log

    def load_reference(self, path, transcript):
        self.log.append(("ref", Path(path).name, transcript))
        return transcript

    def infer_chunk(self, text, reference, **kwargs):
        self.log.append(("chunk", text, kwargs))
        return [0.0] * 10

    def encode(self, parts):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\0\0" * sum(len(p) for p in parts))
        return buf.getvalue()


@dataclass
class FakeRuntime:
    models: object
    policy_obj: LocalResourcePolicy
    installed: bool = True
    log: list[tuple] = field(default_factory=list)

    def load_engine(self, directory: Path) -> KwargsEngine:
        self.log.append(("load", directory))
        return KwargsEngine(self.log)

    def load_cpu_engine(self, directory: Path) -> KwargsEngine:
        self.log.append(("load_cpu", directory))
        return KwargsEngine(self.log)

    def extra_installed(self) -> bool:
        return self.installed

    def policy(self) -> LocalResourcePolicy:
        return self.policy_obj


@pytest.fixture
def fake_runtime(tmp_path):
    policy = LocalResourcePolicy(
        HeavyModelLease(start_timers=False, release_memory=lambda: None),
        resource_probe=lambda path: ResourceSnapshot(
            16 * 2**30, 8 * 2**30, 8 * 2**30, 0, 32 * 2**30
        ),
    )
    return FakeRuntime(models=FakeModels(tmp_path), policy_obj=policy)


cfg = ProviderConfig(
    provider_id="x",
    role="tts",
    adapter="f5_local",
    model=None,
    options={},
    updated_at="2026-12-20T00:00:00.000Z",
)


def req(tmp_path: Path, *, text: str, seed_variant: int = 0) -> TTSRequest:
    data = ref_wav()
    path = tmp_path / "ref.wav"
    path.write_bytes(data)
    return TTSRequest(
        provider_id="x",
        adapter="f5_local",
        model=None,
        options={},
        voice_id="reference",
        text=text,
        reference=ReferenceVoice(path=str(path), sha256=sha256_bytes(data), transcript="Xin chào"),
        seed_variant=seed_variant,
    )


def seed_recipe() -> CloneRecipe:
    return CloneRecipe("x", "m", "hint", "extra", 10, lambda r: {"seed": 7 + r.seed_variant})


def test_loop_forwards_recipe_kwargs_and_chunk_limit(tmp_path, fake_runtime):
    recipe = seed_recipe()
    LocalCloneSynthesizer(cfg, recipe, fake_runtime).synthesize(
        req(tmp_path, text="một hai ba bốn năm sáu", seed_variant=2), idempotency_key=None
    )
    chunks = [e for e in fake_runtime.log if e[0] == "chunk"]
    assert len(chunks) > 1
    assert all(len(e[1]) <= 10 and e[2] == {"seed": 9} for e in chunks)
    assert " ".join(e[1] for e in chunks) == "một hai ba bốn năm sáu"


def test_loop_uses_recipe_lease_prefix_and_default_model(tmp_path, fake_runtime):
    synth = LocalCloneSynthesizer(cfg, seed_recipe(), fake_runtime)
    synth.synthesize(req(tmp_path, text="một hai"), idempotency_key=None)
    assert fake_runtime.policy_obj.lease.resident == "x:m:f5/generations/g1"


def test_loop_reports_recipe_hints(tmp_path, fake_runtime):
    fake_runtime.models.installed = False
    with pytest.raises(LocalModelMissing, match="hint"):
        LocalCloneSynthesizer(cfg, seed_recipe(), fake_runtime).synthesize(
            req(tmp_path, text="một"), idempotency_key=None
        )
    fake_runtime.installed = False
    with pytest.raises(LocalProviderUnavailable, match="extra"):
        LocalCloneSynthesizer(cfg, seed_recipe(), fake_runtime).synthesize(
            req(tmp_path, text="một"), idempotency_key=None
        )


def test_clone_availability_uses_recipe_hints(fake_runtime):
    assert clone_availability(cfg, fake_runtime, seed_recipe()).available is True
    fake_runtime.models.installed = False
    state = clone_availability(cfg, fake_runtime, seed_recipe())
    assert (state.available, state.reason, state.detail) == (
        False,
        ErrorCode.LOCAL_MODEL_MISSING,
        "hint",
    )
    fake_runtime.installed = False
    state = clone_availability(cfg, fake_runtime, seed_recipe())
    assert (state.reason, state.detail) == (ErrorCode.LOCAL_PROVIDER_UNAVAILABLE, "extra")
