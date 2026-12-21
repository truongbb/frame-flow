"""Deterministic arbitration between daemon calls and in-process heavy inference."""

from contextlib import contextmanager
from threading import Event, Thread

import httpx
import pytest
from frameflow.domain.localization import ProviderConfig
from frameflow.media.local_resources import HeavyModelLease, LocalResourcePolicy, ResourceSnapshot
from frameflow.providers.base import TranslationRequest
from frameflow.providers.translation_ollama import OllamaTranslator


@pytest.mark.parametrize(
    ("first", "second"),
    [("f5", "ollama"), ("ollama", "f5"), ("asr", "separation"), ("f5", "f5")],
)
def test_heavy_and_ollama_operations_wait_for_entire_active_inference(first, second, monkeypatch):
    lease = HeavyModelLease(start_timers=False, release_memory=lambda: None)
    events = []
    policy = LocalResourcePolicy(
        lease,
        ollama_unload=lambda: events.append("unload"),
        resource_probe=lambda path: ResourceSnapshot(
            16 * 2**30, 8 * 2**30, 8 * 2**30, 0, 32 * 2**30
        ),
    )
    entered = Event()
    release = Event()
    second_entered = Event()
    waiting = Event()
    failures = []
    original_wait = lease._cond.wait

    def observed_wait(*args, **kwargs):
        waiting.set()
        return original_wait(*args, **kwargs)

    monkeypatch.setattr(lease._cond, "wait", observed_wait)

    @contextmanager
    def operation(kind, active, hold):
        if kind == "ollama":
            config = ProviderConfig(
                provider_id="ollama",
                role="translation",
                adapter="ollama_local",
                model="qwen3:8b",
                updated_at="2026-12-14T00:00:00.000Z",
            )
            translator = OllamaTranslator(config, policy=lambda: policy)

            def chat(body):
                events.append("chat")
                active.set()
                assert hold.wait(3), "test operation did not release"
                return httpx.Response(200, json={"message": {"content": '{"translations": []}'}})

            monkeypatch.setattr(translator._daemon, "chat", chat)
            monkeypatch.setattr(translator._daemon, "loaded", list)
            request = TranslationRequest(
                provider_id="ollama",
                adapter="ollama_local",
                model="qwen3:8b",
                options={},
                prompt_revision=1,
                mode="translate",
                glossary=[],
                context_before=[],
                items=[],
                context_after=[],
            )
            translator.translate(request, idempotency_key=None)
            yield
        else:
            scope = (
                lease.use("f5", object, before_load=policy.before_heavy_load)
                if kind == "f5"
                else policy.exclusive_heavy(kind)
            )
            with scope:
                events.append(kind)
                active.set()
                assert hold.wait(3), "test operation did not release"
                yield

    second_release = Event()
    second_release.set()

    def run(kind, active, hold):
        try:
            with operation(kind, active, hold):
                pass
        except Exception as exc:  # noqa: BLE001 - propagate thread failures to the test
            failures.append(exc)

    first_thread = Thread(target=run, args=(first, entered, release))
    second_thread = Thread(target=run, args=(second, second_entered, second_release))
    first_thread.start()
    try:
        assert entered.wait(2), failures
        before = list(events)
        second_thread.start()
        assert waiting.wait(1), "contender never waited for the active operation"
        assert not second_entered.is_set()
        assert events == before, "unload or inference overlapped the active operation"
    finally:
        release.set()
        first_thread.join(3)
        if second_thread.ident is not None:
            second_thread.join(10)
    if second_thread.is_alive():
        release.set()
        second_release.set()
        second_thread.join(10)
    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert failures == []
    assert second_entered.is_set()
