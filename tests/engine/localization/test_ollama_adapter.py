"""ollama_local against a fake loopback daemon: request body, pinning, errors, loopback-only."""

from __future__ import annotations

import os
from copy import deepcopy

import httpx
import pytest
from frameflow.db.repositories.localization import get_localization_run, replace_provider_configs
from frameflow.db.repositories.segments import get_segment
from frameflow.domain.localization import ProviderConfig
from frameflow.errors import DependenciesStale, LocalModelMissing, LocalProviderUnavailable
from frameflow.media.local_resources import (
    HeavyModelLease,
    LocalResourcePolicy,
    configure_local_resources,
)
from frameflow.media.localization.translation import SUPPORTED_PROMPT_REVISIONS
from frameflow.providers import translation_ollama as ollama
from frameflow.providers.loopback import NotLoopback, make_loopback_client
from frameflow.providers.translation_anthropic import TRANSLATION_SCHEMA

from localization.conftest import LLM
from localization.helpers import new_translate_job, provider_rows, refs
from localization.ollama_fake import FakeOllama

DIGEST = "d" * 64


@pytest.fixture
def fake_ollama():
    fake = FakeOllama().start()
    yield fake
    fake.stop()


@pytest.fixture
def policy(fake_ollama):
    from frameflow.media.local_resources import ResourceSnapshot

    lease = HeavyModelLease(start_timers=False, release_memory=lambda: None)
    p = LocalResourcePolicy(
        lease,
        ollama_unload=ollama.OllamaDaemon(fake_ollama.url).unload_all,
        resource_probe=lambda path: ResourceSnapshot(
            16 * 2**30, 8 * 2**30, 8 * 2**30, 0, 32 * 2**30
        ),
    )
    configure_local_resources(p)
    yield p
    configure_local_resources(None)


@pytest.fixture
def ollama_provider(localization_runtime, app_db, fake_ollama, policy):
    # The localized_source profile selects model "m1" (it wins over the provider default).
    fake_ollama.models["m1:latest"] = fake_ollama.models.pop("qwen3:8b")
    localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id=LLM,
                    role="translation",
                    adapter="ollama_local",
                    model="qwen3:8b",
                    options={"base_url": fake_ollama.url},
                    updated_at=tx.now_iso,
                )
            ],
        )
    return fake_ollama


def _config(url: str, model: str = "qwen3:8b") -> ProviderConfig:
    return ProviderConfig(
        provider_id="ollama",
        role="translation",
        adapter="ollama_local",
        model=model,
        options={"base_url": url},
        updated_at="2026-12-13T00:00:00.000Z",
    )


# --- loopback client (R2-8) -------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434",
        "http://10.0.0.2:11434",
        "https://127.0.0.1:11434",
        "http://127.0.0.1:11434/api",
        "http://user:pw@127.0.0.1:11434",
        "http://example.com",
    ],
)
def test_non_loopback_base_url_is_refused(url):
    assert ollama.validate_ollama_options({"base_url": url})["base_url"]
    with pytest.raises(NotLoopback):
        make_loopback_client(url, timeout=httpx.Timeout(1.0))


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://[::1]:11434"])
def test_loopback_literals_are_accepted(url):
    assert ollama.validate_ollama_options({"base_url": url}) == {}


def test_client_ignores_proxy_environment(fake_ollama, monkeypatch, unused_tcp_port):
    proxy = f"http://127.0.0.1:{unused_tcp_port}"  # nothing listens: a proxied call would fail
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "all_proxy"):
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert ollama.OllamaDaemon(fake_ollama.url).version() == "0.40.22"
    client = make_loopback_client(fake_ollama.url, timeout=httpx.Timeout(1.0))
    assert client.follow_redirects is False and client._trust_env is False


def test_unreachable_daemon_is_local_provider_unavailable(unused_tcp_port):
    url = f"http://127.0.0.1:{unused_tcp_port}"
    with pytest.raises(LocalProviderUnavailable):
        ollama.OllamaDaemon(url).version()
    state = ollama.ollama_availability(_config(url))
    assert state.available is False and state.reason == "LOCAL_PROVIDER_UNAVAILABLE"
    assert "ollama pull qwen3:8b" in state.detail


def test_availability_reports_a_missing_model(fake_ollama):
    state = ollama.ollama_availability(_config(fake_ollama.url, "qwen3:14b"))
    assert state.available is False and state.reason == "LOCAL_MODEL_MISSING"
    assert ollama.ollama_availability(_config(fake_ollama.url)).available is True
    with pytest.raises(LocalModelMissing):
        ollama.ollama_model_digest(_config(fake_ollama.url), "qwen3:14b")
    assert ollama.ollama_model_digest(_config(fake_ollama.url), "qwen3:8b") == DIGEST


