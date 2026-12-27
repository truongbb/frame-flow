"""Adapter registry: maps a provider_settings.adapter name to a builder and capabilities."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx

from frameflow.domain.localization import ProviderConfig
from frameflow.providers.base import (
    AdapterCapabilities,
    ProviderAvailability,
    Translator,
    TTSProvider,
)

AdapterBuilder = Callable[[ProviderConfig, str, httpx.Timeout], Translator | TTSProvider]
# Returns field errors keyed by option name (empty when valid).
OptionValidator = Callable[[Mapping[str, str]], dict[str, list[str]]]
AvailabilityCheck = Callable[[ProviderConfig], ProviderAvailability]
# (config, model tag) -> content digest of the weights the tag names right now.
DigestResolver = Callable[[ProviderConfig, str], str]


@dataclass(frozen=True)
class AdapterSpec:
    adapter: str
    capabilities: AdapterCapabilities
    build: AdapterBuilder  # (config, secret, timeout)
    validate_options: OptionValidator | None = None
    # Keyless local adapters report readiness instead of a key (R2-2).
    availability: AvailabilityCheck | None = None
    # Daemon-hosted local models: the digest frozen at the first attempt.
    model_digest: DigestResolver | None = None


class ProviderRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, AdapterSpec] = {}

    def register(self, spec: AdapterSpec) -> None:
        self._specs[spec.adapter] = spec

    def get(self, adapter: str) -> AdapterSpec:
        return self._specs[adapter]  # KeyError -> callers raise ProviderNotConfigured

    def adapters(self) -> list[AdapterSpec]:
        return [self._specs[k] for k in sorted(self._specs)]

    def narration_adapters(self) -> list[AdapterSpec]:
        """Return the registered TTS adapters without changing registry state.

        Recap voice selection deliberately uses this read-only view.  It does not
        expose provider credentials or mutate the localization registry.
        """
        from frameflow.domain.localization import ProviderRole

        return [spec for spec in self.adapters() if spec.capabilities.role == ProviderRole.tts]


def default_registry() -> ProviderRegistry:
    """Paid candidates (Anthropic translation, Azure TTS) and the free local adapters."""
    from frameflow.providers import (
        translation_anthropic,
        translation_ollama,
        tts_azure,
        tts_f5,
        tts_vieneu,
        tts_vizip,
    )

    registry = ProviderRegistry()
    registry.register(translation_anthropic.ANTHROPIC_ADAPTER_SPEC)
    registry.register(tts_azure.AZURE_ADAPTER_SPEC)
    registry.register(translation_ollama.OLLAMA_ADAPTER_SPEC)
    registry.register(tts_f5.F5_ADAPTER_SPEC)
    registry.register(tts_vizip.VIZIP_ADAPTER_SPEC)
    registry.register(tts_vieneu.VIENEU_ADAPTER_SPEC)
    return registry
