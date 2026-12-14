"""Process-wide localization runtime: adapter registry, keychain and audio operations."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, field
from typing import cast

import httpx

from frameflow.db.repositories.localization import get_effective_provider_config
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.errors import ErrorCode, LocalModelMissing, LocalProviderUnavailable
from frameflow.logging.redaction import register_secret
from frameflow.media.localization.audio import AudioOps
from frameflow.providers.base import Translator, TTSProvider
from frameflow.providers.errors import ProviderNotConfigured
from frameflow.providers.registry import AdapterSpec, ProviderRegistry
from frameflow.security.keystore import KeyStore


def _default_timeout() -> httpx.Timeout:
    return httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)


@dataclass
class LocalizationRuntime:
    registry: ProviderRegistry
    keystore: KeyStore  # AppContext.keystore (R10)
    audio: AudioOps
    http_timeout: httpx.Timeout = field(default_factory=_default_timeout)
    _ollama_endpoints: set[str] = field(default_factory=set, init=False, repr=False)
    _endpoint_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def remember_ollama_endpoint(self, url: str) -> None:
        """Keep used frozen endpoints even when their provider settings change or disappear."""
        with self._endpoint_lock:
            self._ollama_endpoints.add(url)

    def ollama_endpoints(self) -> set[str]:
        with self._endpoint_lock:
            return set(self._ollama_endpoints)


_lock = threading.Lock()
_runtime: LocalizationRuntime | None = None


def configure_localization_runtime(runtime: LocalizationRuntime | None) -> None:
    global _runtime
    with _lock:
        _runtime = runtime


def localization_runtime_configured() -> bool:
    with _lock:
        return _runtime is not None


def current_localization_runtime() -> LocalizationRuntime:
    with _lock:
        if _runtime is None:
            raise RuntimeError("localization runtime not configured")
        return _runtime


def provider_key_name(provider_id: str) -> str:
    return f"provider:{provider_id}"


def adapter_spec_for(config: ProviderConfig, role: ProviderRole) -> AdapterSpec:
    """Validate role, adapter and option keys of an immutable non-secret config."""
    runtime = current_localization_runtime()
    if config.role != role:
        raise ProviderNotConfigured(provider_id=config.provider_id, reason="wrong_role")
    try:
        spec = runtime.registry.get(config.adapter)
    except KeyError:
        raise ProviderNotConfigured(
            provider_id=config.provider_id, reason="unknown_adapter"
        ) from None
    if spec.capabilities.role != role:
        raise ProviderNotConfigured(provider_id=config.provider_id, reason="wrong_role")
    if set(config.options) - set(spec.capabilities.option_keys) or (
        spec.validate_options is not None and spec.validate_options(config.options)
    ):
        raise ProviderNotConfigured(provider_id=config.provider_id, reason="invalid_options")
    return spec


def is_local_config(config: ProviderConfig) -> bool:
    """Whether the config's adapter is a registered local (keyless, unbilled) adapter."""
    try:
        spec = current_localization_runtime().registry.get(config.adapter)
    except KeyError:
        return False
    return spec.capabilities.local


def read_provider_key(provider_id: str) -> str | None:
    runtime = current_localization_runtime()
    try:
        secret = runtime.keystore.get(provider_key_name(provider_id))
    except Exception:  # noqa: BLE001 - an unreadable keychain entry is treated as missing
        return None
    if secret:
        register_secret(secret)
    return secret or None


def require_available(
    spec: AdapterSpec, config: ProviderConfig, *, model: str | None = None
) -> None:
    """Keyless local adapters: raise the user-actionable error when not ready."""
    if spec.availability is None:
        return
    state = spec.availability(config.model_copy(update={"model": model}) if model else config)
    if state.available:
        return
    details: dict[str, object] = {"provider_id": config.provider_id, "adapter": config.adapter}
    if state.reason == ErrorCode.LOCAL_MODEL_MISSING:
        raise LocalModelMissing(state.detail or "The local model is not installed", details=details)
    raise LocalProviderUnavailable(
        state.detail or "The local provider is not available", details=details
    )


def _build(config: ProviderConfig, role: ProviderRole) -> Translator | TTSProvider:
    spec = adapter_spec_for(config, role)
    if not spec.capabilities.requires_key:
        # Keyless local adapters: the keychain is never read.
        from frameflow.providers.translation_ollama import ADAPTER, base_url_of

        if config.adapter == ADAPTER:
            current_localization_runtime().remember_ollama_endpoint(base_url_of(config))
        return spec.build(config, "", current_localization_runtime().http_timeout)
    secret = read_provider_key(config.provider_id)
    if secret is None:
        raise ProviderNotConfigured(provider_id=config.provider_id, reason="key_missing")
    return spec.build(config, secret, current_localization_runtime().http_timeout)


def build_translator_for_config(config: ProviderConfig) -> Translator:
    """Build from a frozen config; only the credential is read from the current keychain."""
    return cast(Translator, _build(config, ProviderRole.translation))


def build_tts_for_config(config: ProviderConfig) -> TTSProvider:
    return cast(TTSProvider, _build(config, ProviderRole.tts))


def _config(conn: sqlite3.Connection, provider_id: str, role: ProviderRole) -> ProviderConfig:
    config = get_effective_provider_config(conn, provider_id, role)
    if config is None:
        raise ProviderNotConfigured(provider_id=provider_id, reason="unknown_provider")
    return config


def build_translator(
    conn: sqlite3.Connection, provider_id: str
) -> tuple[ProviderConfig, Translator]:
    config = _config(conn, provider_id, ProviderRole.translation)
    return config, build_translator_for_config(config)


def build_tts(conn: sqlite3.Connection, provider_id: str) -> tuple[ProviderConfig, TTSProvider]:
    config = _config(conn, provider_id, ProviderRole.tts)
    return config, build_tts_for_config(config)
