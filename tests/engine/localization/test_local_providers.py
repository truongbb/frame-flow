"""Keyless local providers: capabilities, settings, seeding and effective provider IDs."""

from __future__ import annotations

import pytest
from frameflow.db.repositories.localization import (
    effective_provider_id,
    get_provider_config,
    replace_provider_configs,
)
from frameflow.db.repositories.spend_limits import get_spend_limit
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.domain.preset import PresetValue, TranslationProfile, VoiceSettings
from frameflow.errors import ErrorCode
from frameflow.jobs.policy import AUTO_RETRY_CODES, NEEDS_USER_ACTION_CODES
from frameflow.media.localization.provider_settings import seed_default_providers
from frameflow.providers.base import ProviderAvailability
from frameflow.providers.registry import AdapterSpec

from localization.conftest import LLM, TTS


class Ready:
    def __init__(self) -> None:
        self.state = ProviderAvailability(available=True)
        self.calls = 0

    def __call__(self, config: ProviderConfig) -> ProviderAvailability:
        self.calls += 1
        return self.state


@pytest.fixture
def keyless(localization_runtime, fake_translator, fake_tts):
    """Register keyless twins of the fake adapters (as ollama_local / f5_local would be)."""
    ready = Ready()
    for adapter, base, impl in (
        ("fake_local_llm", fake_translator.capabilities, fake_translator),
        ("fake_local_tts", fake_tts.capabilities, fake_tts),
    ):
        caps = base.model_copy(update={"local": True, "requires_key": False})
        localization_runtime.registry.register(
            AdapterSpec(
                adapter=adapter,
                capabilities=caps,
                build=lambda config, secret, timeout, impl=impl: impl,
                availability=ready,
            )
        )
    return ready


def _use_keyless(db) -> None:
    with db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id=LLM,
                    role="translation",
                    adapter="fake_local_llm",
                    model="m1",
                    updated_at=tx.now_iso,
                ),
                ProviderConfig(
                    provider_id=TTS,
                    role="tts",
                    adapter="fake_local_tts",
                    model=None,
                    updated_at=tx.now_iso,
                ),
            ],
        )


def test_capability_defaults_keep_paid_adapters_unchanged(fake_translator):
    caps = fake_translator.capabilities
    assert caps.local is False and caps.requires_key is True and caps.requires_reference is False


def test_domain_defaults_name_the_seeded_local_providers():
    assert VoiceSettings().provider == "f5" and TranslationProfile().provider == "ollama"
    value = PresetValue()
    assert value.voice.provider == "f5" and value.translation_profile.provider == "ollama"


def test_local_error_codes_need_user_action_and_never_auto_retry():
    local = {
        ErrorCode.LOCAL_PROVIDER_UNAVAILABLE,
        ErrorCode.LOCAL_MODEL_MISSING,
        ErrorCode.TTS_LOCAL_OOM,
    }
    assert local <= NEEDS_USER_ACTION_CODES
    assert not (local | {ErrorCode.TTS_LOCAL_FAILED}) & AUTO_RETRY_CODES


def test_seed_adds_missing_defaults_by_id_and_never_touches_existing_rows(app_db):
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id="f5",
                    role="tts",
                    adapter="fake_tts",
                    model="x",
                    updated_at=tx.now_iso,
                ),
                ProviderConfig(
                    provider_id="local",
                    role="translation",
                    adapter="fake_llm",
                    model=None,
                    updated_at=tx.now_iso,
                ),
            ],
        )
    assert seed_default_providers(app_db) == ["ollama", "vizip", "vieneu"]
    conn = app_db.connection()
    ollama = get_provider_config(conn, "ollama")
    assert ollama is not None and ollama.adapter == "ollama_local" and ollama.model == "qwen3:8b"
    assert ollama.role == ProviderRole.translation
    assert get_provider_config(conn, "f5").adapter == "fake_tts"  # user row kept
    assert get_provider_config(conn, "local").adapter == "fake_llm"
    assert seed_default_providers(app_db) == []


def test_seed_on_empty_database(app_db):
    assert seed_default_providers(app_db) == ["ollama", "f5", "vizip", "vieneu"]
    f5 = get_provider_config(app_db.connection(), "f5")
    assert f5.adapter == "f5_local" and f5.role == ProviderRole.tts


def test_effective_provider_id_maps_only_the_unmatched_placeholder(app_db):
    conn = app_db.connection()
    assert effective_provider_id(conn, "local", ProviderRole.translation) == "ollama"
    assert effective_provider_id(conn, "local", ProviderRole.tts) == "f5"
    assert effective_provider_id(conn, "azure", ProviderRole.tts) == "azure"
    with app_db.transaction() as tx:
        replace_provider_configs(
            tx,
            [
                ProviderConfig(
                    provider_id="local",
                    role="tts",
                    adapter="fake_tts",
                    model=None,
                    updated_at=tx.now_iso,
                )
            ],
        )
    assert effective_provider_id(app_db.connection(), "local", ProviderRole.tts) == "local"


