import logging

import pytest
from frameflow.db.repositories.localization import get_provider_config
from frameflow.db.repositories.spend_limits import get_spend_limit
from frameflow.domain.localization import ProviderConfig
from frameflow.logging.redaction import configure_logging
from frameflow.providers.errors import ProviderNotConfigured
from frameflow.providers.runtime import (
    build_translator,
    build_translator_for_config,
    build_tts,
    provider_key_name,
)

BODY = {
    "providers": [
        {
            "provider_id": "llm-test",
            "role": "translation",
            "adapter": "fake_llm",
            "model": "m1",
            "options": {},
            "unit_price": 0.02,
            "daily_cap": 5.0,
        },
        {
            "provider_id": "tts-test",
            "role": "tts",
            "adapter": "fake_tts",
            "model": None,
            "options": {},
            "unit_price": None,
            "daily_cap": 2.0,
        },
    ]
}


def _get(api_client, headers):
    r = api_client.get("/settings/providers", headers=headers)
    assert r.status_code == 200, r.text
    return {p["provider_id"]: p for p in r.json()["providers"]}


def test_put_then_get_providers_round_trip(api_client, project_headers):
    r = api_client.put("/settings/providers", json=BODY, headers=project_headers)
    assert r.status_code == 200, r.text
    v = _get(api_client, project_headers)
    assert v["llm-test"]["billing_unit"] == "1k_tokens" and v["llm-test"]["key_present"] is False
    assert v["llm-test"]["unit_price"] == 0.02 and v["llm-test"]["usage_today"] == 0.0
    assert v["tts-test"]["unit_price"] is None
    assert v["tts-test"]["capabilities"]["voices"][0]["voice_id"] == "vi-test-1"
    assert list(v) == ["llm-test", "tts-test"]


def test_settings_include_adapters_before_any_provider_exists(
    api_client, project_headers, localization_runtime
):
    from frameflow.providers.tts_azure import AZURE_ADAPTER_SPEC

    localization_runtime.registry.register(AZURE_ADAPTER_SPEC)
    response = api_client.get("/settings/providers", headers=project_headers)
    assert response.status_code == 200
    assert response.json()["providers"] == []
    assert response.json()["adapters"]["azure_tts"]["option_keys"] == ["region"]
    assert response.json()["adapters"]["azure_tts"]["option_defaults"] == {}


def test_save_preserves_unavailable_providers_and_their_spend_and_key(
    api_client, project_headers, app_db, keystore
):
    assert (
        api_client.put("/settings/providers", json=BODY, headers=project_headers).status_code == 200
    )
    keystore.set("provider:tts-test", "k")
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE provider_settings SET adapter='unavailable' WHERE provider_id='tts-test'"
        )
    hidden_config = get_provider_config(app_db.connection(), "tts-test")
    hidden_limit = get_spend_limit(app_db.connection(), "tts-test")
    assert list(_get(api_client, project_headers)) == ["llm-test"]
    result = api_client.put(
        "/settings/providers",
        json={"providers": [dict(BODY["providers"][0], model="new-model")]},
        headers=project_headers,
    )
    assert result.status_code == 200
    assert get_provider_config(app_db.connection(), "tts-test") == hidden_config
    assert get_spend_limit(app_db.connection(), "tts-test") == hidden_limit
    assert keystore.get("provider:tts-test") == "k"


def test_save_rejects_reusing_an_unavailable_provider_id(api_client, project_headers, app_db):
    assert (
        api_client.put("/settings/providers", json=BODY, headers=project_headers).status_code == 200
    )
    with app_db.transaction() as tx:
        tx.conn.execute(
            "UPDATE provider_settings SET adapter='unavailable' WHERE provider_id='tts-test'"
        )
    result = api_client.put("/settings/providers", json=BODY, headers=project_headers)
    assert result.status_code == 422
    assert "providers.1.provider_id" in result.json()["field_errors"]
    assert get_provider_config(app_db.connection(), "tts-test").adapter == "unavailable"


@pytest.mark.parametrize(
    "patch,field",
    [
        ({"adapter": "nope"}, "providers.0.adapter"),
        ({"role": "tts"}, "providers.0.role"),
        ({"options": {"bogus": "1"}}, "providers.0.options.bogus"),
        ({"provider_id": "tts-test"}, "providers.1.provider_id"),
    ],
)
def test_put_rejects_unknown_adapter_wrong_role_unknown_option_and_duplicate_ids(
    api_client, project_headers, patch, field
):
    assert (
        api_client.put("/settings/providers", json=BODY, headers=project_headers).status_code == 200
    )
    before = _get(api_client, project_headers)
    body = {"providers": [dict(BODY["providers"][0], **patch), BODY["providers"][1]]}
    r = api_client.put("/settings/providers", json=body, headers=project_headers)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"
    assert field in r.json()["field_errors"]
    assert _get(api_client, project_headers) == before


def test_invalid_provider_id_is_422(api_client, project_headers):
    body = {"providers": [dict(BODY["providers"][0], provider_id="Bad ID")]}
    r = api_client.put("/settings/providers", json=body, headers=project_headers)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION_FAILED"


def test_null_daily_cap_removes_spend_limit(api_client, project_headers, app_db):
    api_client.put("/settings/providers", json=BODY, headers=project_headers)
    assert get_spend_limit(app_db.connection(), "llm-test") is not None
    body = {"providers": [dict(BODY["providers"][0], daily_cap=None), BODY["providers"][1]]}
    assert (
        api_client.put("/settings/providers", json=body, headers=project_headers).status_code == 200
    )
    assert get_spend_limit(app_db.connection(), "llm-test") is None
    limit = get_spend_limit(app_db.connection(), "tts-test")
    assert limit.billing_unit == "1k_chars" and limit.unit_price is None and limit.daily_cap == 2.0