# --- end to end through the translate handler ------------------------------------------------


def test_translate_job_request_body_alias_and_cleanup(
    app_db, localized_source, ollama_provider, run_job
):
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    job = new_translate_job(app_db, src, refs(segs))
    outcome = run_job(job.id)
    assert outcome.state == "completed", outcome
    (chat,) = ollama_provider.chats()
    alias = f"frameflow-{job.id}"
    assert chat["model"] == alias
    expected_schema = deepcopy(TRANSLATION_SCHEMA)
    translations = expected_schema["properties"]["translations"]
    translations["minItems"] = translations["maxItems"] = len(segs)
    translations["items"]["properties"]["id"]["enum"] = [s.id for s in segs]
    assert chat["format"] == expected_schema and chat["think"] is False
    assert chat["stream"] is False and chat["keep_alive"] == "60s"
    assert chat["options"] == {"temperature": 0, "seed": 42, "num_ctx": 8192}
    assert chat["messages"][0] == {"role": "system", "content": SUPPORTED_PROMPT_REVISIONS[1]}
    assert '"items"' in chat["messages"][1]["content"]
    # The alias was copied from the tag, used, and deleted when the attempt ended.
    paths = ollama_provider.paths()
    assert paths.index("/api/copy") < paths.index("/api/chat") < paths.index("/api/delete")
    assert f"{alias}:latest" not in ollama_provider.models
    assert provider_rows(app_db) == []
    frozen = get_localization_run(app_db.connection(), job.id)
    assert frozen["model_digest"] == DIGEST
    seg = get_segment(app_db.connection(), segs[0].id)
    assert seg.translated_text.startswith("Bản dịch") and seg.review_status != "needs_review"


@pytest.mark.parametrize("mode,count", [("translate", 2), ("shorten", 1)])
def test_chat_schema_limits_response_ids_and_count_without_shared_mutation(mode, count):
    from frameflow.providers.base import TranslationItem, TranslationRequest

    original_schema = deepcopy(TRANSLATION_SCHEMA)
    ids = [f"00000000-0000-4000-8000-{n:012d}" for n in range(1, count + 1)]
    request = TranslationRequest(
        provider_id="ollama", adapter="ollama_local", model="qwen3:8b", options={},
        prompt_revision=1, mode=mode, glossary=[], context_before=[], context_after=[],
        items=[TranslationItem(segment_id=segment_id, source_text="一", target_syllables=2)
               for segment_id in ids],
    )
    schema = ollama.chat_body(request, "qwen3:8b")["format"]
    translations = schema["properties"]["translations"]
    assert translations["minItems"] == translations["maxItems"] == count
    assert translations["items"]["properties"]["id"]["enum"] == ids
    # Changing a completed request must not alter the shared schema or later requests.
    translations["items"]["properties"]["text"]["type"] = "number"
    next_id = "00000000-0000-4000-8000-000000000099"
    following = request.model_copy(update={
        "items": [request.items[0].model_copy(update={"segment_id": next_id})],
    })
    next_schema = ollama.chat_body(following, "qwen3:8b")["format"]
    next_rows = next_schema["properties"]["translations"]
    assert next_rows["minItems"] == next_rows["maxItems"] == 1
    assert next_rows["items"]["properties"] == {
        "id": {"type": "string", "enum": [next_id]}, "text": {"type": "string"},
    }
    assert TRANSLATION_SCHEMA == original_schema


def test_line_with_chinese_left_is_attached_as_needs_review(
    app_db, localized_source, ollama_provider, run_job
):
    ollama_provider.translate = lambda item: (
        "Bánh 馒头 nóng" if item["source_text"] == "二" else "Ok"
    )
    src, segs = localized_source([(0, 1000, "一"), (1500, 2500, "二")])
    assert run_job(new_translate_job(app_db, src, refs(segs)).id).state == "completed"
    first, second = (get_segment(app_db.connection(), s.id) for s in segs)
    assert first.review_status != "needs_review"
    assert second.review_status == "needs_review" and second.translated_text == "Bánh 馒头 nóng"


