"""Resource admission without torch imports, allocations or model inference."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from frameflow.errors import LocalProviderUnavailable, TtsLocalOom
from frameflow.media.local_resources import (
    GIB,
    HeavyModelLease,
    LocalResourcePolicy,
    ResourceSnapshot,
)
from frameflow.media.tts_local.engine import is_out_of_memory, limit_mps_memory

HEALTHY = ResourceSnapshot(16 * GIB, 8 * GIB, 8 * GIB, 0, 32 * GIB)


@pytest.mark.parametrize("available, expected_device", [(8 * GIB, "mps"), (3 * GIB, "cpu")])
def test_f5_loads_checkpoint_on_cpu_before_moving_model_to_metal(tmp_path, monkeypatch, available, expected_device):
    import importlib.resources
    import sys

    from frameflow.media.tts_local import engine

    calls = []

    class Model:
        def to(self, device):
            calls.append(("move", device))
            return self

        def eval(self):
            return self

        def load_state_dict(self, state):
            calls.append(("state", state))

    model = Model()

    def checkpoint(value, path, device, **kwargs):
        assert value is model
        calls.append(("checkpoint", device))
        return value

    utils = SimpleNamespace(
        n_mel_channels=100, n_fft=1024, hop_length=256, win_length=1024,
        target_sample_rate=24000, ode_method="euler", load_checkpoint=checkpoint,
        load_vocoder=lambda **kwargs: object(), infer_batch_process=object(),
    )
    torch = SimpleNamespace(
        float32="float32",
        cuda=SimpleNamespace(is_available=lambda: False),
        get_num_threads=lambda: 1,
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True)),
        load=lambda *args, **kwargs: {"ema_model_state_dict": {"ema_model.weight": "weights", "step": 1}},
        mps=SimpleNamespace(recommended_max_memory=lambda: 12 * GIB,
                            set_per_process_memory_fraction=lambda _: None),
    )
    modules = {
        "torch": torch,
        "f5_tts": SimpleNamespace(),
        "f5_tts.infer": SimpleNamespace(utils_infer=utils),
        "f5_tts.model": SimpleNamespace(CFM=lambda **kwargs: model, DiT=lambda **kwargs: object()),
        "f5_tts.model.utils": SimpleNamespace(get_tokenizer=lambda *_: ({}, 1)),
        "omegaconf": SimpleNamespace(OmegaConf=SimpleNamespace(
            load=lambda _: SimpleNamespace(model=SimpleNamespace(arch={})))),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(importlib.resources, "files", lambda _: tmp_path)
    monkeypatch.setattr(engine, "probe_system_resources", lambda _: replace(HEALTHY, available_memory_bytes=available))
    loaded = engine.F5Engine.load(tmp_path)
    assert loaded.device == expected_device
    assert calls == ([("checkpoint", "cpu"), ("move", "mps")] if expected_device == "mps"
                     else [("state", {"weight": "weights"}), ("move", "cpu")])


@pytest.mark.parametrize(
    ("snapshot", "message"),
    [
        (replace(HEALTHY, available_memory_bytes=GIB), "system memory"),
        (replace(HEALTHY, free_disk_bytes=GIB), "storage"),
        (replace(HEALTHY, swap_used_bytes=7 * GIB), "swap"),
    ],
)
def test_tts_refuses_critical_ram_disk_or_swap(snapshot, message):
    policy = LocalResourcePolicy(
        HeavyModelLease(start_timers=False), resource_probe=lambda _: snapshot
    )
    with pytest.raises(TtsLocalOom, match=message):
        policy.require_tts_capacity(Path.home(), loading=True)


def test_resource_probe_error_fails_closed():
    def unavailable(_):
        raise OSError("counter unavailable")

    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False), resource_probe=unavailable)
    with pytest.raises(TtsLocalOom, match="could not be checked"):
        policy.require_tts_capacity(Path.home(), loading=True)


def test_ollama_pressure_refuses_call_and_evicts_resident_f5_first():
    closed = []
    lease = HeavyModelLease(start_timers=False, release_memory=lambda: None)
    with lease.use("f5", object, close=lambda _: closed.append(True)):
        pass
    policy = LocalResourcePolicy(
        lease, resource_probe=lambda _: replace(HEALTHY, swap_used_bytes=7 * GIB)
    )
    called = []
    with pytest.raises(LocalProviderUnavailable, match="swap"), policy.ollama_scope():
        called.append(True)
    assert called == [] and closed == [True] and lease.resident is None
    # Refusal must release the exclusive token, allowing a later healthy retry.
    policy.resource_probe = lambda _: HEALTHY
    with policy.ollama_scope():
        called.append(True)
    assert called == [True]


@pytest.mark.parametrize(("available", "expected"), [(16 * GIB, 0.5), (5 * GIB, 0.25)])
def test_mps_allocator_budget_preserves_system_headroom(available, expected):
    limits = []
    torch = SimpleNamespace(
        mps=SimpleNamespace(
            recommended_max_memory=lambda: 12 * GIB,
            set_per_process_memory_fraction=limits.append,
        )
    )
    assert limit_mps_memory(torch, available) == expected
    assert limits == [expected] and 0 < limits[0] <= 0.5
    assert limits[0] * 12 * GIB <= available - 2 * GIB


def test_mps_never_sets_unlimited_budget_when_no_headroom():
    limits = []
    torch = SimpleNamespace(
        mps=SimpleNamespace(
            recommended_max_memory=lambda: 12 * GIB,
            set_per_process_memory_fraction=limits.append,
        )
    )
    with pytest.raises(TtsLocalOom):
        limit_mps_memory(torch, 2 * GIB)
    assert limits == []


def test_python_memory_error_is_also_an_oom():
    assert is_out_of_memory(MemoryError())


def test_loaded_ollama_does_not_need_another_model_load_reserve():
    snapshot = replace(HEALTHY, available_memory_bytes=int(1.5 * GIB))
    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False), resource_probe=lambda _: snapshot)
    with policy.ollama_scope(model_loaded=True):
        pass
    with pytest.raises(LocalProviderUnavailable, match="system memory"), policy.ollama_scope():
        pytest.fail("New load should not be admitted with this headroom")


def test_mac_dynamic_swap_ratio_does_not_block_when_pressure_is_normal():
    snapshot = replace(HEALTHY, available_memory_bytes=3 * GIB, swap_used_bytes=7 * GIB,
                       dynamic_swap=True, memory_pressure="normal")
    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False), resource_probe=lambda _: snapshot)
    policy.require_tts_capacity(Path.home(), loading=True)
    policy.resource_probe = lambda _: replace(snapshot, memory_pressure="critical")
    with pytest.raises(TtsLocalOom, match="pressure is critical"):
        policy.require_tts_capacity(Path.home(), loading=False)


@pytest.mark.parametrize("mode", ["recover", "cancel", "timeout"])
def test_initializing_wait_is_bounded_and_cancellable(monkeypatch, mode):
    from frameflow.jobs.handlers import CancelToken, JobCancelled
    from frameflow.media import local_resources as resources

    elapsed = [0.0]
    messages = []

    class Token(CancelToken):
        def wait(self, seconds):
            elapsed[0] += seconds
            if mode == "cancel":
                self.cancel()
            return self.is_cancelled()

    token = Token()
    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False), monotonic=lambda: elapsed[0],
        resource_probe=lambda _: replace(HEALTHY, available_memory_bytes=GIB) if elapsed[0] == 0 or mode != "recover" else HEALTHY)
    monkeypatch.setattr(resources, "local_resources", lambda: policy)
    ctx = SimpleNamespace(job=SimpleNamespace(kind="tts"), project_root=Path.home(), cancel=token,
                          progress=lambda f, m: messages.append(m))
    with resources.job_resource_scope(ctx):
        if mode == "cancel":
            with pytest.raises(JobCancelled):
                policy.require_tts_capacity(Path.home(), loading=True)
        elif mode == "timeout":
            with pytest.raises(TtsLocalOom, match="timed out"):
                policy.require_tts_capacity(Path.home(), loading=True)
            assert elapsed[0] == 900
        else:
            assert policy.require_tts_capacity(Path.home(), loading=True) == HEALTHY
    assert any(m.startswith("Initializing") for m in messages)


def test_job_scope_releases_model_before_finishing(monkeypatch):
    from frameflow.media import local_resources as resources
    lease = HeavyModelLease(start_timers=False, release_memory=lambda: None)
    policy = LocalResourcePolicy(lease)
    monkeypatch.setattr(resources, "local_resources", lambda: policy)
    closed = []
    ctx = SimpleNamespace(job=SimpleNamespace(kind="tts"), progress=lambda *_: None)
    with resources.job_resource_scope(ctx):
        with lease.use("f5", object, close=lambda _: closed.append(True)):
            pass
        assert lease.resident == "f5"
    assert lease.resident is None and closed == [True]


@pytest.mark.parametrize(("snapshot", "reason"), [
    (replace(HEALTHY, free_disk_bytes=int(7.5 * GIB)), "free disk space: 7.5 GiB free, 8 GiB needed"),
    (replace(HEALTHY, available_memory_bytes=int(1.5 * GIB)), "free memory: 1.5 GiB available, 2 GiB needed"),
])
def test_resource_wait_names_what_is_short(monkeypatch, snapshot, reason):
    from frameflow.jobs.handlers import CancelToken
    from frameflow.media import local_resources as resources

    elapsed = [0.0]
    messages = []

    class Token(CancelToken):
        def wait(self, seconds):
            elapsed[0] += seconds
            return False

    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False), monotonic=lambda: elapsed[0],
                                 resource_probe=lambda _: snapshot)
    monkeypatch.setattr(resources, "local_resources", lambda: policy)
    ctx = SimpleNamespace(job=SimpleNamespace(kind="tts"), project_root=Path.home(), cancel=Token(),
                          progress=lambda f, m: messages.append(m))
    with resources.job_resource_scope(ctx), pytest.raises(TtsLocalOom) as raised:
        policy.require_tts_capacity(Path.home(), loading=True)
    assert f"Initializing · Waiting for {reason} (0s / 15 min)" in messages
    assert reason in str(raised.value)