def test_removing_provider_deletes_its_key(api_client, project_headers, keystore, app_db):
    api_client.put("/settings/providers", json=BODY, headers=project_headers)
    keystore.set("provider:tts-test", "k")
    body = {"providers": [BODY["providers"][0]]}
    assert (
        api_client.put("/settings/providers", json=body, headers=project_headers).status_code == 200
    )
    assert keystore.get("provider:tts-test") is None
    assert get_provider_config(app_db.connection(), "tts-test") is None
    assert get_spend_limit(app_db.connection(), "tts-test") is None


def test_credential_put_and_delete_report_presence_only(
    api_client, project_headers, configured_providers
):
    r = api_client.put(
        "/settings/providers/llm-test/credential",
        json={"value": "sk-test-SECRET-123"},
        headers=project_headers,
    )
    assert r.json() == {"provider_id": "llm-test", "key_present": True}
    assert _get(api_client, project_headers)["llm-test"]["key_present"] is True
    r = api_client.delete("/settings/providers/llm-test/credential", headers=project_headers)
    assert r.json()["key_present"] is False
    r = api_client.delete("/settings/providers/llm-test/credential", headers=project_headers)
    assert r.status_code == 200 and r.json()["key_present"] is False


def test_credential_for_unknown_provider_is_404(api_client, project_headers):
    r = api_client.put(
        "/settings/providers/nope/credential", json={"value": "x"}, headers=project_headers
    )
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    r = api_client.delete("/settings/providers/nope/credential", headers=project_headers)
    assert r.status_code == 404


def test_provider_key_never_in_responses_or_logs(
    api_client, project_headers, configured_providers, app_data_dir, caplog
):
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    configure_logging(app_data_dir)
    try:
        secret = "sk-test-NEVER-LEAK-7f3a"
        api_client.put(
            "/settings/providers/llm-test/credential",
            json={"value": secret},
            headers=project_headers,
        )
        bad = api_client.put(
            "/settings/providers/llm-test/credential", json={"value": ""}, headers=project_headers
        )
        assert bad.status_code == 422
        texts = [api_client.get("/settings/providers", headers=project_headers).text, bad.text]
        logging.getLogger("frameflow.test").info("key=%s", secret)
        logging.getLogger("frameflow.test").info("value %s", secret)
        for h in logging.getLogger().handlers:
            h.flush()
        assert all(secret not in t for t in texts)
        assert secret not in caplog.text
        assert secret not in (app_data_dir / "logs" / "sidecar.log").read_text()
    finally:
        for h in root.handlers:
            if h not in saved[0]:
                h.close()
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


def test_credential_stored_in_app_keystore_under_provider_name(
    api_client, project_headers, configured_providers, keystore
):
    api_client.put(
        "/settings/providers/llm-test/credential",
        json={"value": "sk-test-1"},
        headers=project_headers,
    )
    assert keystore.get("provider:llm-test") == "sk-test-1"
    assert provider_key_name("llm-test") == "provider:llm-test"


def test_build_translator_for_config_uses_frozen_adapter_not_current_settings(
    app_db, configured_providers, fake_translator
):
    frozen = get_provider_config(app_db.connection(), "llm-test")
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE provider_settings SET adapter='gone' WHERE provider_id='llm-test'")
    assert build_translator_for_config(frozen) is fake_translator
    assert fake_translator.secrets[-1] == "sk-test-llm-key"
    with pytest.raises(ProviderNotConfigured) as e:
        build_translator(app_db.connection(), "llm-test")
    assert e.value.details["reason"] == "unknown_adapter"


def test_build_translator_reports_key_missing(app_db, configured_providers, keystore):
    keystore.delete("provider:llm-test")
    with pytest.raises(ProviderNotConfigured) as e:
        build_translator(app_db.connection(), "llm-test")
    assert e.value.details["reason"] == "key_missing" and e.value.status_code == 409


def test_build_reports_unknown_provider_and_wrong_role(app_db, configured_providers):
    with pytest.raises(ProviderNotConfigured) as e:
        build_translator(app_db.connection(), "missing")
    assert e.value.details["reason"] == "unknown_provider"
    with pytest.raises(ProviderNotConfigured) as e:
        build_tts(app_db.connection(), "llm-test")
    assert e.value.details["reason"] == "wrong_role"
    cfg = ProviderConfig(
        provider_id="x",
        role="translation",
        adapter="fake_llm",
        model=None,
        options={"bogus": "1"},
        updated_at="2026-12-11T08:00:00.000Z",
    )
    with pytest.raises(ProviderNotConfigured) as e:
        build_translator_for_config(cfg)
    assert e.value.details["reason"] == "invalid_options"


def test_option_defaults_are_the_values_the_adapters_use():
    from frameflow.media.tts_local.identity import effective_speed, vizip_speed
    from frameflow.providers.translation_anthropic import ANTHROPIC_CAPABILITIES
    from frameflow.providers.translation_ollama import OLLAMA_CAPABILITIES
    from frameflow.providers.tts_f5 import F5_CAPABILITIES
    from frameflow.providers.tts_vizip import VIZIP_CAPABILITIES

    assert F5_CAPABILITIES.option_defaults == {"speed": "0.65"}
    assert effective_speed(F5_CAPABILITIES.option_defaults) == effective_speed({})
    assert VIZIP_CAPABILITIES.option_defaults == {"speed": "1.0"}
    assert vizip_speed(VIZIP_CAPABILITIES.option_defaults) == vizip_speed({})
    assert OLLAMA_CAPABILITIES.option_defaults == {"base_url": "http://127.0.0.1:11434"}
    assert ANTHROPIC_CAPABILITIES.option_defaults == {"effort": "medium"}
