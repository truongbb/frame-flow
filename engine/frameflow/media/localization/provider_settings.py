"""Provider settings service behind the /settings/providers routes (keys via M2's KeyStore)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from frameflow.api.schemas.localization import (
    ProviderCredentialState,
    ProviderSettingsPut,
    ProviderSettingsResponse,
    ProviderSettingsView,
)
from frameflow.db.repositories.localization import (
    delete_spend_limit,
    get_provider_config,
    insert_provider_config_if_missing,
    list_provider_configs,
    replace_provider_configs,
)
from frameflow.db.repositories.provider_requests import spend_usage
from frameflow.db.repositories.spend_limits import get_spend_limit, put_spend_limit
from frameflow.domain.localization import ProviderConfig
from frameflow.domain.provider import SpendLimit
from frameflow.domain.time import local_day_start_utc
from frameflow.errors import ErrorCode, FrameFlowError, NotFound, ValidationFailed
from frameflow.logging.redaction import register_secret
from frameflow.media.models.catalog import VIENEU_MODEL_ID, VIZIP_MODEL_ID
from frameflow.media.tts_local.identity import VIZIP_ADAPTER
from frameflow.providers.base import ProviderAvailability
from frameflow.providers.registry import AdapterSpec
from frameflow.providers.runtime import current_localization_runtime, provider_key_name

if TYPE_CHECKING:
    from frameflow.api.context import AppContext
    from frameflow.db.connection import Database

OLLAMA_ADAPTER = "ollama_local"
F5_ADAPTER = "f5_local"
DEFAULT_OLLAMA_MODEL = "qwen3:8b"
DEFAULT_F5_MODEL = "f5-tts-vi-vivoice"
VIZIP_PROVIDER_ID = "vizip"


def seed_default_providers(db: Database) -> list[str]:
    """Insert each missing default local provider by ID; existing rows are never touched."""
    from frameflow.domain.localization import (
        DEFAULT_TRANSLATION_PROVIDER_ID,
        DEFAULT_TTS_PROVIDER_ID,
        ProviderRole,
    )

    seeded: list[str] = []
    with db.transaction() as tx:
        for provider_id, role, adapter, model in (
            (
                DEFAULT_TRANSLATION_PROVIDER_ID,
                ProviderRole.translation,
                OLLAMA_ADAPTER,
                DEFAULT_OLLAMA_MODEL,
            ),
            (DEFAULT_TTS_PROVIDER_ID, ProviderRole.tts, F5_ADAPTER, DEFAULT_F5_MODEL),
            (VIZIP_PROVIDER_ID, ProviderRole.tts, VIZIP_ADAPTER, VIZIP_MODEL_ID),
            ("vieneu", ProviderRole.tts, "vieneu_local", VIENEU_MODEL_ID),
        ):
            config = ProviderConfig(
                provider_id=provider_id,
                role=role,
                adapter=adapter,
                model=model,
                options={},
                updated_at=tx.now_iso,
            )
            if insert_provider_config_if_missing(tx, config):
                seeded.append(provider_id)
    return seeded


def _key_present(provider_id: str) -> bool:
    try:
        value = current_localization_runtime().keystore.get(provider_key_name(provider_id))
    except Exception:  # noqa: BLE001 - an unreadable keychain entry reads as absent
        return False
    if value:
        register_secret(value)
    return bool(value)


def _availability(spec: AdapterSpec, config: ProviderConfig) -> ProviderAvailability | None:
    if spec.availability is None:
        return None
    try:
        return spec.availability(config)
    except Exception:  # noqa: BLE001 - a failing probe reads as unavailable
        return ProviderAvailability(
            available=False, reason=ErrorCode.LOCAL_PROVIDER_UNAVAILABLE, detail="Probe failed"
        )


def provider_settings_view(ctx: AppContext) -> ProviderSettingsResponse:
    runtime = current_localization_runtime()
    conn = ctx.db.connection()
    day_start = local_day_start_utc(ctx.clock.now())
    views = []
    for config in list_provider_configs(conn):
        try:
            spec = runtime.registry.get(config.adapter)
        except KeyError:
            continue  # adapter no longer available; settings stay stored but are not offered
        keyless = not spec.capabilities.requires_key
        limit = None if spec.capabilities.local else get_spend_limit(conn, config.provider_id)
        views.append(
            ProviderSettingsView(
                provider_id=config.provider_id,
                role=config.role,
                adapter=config.adapter,
                model=config.model,
                options=dict(config.options),
                unit_price=limit.unit_price if limit else None,
                daily_cap=limit.daily_cap if limit else None,
                billing_unit=spec.capabilities.billing_unit,
                key_present=False if keyless else _key_present(config.provider_id),
                capabilities=spec.capabilities,
                usage_today=spend_usage(conn, config.provider_id, day_start),
                availability=_availability(spec, config),
            )
        )
    return ProviderSettingsResponse(
        providers=views,
        adapters={spec.adapter: spec.capabilities for spec in runtime.registry.adapters()},
    )


def replace_provider_settings(ctx: AppContext, body: ProviderSettingsPut) -> list[str]:
    """Replace visible configs and spend limits, retaining unavailable adapters omitted by GET."""
    runtime = current_localization_runtime()
    errors: dict[str, list[str]] = {}
    specs: dict[str, AdapterSpec] = {}
    seen: set[str] = set()
    for i, item in enumerate(body.providers):
        path = f"providers.{i}"
        if item.provider_id in seen:
            errors.setdefault(f"{path}.provider_id", []).append("Duplicate provider ID")
        seen.add(item.provider_id)
        try:
            spec = runtime.registry.get(item.adapter)
        except KeyError:
            errors.setdefault(f"{path}.adapter", []).append("Unknown adapter")
            continue
        specs[item.provider_id] = spec
        if spec.capabilities.role != item.role:
            errors.setdefault(f"{path}.role", []).append(
                f"Adapter {item.adapter} provides {spec.capabilities.role.value}"
            )
        unknown = sorted(set(item.options) - set(spec.capabilities.option_keys))
        for key in unknown:
            errors.setdefault(f"{path}.options.{key}", []).append("Unknown option")
        if spec.capabilities.local:
            # Local adapters never bill: no price, no cap, no SpendLimit row.
            for name in ("unit_price", "daily_cap"):
                if getattr(item, name) is not None:
                    errors.setdefault(f"{path}.{name}", []).append(
                        "Local providers have no price or cap"
                    )
        if not unknown and spec.validate_options is not None:
            for key, messages in spec.validate_options(item.options).items():
                errors.setdefault(f"{path}.options.{key}", []).extend(messages)
    if errors:
        raise ValidationFailed("Check the provider settings", field_errors=errors)
    with ctx.db.transaction() as tx:
        # GET cannot represent these rows. Read them under the same transaction so a save
        # cannot delete their config, spend limit or key, or reuse a hidden provider ID.
        hidden: list[ProviderConfig] = []
        for config in list_provider_configs(tx.conn):
            try:
                runtime.registry.get(config.adapter)
            except KeyError:
                hidden.append(config)
        hidden_ids = {config.provider_id for config in hidden}
        for i, item in enumerate(body.providers):
            if item.provider_id in hidden_ids:
                errors.setdefault(f"providers.{i}.provider_id", []).append(
                    "Provider ID is reserved by an unavailable adapter"
                )
        if errors:
            raise ValidationFailed("Check the provider settings", field_errors=errors)
        configs = [
            ProviderConfig(
                provider_id=item.provider_id,
                role=item.role,
                adapter=item.adapter,
                model=item.model,
                options=dict(item.options),
                updated_at=tx.now_iso,
            )
            for item in body.providers
        ] + hidden
        removed = replace_provider_configs(tx, configs)
        for item in body.providers:
            if item.daily_cap is None:
                delete_spend_limit(tx, item.provider_id)
            else:
                put_spend_limit(
                    tx,
                    SpendLimit(
                        provider=item.provider_id,
                        billing_unit=specs[item.provider_id].capabilities.billing_unit,
                        unit_price=item.unit_price,
                        daily_cap=item.daily_cap,
                        updated_at=tx.now_iso,
                    ),
                )
        for provider_id in removed:
            delete_spend_limit(tx, provider_id)
    for provider_id in removed:
        runtime.keystore.delete(provider_key_name(provider_id))
    return removed


def _require_provider(ctx: AppContext, provider_id: str) -> None:
    config = get_provider_config(ctx.db.connection(), provider_id)
    if config is None:
        raise NotFound("Provider not found")
    try:
        spec = current_localization_runtime().registry.get(config.adapter)
    except KeyError:
        return
    if not spec.capabilities.requires_key:
        raise FrameFlowError(
            ErrorCode.VALIDATION_FAILED,
            "This provider runs locally and uses no key",
            status_code=409,
            details={"provider_id": provider_id, "reason": "keyless_adapter"},
        )


def put_provider_credential(
    ctx: AppContext, provider_id: str, value: str
) -> ProviderCredentialState:
    _require_provider(ctx, provider_id)
    register_secret(value)
    current_localization_runtime().keystore.set(provider_key_name(provider_id), value)
    return ProviderCredentialState(provider_id=provider_id, key_present=True)


def delete_provider_credential(ctx: AppContext, provider_id: str) -> ProviderCredentialState:
    _require_provider(ctx, provider_id)
    current_localization_runtime().keystore.delete(provider_key_name(provider_id))
    return ProviderCredentialState(provider_id=provider_id, key_present=False)
