"""Free local translation through the user's Ollama daemon (adapter ``ollama_local``).

Only the loopback daemon is ever contacted (``make_loopback_client``). Every call of a job runs
on a job-owned alias ``frameflow-<job_id>`` copied from the tag whose digest was frozen at the
first attempt, and the alias digest is re-checked before each call: a re-pull of the tag
mid-job can never change the executed weights (R2-5). A mismatch is ``DEPENDENCIES_STALE``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any

import httpx

from frameflow.domain.hashing import canonical_json, sha256_bytes
from frameflow.domain.localization import ProviderConfig, ProviderRole
from frameflow.errors import (
    DependenciesStale,
    ErrorCode,
    LocalModelMissing,
    LocalProviderUnavailable,
)
from frameflow.media.local_resources import LocalResourcePolicy, local_resources
from frameflow.providers.base import (
    AdapterCapabilities,
    ProviderAvailability,
    TranslatedItem,
    TranslationRequest,
    TranslationResponse,
)
from frameflow.providers.errors import ProviderResponseInvalid
from frameflow.providers.loopback import NotLoopback, make_loopback_client, require_loopback_url
from frameflow.providers.registry import AdapterSpec

log = logging.getLogger(__name__)

ADAPTER = "ollama_local"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:8b"
ALIAS_PREFIX = "frameflow-"
KEEP_ALIVE = "60s"
NUM_CTX = 8192
SEED = 42
PROBE_TIMEOUT = httpx.Timeout(2.0)
CONTROL_TIMEOUT = httpx.Timeout(connect=2.0, read=60.0, write=10.0, pool=2.0)
CHAT_TIMEOUT = httpx.Timeout(connect=2.0, read=600.0, write=30.0, pool=2.0)

OLLAMA_CAPABILITIES = AdapterCapabilities(
    role=ProviderRole.translation,
    billing_unit="none",
    supports_idempotency_key=False,
    option_keys=["base_url"],
    option_defaults={"base_url": DEFAULT_BASE_URL},
    default_model=DEFAULT_MODEL,
    voices=[],
    max_segments_per_request=30,
    local=True,
    requires_key=False,
)

INSTALL_HINT = "Install Ollama from ollama.com, start it, then run: ollama pull {model}"


def validate_ollama_options(options: Mapping[str, str]) -> dict[str, list[str]]:
    base_url = options.get("base_url")
    if base_url is None:
        return {}
    try:
        require_loopback_url(base_url)
    except NotLoopback as exc:
        return {"base_url": [str(exc)]}
    return {}


def base_url_of(config: ProviderConfig) -> str:
    return config.options.get("base_url", DEFAULT_BASE_URL)


def model_of(config: ProviderConfig, model: str | None = None) -> str:
    return model or config.model or DEFAULT_MODEL


def alias_for(job_id: str) -> str:
    return f"{ALIAS_PREFIX}{job_id}"


def _canonical_name(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def _unavailable(detail: str) -> LocalProviderUnavailable:
    return LocalProviderUnavailable(f"Ollama is not reachable: {detail}")


class OllamaDaemon:
    """Thin client for the daemon endpoints FrameFlow uses (no response body is logged)."""

    def __init__(self, base_url: str | None = None) -> None:
        self._base_url = base_url

    @property
    def base_url(self) -> str:
        return self._base_url or DEFAULT_BASE_URL

    def _request(
        self, method: str, path: str, *, timeout: httpx.Timeout, body: object | None = None
    ) -> httpx.Response:
        try:
            with make_loopback_client(self.base_url, timeout=timeout) as client:
                return client.request(method, path, json=body)
        except NotLoopback as exc:
            raise LocalProviderUnavailable(str(exc)) from None
        except httpx.TimeoutException:
            raise _unavailable("the request timed out") from None
        except httpx.HTTPError as exc:
            raise _unavailable(type(exc).__name__) from None

    def version(self) -> str:
        response = self._request("GET", "/api/version", timeout=PROBE_TIMEOUT)
        if response.status_code != 200:
            raise _unavailable(f"HTTP {response.status_code}")
        return str(response.json().get("version", ""))

    def tags(self, *, timeout: httpx.Timeout = CONTROL_TIMEOUT) -> dict[str, str]:
        """Installed model name -> digest (names canonicalised with ``:latest``)."""
        response = self._request("GET", "/api/tags", timeout=timeout)
        if response.status_code != 200:
            raise _unavailable(f"HTTP {response.status_code}")
        models = response.json().get("models") or []
        return {
            _canonical_name(str(m.get("name") or m.get("model"))): str(m.get("digest", ""))
            for m in models
            if isinstance(m, dict) and (m.get("name") or m.get("model"))
        }

    def digest(self, model: str) -> str:
        found = self.tags().get(_canonical_name(model))
        if not found:
            raise LocalModelMissing(INSTALL_HINT.format(model=model))
        return found

    def copy(self, source: str, destination: str) -> None:
        response = self._request(
            "POST",
            "/api/copy",
            timeout=CONTROL_TIMEOUT,
            body={"source": source, "destination": destination},
        )
        if response.status_code == 404:
            raise LocalModelMissing(INSTALL_HINT.format(model=source))
        if response.status_code != 200:
            raise _unavailable(f"copy answered HTTP {response.status_code}")

    def delete(self, name: str) -> None:
        response = self._request(
            "DELETE", "/api/delete", timeout=CONTROL_TIMEOUT, body={"model": name}
        )
        if response.status_code not in (200, 404):
            raise _unavailable(f"delete answered HTTP {response.status_code}")

    def loaded(self) -> list[str]:
        response = self._request("GET", "/api/ps", timeout=PROBE_TIMEOUT)
        if response.status_code != 200:
            return []
        return [
            str(m.get("name") or m.get("model"))
            for m in response.json().get("models") or []
            if isinstance(m, dict) and (m.get("name") or m.get("model"))
        ]

    def unload(self, name: str) -> None:
        self._request(
            "POST",
            "/api/generate",
            timeout=CONTROL_TIMEOUT,
            body={"model": name, "keep_alive": 0},
        )

    def unload_all(self) -> None:
        for name in self.loaded():
            self.unload(name)

    def chat(self, body: dict[str, object]) -> httpx.Response:
        return self._request("POST", "/api/chat", timeout=CHAT_TIMEOUT, body=body)


def ollama_availability(config: ProviderConfig) -> ProviderAvailability:
    daemon = OllamaDaemon(base_url_of(config))
    model = model_of(config)
    try:
        daemon.version()
        installed = daemon.tags(timeout=PROBE_TIMEOUT)
    except LocalProviderUnavailable:
        return ProviderAvailability(
            available=False,
            reason=ErrorCode.LOCAL_PROVIDER_UNAVAILABLE,
            detail=INSTALL_HINT.format(model=model),
        )
    if _canonical_name(model) not in installed:
        return ProviderAvailability(
            available=False,
            reason=ErrorCode.LOCAL_MODEL_MISSING,
            detail=f"Run: ollama pull {model}",
        )
    return ProviderAvailability(available=True)


def ollama_model_digest(config: ProviderConfig, model: str) -> str:
    return OllamaDaemon(base_url_of(config)).digest(model_of(config, model))


def user_payload(request: TranslationRequest) -> bytes:
    data = request.model_dump(mode="json")
    keys = (
        "mode",
        "source_language",
        "target_language",
        "glossary",
        "context_before",
        "items",
        "context_after",
    )
    return canonical_json({k: data[k] for k in keys})


def chat_body(request: TranslationRequest, model: str) -> dict[str, object]:
    from frameflow.media.localization.translation import SUPPORTED_PROMPT_REVISIONS
    from frameflow.providers.translation_anthropic import TRANSLATION_SCHEMA

    schema: dict[str, Any] = deepcopy(TRANSLATION_SCHEMA)
    translations = schema["properties"]["translations"]
    translations["minItems"] = translations["maxItems"] = len(request.items)
    if request.items:
        translations["items"]["properties"]["id"]["enum"] = [
            item.segment_id for item in request.items
        ]
    return {
        "model": model,
        "stream": False,
        "think": False,
        "format": schema,
        "keep_alive": KEEP_ALIVE,
        "options": {"temperature": 0, "seed": SEED, "num_ctx": NUM_CTX},
        "messages": [
            {"role": "system", "content": SUPPORTED_PROMPT_REVISIONS[request.prompt_revision]},
            {"role": "user", "content": user_payload(request).decode("utf-8")},
        ],
    }


def _invalid(reason: str) -> ProviderResponseInvalid:
    return ProviderResponseInvalid(ErrorCode.TRANSLATION_RESPONSE_INVALID, reason=reason)


def parse_chat(response: httpx.Response) -> tuple[list[TranslatedItem], str, str | None]:
    try:
        data: Any = response.json()
        text = data["message"]["content"]
        parsed = json.loads(text)
    except (ValueError, KeyError, TypeError):
        raise _invalid("not_json") from None
    rows = parsed.get("translations") if isinstance(parsed, dict) else None
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("text"), str)
        for r in rows
    ):
        raise _invalid("not_json")
    items = [TranslatedItem(segment_id=r["id"], text=r["text"]) for r in rows]
    return items, str(text), data.get("model") if isinstance(data.get("model"), str) else None


class OllamaTranslator:
    capabilities = OLLAMA_CAPABILITIES

    def __init__(
        self,
        config: ProviderConfig,
        *,
        policy: Callable[[], LocalResourcePolicy] = local_resources,
    ) -> None:
        self._config = config
        self._daemon = OllamaDaemon(base_url_of(config))
        self._policy = policy
        self._bound: dict[str, tuple[str, str]] = {}  # job_id -> (alias, digest)
        self._active: str | None = None

    def billing_units(self, request: TranslationRequest) -> float:
        return 0.0  # local: never billed

    # -- job pinning (R2-5) ------------------------------------------------------------------

    def bind_job(self, job_id: str, model: str, digest: str) -> None:
        """Ensure ``frameflow-<job_id>`` exists and names exactly the frozen digest."""
        alias = alias_for(job_id)
        installed = self._daemon.tags()
        current = installed.get(_canonical_name(alias))
        if current is None:
            tag = model_of(self._config, model)
            if installed.get(_canonical_name(tag)) != digest:
                raise DependenciesStale(
                    "The local model changed since this job started; request a new job",
                    details={"model": tag},
                )
            self._daemon.copy(tag, alias)
            current = self._daemon.tags().get(_canonical_name(alias))
        if current != digest:
            raise DependenciesStale(
                "The local model changed since this job started; request a new job",
                details={"model": alias},
            )
        self._bound[job_id] = (alias, digest)
        self._active = job_id

    def release_job(self, job_id: str) -> None:
        self._bound.pop(job_id, None)
        if self._active == job_id:
            self._active = None
        try:
            self._daemon.unload(alias_for(job_id))
            self._daemon.delete(alias_for(job_id))
        except Exception:
            log.debug("Could not delete the Ollama job alias", exc_info=True)

    # -- translation ---------------------------------------------------------------------------

    def _target(self, request: TranslationRequest) -> str:
        model = model_of(self._config, request.model)
        if self._active is None:
            if request.model_digest is not None and self._daemon.digest(model) != (
                request.model_digest
            ):
                raise DependenciesStale("The local model changed; request a new job")
            return model
        alias, digest = self._bound[self._active]
        if request.model_digest is not None and request.model_digest != digest:
            raise DependenciesStale("The request was frozen for another model digest")
        if self._daemon.tags().get(_canonical_name(alias)) != digest:
            raise DependenciesStale("The local model changed during this job")
        return alias

    def translate(
        self, request: TranslationRequest, *, idempotency_key: str | None
    ) -> TranslationResponse:
        target = self._target(request)
        # Hold arbitration across the complete daemon request, not just setup.
        def model_loaded() -> bool:
            return _canonical_name(target) in {_canonical_name(name) for name in self._daemon.loaded()}

        with self._policy().ollama_scope(model_loaded=model_loaded):
            response = self._daemon.chat(chat_body(request, target))
        if response.status_code == 404:
            raise LocalModelMissing(
                INSTALL_HINT.format(model=model_of(self._config, request.model))
            )
        if response.status_code != 200:
            raise LocalProviderUnavailable(f"Ollama answered HTTP {response.status_code}")
        items, text, reported = parse_chat(response)
        return TranslationResponse(
            items=items,
            body_sha256=sha256_bytes(text.encode("utf-8")),
            model_reported=reported,
        )


def _build(config: ProviderConfig, secret: str, timeout: httpx.Timeout) -> OllamaTranslator:
    return OllamaTranslator(config)


OLLAMA_ADAPTER_SPEC = AdapterSpec(
    adapter=ADAPTER,
    capabilities=OLLAMA_CAPABILITIES,
    build=_build,
    validate_options=validate_ollama_options,
    availability=ollama_availability,
    model_digest=ollama_model_digest,
)


def sweep_job_aliases(live_job_ids: set[str], base_url: str | None = None) -> list[str]:
    """Delete ``frameflow-*`` aliases whose job is not live; a missing daemon is a no-op."""
    daemon = OllamaDaemon(base_url)
    try:
        names = daemon.tags(timeout=PROBE_TIMEOUT)
    except LocalProviderUnavailable:
        return []
    removed: list[str] = []
    for name in names:
        if not name.startswith(ALIAS_PREFIX):
            continue
        job_id = name[len(ALIAS_PREFIX) :].split(":", 1)[0]
        if job_id in live_job_ids:
            continue
        try:
            daemon.delete(name)
            removed.append(name)
        except LocalProviderUnavailable:
            break
    return removed