def test_repull_mid_job_is_stale_and_never_runs_other_weights(
    app_db, localized_source, ollama_provider, run_job
):
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))

    def repull_alias(ctx):
        from frameflow.media.localization import translate_handler

        translate_handler._freeze(ctx)  # digest frozen
        ollama_provider.models["m1:latest"] = "e" * 64  # user re-pulls the tag

    outcome = run_job(job.id, before=repull_alias)
    assert outcome.error_code == "DEPENDENCIES_STALE"
    assert ollama_provider.chats() == []


def test_alias_digest_is_checked_before_each_call():
    fake = FakeOllama().start()
    try:
        translator = ollama.OllamaTranslator(_config(fake.url))
        translator.bind_job("job1", "qwen3:8b", DIGEST)
        assert fake.models["frameflow-job1:latest"] == DIGEST
        fake.models["frameflow-job1:latest"] = "f" * 64  # someone overwrote the alias
        from frameflow.providers.base import TranslationItem, TranslationRequest

        request = TranslationRequest(
            provider_id="ollama",
            adapter="ollama_local",
            model="qwen3:8b",
            options={},
            prompt_revision=1,
            mode="translate",
            glossary=[],
            context_before=[],
            items=[
                TranslationItem(
                    segment_id="00000000-0000-4000-8000-000000000001",
                    source_text="一",
                    target_syllables=3,
                )
            ],
            context_after=[],
            model_digest=DIGEST,
        )
        with pytest.raises(DependenciesStale):
            translator.translate(request, idempotency_key=None)
        assert fake.chats() == []
        translator.release_job("job1")
        assert "frameflow-job1:latest" not in fake.models
    finally:
        fake.stop()


def test_retry_rebinds_only_to_the_frozen_digest():
    fake = FakeOllama().start()
    try:
        translator = ollama.OllamaTranslator(_config(fake.url))
        fake.models["qwen3:8b"] = "e" * 64
        with pytest.raises(DependenciesStale):
            translator.bind_job("job2", "qwen3:8b", DIGEST)
        assert "frameflow-job2:latest" not in fake.models
    finally:
        fake.stop()


def test_unreachable_daemon_fails_the_job_with_a_user_action_code(
    app_db, app_data_dir, localized_source, localization_runtime, unused_tcp_port, policy
):
    localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                _config(f"http://127.0.0.1:{unused_tcp_port}").model_copy(
                    update={"provider_id": LLM, "updated_at": tx.now_iso}
                )
            ],
        )
    src, segs = localized_source([(0, 1000, "一")])
    job = new_translate_job(app_db, src, refs(segs))
    from frameflow.jobs.handlers import get_handler, run_handler
    from frameflow.jobs.service import enqueue_job
    from jobs_fakes import FakeJobContext

    with app_db.transaction() as tx:
        enqueue_job(tx, job.id)
    ctx = FakeJobContext.start(app_db, job.id, app_data_dir=app_data_dir)
    result = run_handler(get_handler(ctx.job.kind), ctx)
    assert result.state == "failed" and result.error_code == "LOCAL_PROVIDER_UNAVAILABLE"


def test_sweep_deletes_only_orphan_job_aliases(fake_ollama):
    fake_ollama.models.update(
        {"frameflow-live:latest": DIGEST, "frameflow-dead:latest": DIGEST, "mine:latest": "x"}
    )
    removed = ollama.sweep_job_aliases({"live"}, fake_ollama.url)
    assert removed == ["frameflow-dead:latest"]
    assert "frameflow-live:latest" in fake_ollama.models and "mine:latest" in fake_ollama.models


# --- memory policy across the daemon boundary (R2-6) --------------------------------------------


def test_ollama_call_releases_the_resident_heavy_model(policy, fake_ollama):
    with policy.lease.use("f5", lambda: object()):
        pass
    assert policy.lease.resident == "f5"
    translator = ollama.OllamaTranslator(_config(fake_ollama.url))
    from frameflow.providers.base import TranslationRequest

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
    assert policy.lease.resident is None
    assert fake_ollama.loaded == ["qwen3:8b"]
    # A heavy load asks Ollama to unload every model it reports loaded.
    with policy.exclusive_heavy("asr"):
        assert fake_ollama.loaded == []
    unload = [b for m, p, b in fake_ollama.requests if p == "/api/generate"]
    assert unload == [{"model": "qwen3:8b", "keep_alive": 0}]