# --- settings API ----------------------------------------------------------------------------


def _item(provider_id, role, adapter, **extra):
    return {"provider_id": provider_id, "role": role, "adapter": adapter, "options": {}, **extra}


def test_local_provider_settings_refuse_price_and_cap(api_client, project_headers, keyless):
    body = {
        "providers": [
            _item("loc", "translation", "fake_local_llm", unit_price=0.1, daily_cap=2.0),
        ]
    }
    r = api_client.put("/settings/providers", json=body, headers=project_headers)
    assert r.status_code == 422
    assert set(r.json()["field_errors"]) == {
        "providers.0.unit_price",
        "providers.0.daily_cap",
    }


def test_local_provider_view_has_availability_and_no_key_or_spend(
    api_client, project_headers, keyless, app_db, keystore
):
    keystore.set("provider:loc", "should-not-be-read")
    body = {"providers": [_item("loc", "translation", "fake_local_llm")]}
    r = api_client.put("/settings/providers", json=body, headers=project_headers)
    assert r.status_code == 200, r.text
    view = next(p for p in r.json()["providers"] if p["provider_id"] == "loc")
    assert view["key_present"] is False
    assert view["unit_price"] is None and view["daily_cap"] is None
    assert view["availability"] == {"available": True, "reason": None, "detail": None}
    assert view["capabilities"]["local"] is True and view["capabilities"]["requires_key"] is False
    assert get_spend_limit(app_db.connection(), "loc") is None
    keyless.state = ProviderAvailability(
        available=False, reason="LOCAL_PROVIDER_UNAVAILABLE", detail="Start Ollama"
    )
    view = next(
        p
        for p in api_client.get("/settings/providers", headers=project_headers).json()["providers"]
        if p["provider_id"] == "loc"
    )
    assert view["availability"]["available"] is False


def test_credential_routes_answer_409_for_keyless_adapters(
    api_client, project_headers, keyless, keystore
):
    body = {"providers": [_item("loc", "translation", "fake_local_llm")]}
    assert api_client.put("/settings/providers", json=body, headers=project_headers).is_success
    r = api_client.put(
        "/settings/providers/loc/credential", json={"value": "abc"}, headers=project_headers
    )
    assert r.status_code == 409
    assert r.json()["details"]["reason"] == "keyless_adapter"
    assert keystore.get("provider:loc") is None
    r = api_client.delete("/settings/providers/loc/credential", headers=project_headers)
    assert r.status_code == 409


# --- keyless enqueue (R2-2) -------------------------------------------------------------------


def _post(api_client, headers, src, path, body):
    return api_client.post(f"/sources/{src.id}/{path}", json=body, headers=headers)


def test_keyless_translation_and_voice_enqueue_with_empty_keystore(
    api_client, project_headers, localized_source, keyless, app_db, keystore
):
    _use_keyless(app_db)
    src, segs = localized_source([(0, 1000, "一")])
    r = _post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert r.status_code == 202, r.text
    r = _post(
        api_client,
        project_headers,
        src,
        "voice",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert r.status_code == 202, r.text
    assert keyless.calls == 2


def test_keyless_enqueue_reports_unavailable_local_provider(
    api_client, project_headers, localized_source, keyless, app_db
):
    _use_keyless(app_db)
    src, segs = localized_source([(0, 1000, "一")])
    keyless.state = ProviderAvailability(
        available=False, reason="LOCAL_MODEL_MISSING", detail="Pull the model"
    )
    r = _post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert r.status_code == 409 and r.json()["code"] == "LOCAL_MODEL_MISSING"
    keyless.state = ProviderAvailability(available=False, reason="LOCAL_PROVIDER_UNAVAILABLE")
    r = _post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert r.status_code == 503 and r.json()["code"] == "LOCAL_PROVIDER_UNAVAILABLE"
    # Refit-only voice jobs never call a provider: no availability check at all.
    calls = keyless.calls
    r = _post(
        api_client,
        project_headers,
        src,
        "voice",
        {"expected_editor_revision": src.editor_revision, "segment_ids": []},
    )
    assert r.status_code == 202 and keyless.calls == calls


def test_paid_adapters_still_need_a_key(
    api_client, project_headers, localized_source, configured_providers, keystore
):
    keystore.delete(f"provider:{LLM}")
    src, segs = localized_source([(0, 1000, "一")])
    r = _post(
        api_client,
        project_headers,
        src,
        "translate",
        {"expected_editor_revision": src.editor_revision, "segment_ids": [segs[0].id]},
    )
    assert r.status_code == 409
    assert r.json()["code"] == "PROVIDER_NOT_CONFIGURED"
    assert r.json()["details"]["reason"] == "key_missing"


def test_keyless_build_never_reads_the_keystore(keyless, app_db, keystore, fake_translator):
    from frameflow.providers.runtime import build_translator

    _use_keyless(app_db)

    def boom(name):
        raise AssertionError("keystore read")

    keystore.get = boom
    _, translator = build_translator(app_db.connection(), LLM)
    assert translator is fake_translator
