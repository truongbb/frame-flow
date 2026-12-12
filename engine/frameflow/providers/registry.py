"""Adapter registry: maps a provider_settings.adapter name to a builder and capabilities."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

from frameflow.domain.localization import ProviderConfig
from frameflow.providers.base import AdapterCapabilities, Translator, TTSProvider

AdapterBuilder = Callable[[ProviderConfig, str, httpx.Timeout], Translator | TTSProvider]
# Returns field errors keyed by option name (empty when valid).
OptionValidator = Callable[[Mapping[str, str]], dict[str, list[str]]]


@dataclass(frozen=True)
class AdapterSpec:
    adapter: str
    capabilities: AdapterCapabilities
    build: AdapterBuilder  # (config, secret, timeout)
    validate_options: OptionValidator | None = None


class ProviderRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, AdapterSpec] = {}

    def register(self, spec: AdapterSpec) -> None:
        self._specs[spec.adapter] = spec

    def get(self, adapter: str) -> AdapterSpec:
        return self._specs[adapter]  # KeyError -> callers raise ProviderNotConfigured

    def adapters(self) -> list[AdapterSpec]:
        return [self._specs[k] for k in sorted(self._specs)]


def default_registry() -> ProviderRegistry:
    """Default candidates (Task 0 may replace them): Anthropic translation, Azure TTS."""
    import importlib

    registry = ProviderRegistry()
    for module, name in (
        ("frameflow.providers.translation_anthropic", "ANTHROPIC_ADAPTER_SPEC"),
        ("frameflow.providers.tts_azure", "AZURE_ADAPTER_SPEC"),
    ):
        try:
            spec = getattr(importlib.import_module(module), name)
        except ModuleNotFoundError:
            continue
        registry.register(spec)
    return registry