# --- opt-in real daemon ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("FRAMEFLOW_TEST_OLLAMA") != "1", reason="set FRAMEFLOW_TEST_OLLAMA=1"
)
def test_real_ollama_translates_one_chunk(
    app_db, localized_source, localization_runtime, run_job, policy
):
    localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                _config("http://127.0.0.1:11434").model_copy(
                    update={"provider_id": LLM, "updated_at": tx.now_iso}
                )
            ],
        )
    src, segs = localized_source([(0, 2000, "馒头刚蒸好"), (2500, 4500, "吃饭了")])
    from frameflow.db.repositories.sources import get_source_video, set_localization_settings

    with app_db.transaction() as tx:
        settings = get_source_video(tx.conn, src.id).localization_settings
        profile = settings.translation_profile.model_copy(update={"model": "default"})
        set_localization_settings(
            tx, src.id, settings.model_copy(update={"translation_profile": profile})
        )
    job = new_translate_job(app_db, src, refs(segs))
    outcome = run_job(job.id)
    assert outcome.state == "completed", outcome
    for s in segs:
        text = get_segment(app_db.connection(), s.id).translated_text
        assert text and text.strip()
    assert f"frameflow-{job.id}:latest" not in ollama.OllamaDaemon("http://127.0.0.1:11434").tags()


def test_enqueue_checks_source_selected_model(
    api_client, project_headers, localized_source, ollama_provider
):
    src, segs = localized_source([(0, 1000, "一")])
    response = api_client.post(
        f"/sources/{src.id}/translate",
        headers=project_headers,
        json={"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert response.status_code == 202, response.text


def test_enqueue_rejects_missing_selected_model_even_when_default_is_installed(
    api_client, project_headers, localized_source, ollama_provider
):
    ollama_provider.models["qwen3:8b"] = ollama_provider.models.pop("m1:latest")
    src, segs = localized_source([(0, 1000, "一")])
    response = api_client.post(
        f"/sources/{src.id}/translate",
        headers=project_headers,
        json={"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "LOCAL_MODEL_MISSING"
    assert "m1" in response.json()["message"]


@pytest.mark.parametrize("frozen_only", [False, True])
def test_heavy_unload_covers_current_and_used_frozen_endpoints(
    app_context, localization_runtime, app_db, monkeypatch, frozen_only
):
    from frameflow.media.localization.jobs import install_local_resources
    from frameflow.providers.runtime import build_translator_for_config

    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False))
    configure_local_resources(policy)
    urls = ["http://127.0.0.1:11435", "http://127.0.0.1:11436"]
    calls = []

    def unload(daemon):
        assert not app_db.connection().in_transaction
        calls.append(daemon.base_url)
        if daemon.base_url == urls[0]:
            raise LocalProviderUnavailable("offline")

    monkeypatch.setattr(ollama.OllamaDaemon, "unload_all", unload)
    localization_runtime.registry.register(ollama.OLLAMA_ADAPTER_SPEC)
    try:
        with app_db.transaction() as tx:
            replace_provider_configs(tx, [] if frozen_only else [_config(urls[0])])
        install_local_resources(app_context)
        with app_db.transaction() as tx:
            replace_provider_configs(tx, [_config(urls[1])])
        if frozen_only:
            # This frozen worker endpoint was never in the installed hook's settings.
            build_translator_for_config(_config(urls[0]))
        policy.before_heavy_load()
        assert set(calls) == set(urls)
        calls.clear()
        policy.before_heavy_load()
        assert set(calls) == set(urls)
    finally:
        configure_local_resources(None)


def test_heavy_load_unloads_both_configured_loopback_daemons(
    app_context, localization_runtime, app_db
):
    from frameflow.media.localization.jobs import install_local_resources

    daemons = [FakeOllama().start(), FakeOllama().start()]
    policy = LocalResourcePolicy(HeavyModelLease(start_timers=False))
    configure_local_resources(policy)
    try:
        with app_db.transaction() as tx:
            replace_provider_configs(
                tx,
                [
                    _config(daemon.url).model_copy(update={"provider_id": f"ollama-{i}"})
                    for i, daemon in enumerate(daemons)
                ],
            )
        install_local_resources(app_context)
        for daemon in daemons:
            daemon.loaded[:] = ["qwen3:8b", "frameflow-job:latest"]
        with policy.exclusive_heavy("asr"):
            assert all(daemon.loaded == [] for daemon in daemons)
        for daemon in daemons:
            unloads = [body for _, path, body in daemon.requests if path == "/api/generate"]
            assert unloads == [
                {"model": "qwen3:8b", "keep_alive": 0},
                {"model": "frameflow-job:latest", "keep_alive": 0},
            ]
    finally:
        configure_local_resources(None)
        for daemon in daemons:
            daemon.stop()
