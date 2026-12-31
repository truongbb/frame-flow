"""Connection configuration and versioned OS keychain references."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from sqlite3 import Connection, IntegrityError, Row
from sqlite3 import Error as SqliteError
from threading import RLock
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from frameflow.api.context import AppContext
from frameflow.api.schemas.ai_connections import (
    AIConnectionCreate,
    AIConnectionUpdate,
    AIConnectionView,
    AIProtocol,
    ProbeStatus,
)
from frameflow.domain.time import format_utc
from frameflow.errors import (
    AIConnectionDisabled,
    ErrorCode,
    FrameFlowError,
    InvalidStateTransition,
    NotFound,
    RevisionConflict,
    ValidationFailed,
)

logger = logging.getLogger(__name__)
# Coherent config/key snapshots while settings mutations retire keychain entries.
_connection_lock = RLock()


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_base_url(value: str, protocol: AIProtocol) -> str:
    """Accept only an API path prefix on a credential-free HTTPS origin or HTTP loopback."""
    error = ValidationFailed(
        "Enter an HTTPS API base URL, or an HTTP loopback URL for a local server",
        field_errors={"base_url": ["Use an API prefix without credentials, query, or fragment"]},
    )
    if any(ord(char) <= 32 or ord(char) >= 127 for char in value) or any(
        char in value for char in ("\\", "?", "#", "@")
    ):
        raise error
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise error from None
    host = url.hostname
    if host is None or url.scheme not in ("https", "http") or port == 0:
        raise error
    if url.scheme == "http" and not is_loopback(host):
        raise error
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or ".." in host:
            raise error from None
    else:
        if address.is_unspecified or address.is_link_local or address.is_multicast:
            raise error
    path = url.path.rstrip("/")
    if path and any(
        not re.fullmatch(r"[A-Za-z0-9_~.-]+", segment) or segment in (".", "..")
        for segment in path.split("/")[1:]
    ):
        raise error
    if path.endswith(("/chat/completions", "/models")):
        raise ValidationFailed(
            "Enter the API base URL without the request endpoint",
            field_errors={"base_url": ["Remove the endpoint suffix"]},
        )
    if not path:
        path = "/v1beta" if protocol == "gemini_native" else "/v1"
    authority = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if url.scheme == "https" else 80):
        authority = f"{authority}:{port}"
    return urlunsplit((url.scheme, authority, path, "", ""))


def normalize_model(value: str, protocol: AIProtocol) -> str:
    if protocol == "gemini_native":
        value = value.removeprefix("models/")
    pattern = r"[A-Za-z0-9._-]+" if protocol == "gemini_native" else r"[A-Za-z0-9._:/@-]+"
    if value in (".", "..") or not re.fullmatch(pattern, value):
        raise ValidationFailed(
            "Enter a valid model ID", field_errors={"model": ["Invalid model ID"]}
        )
    return value


KEY_MASK = "••••"


def mask_key(api_key: str) -> str:
    """Enough of a key to recognise it; short keys show nothing of themselves."""
    return f"{api_key[:4]}{KEY_MASK}{api_key[-4:]}" if len(api_key) >= 20 else KEY_MASK


def validate_api_key(api_key: str) -> None:
    if not api_key or len(api_key) > 4096 or any(not 33 <= ord(char) <= 126 for char in api_key):
        raise ValidationFailed("Invalid API key", field_errors={"api_key": ["Invalid API key"]})


def require_key(base_url: str, key: str | None) -> None:
    """Only a server on this machine may be called without a key."""
    if not key and not is_loopback(urlsplit(base_url).hostname):
        raise FrameFlowError(
            ErrorCode.PROVIDER_AUTH_FAILED, "Set the connection API key", status_code=401
        )


def _row(conn: Connection, connection_id: str) -> Row:
    row: Row | None = conn.execute(
        "SELECT * FROM ai_connections WHERE id = ?", (connection_id,)
    ).fetchone()
    if row is None:
        raise NotFound("AI connection was deleted or does not exist")
    return row


def _view(row: Row) -> AIConnectionView:
    return AIConnectionView(
        id=row["id"],
        label=row["label"],
        provider=row["provider"],
        protocol=row["protocol"],
        base_url=row["base_url"],
        model=row["model"],
        timeout_s=row["timeout_s"],
        revision=row["revision"],
        enabled=bool(row["enabled"]),
        key_present=row["credential_ref"] is not None,
        key_hint=row["key_hint"] if row["credential_ref"] is not None else None,
        capabilities=json.loads(row["capabilities_json"]),
        probe_status=row["probe_status"],
        probe_detail=row["probe_detail"],
        updated_at=row["updated_at"],
    )


def _check_revision(row: Row, expected: int | None) -> None:
    if expected is not None and row["revision"] != expected:
        raise RevisionConflict("AI connection changed", current_revision=row["revision"])


def get_connection(ctx: AppContext, connection_id: str) -> AIConnectionView:
    return get_connection_in(ctx.db.connection(), connection_id)


def get_connection_in(conn: Connection, connection_id: str) -> AIConnectionView:
    return _view(_row(conn, connection_id))


def list_connections(ctx: AppContext) -> list[AIConnectionView]:
    rows = ctx.db.connection().execute("SELECT * FROM ai_connections ORDER BY label, id")
    return [_view(row) for row in rows]


def set_enabled(ctx: AppContext, connection_id: str, enabled: bool) -> AIConnectionView:
    """Turn a connection on or off without a new revision: runs pinned to it keep working."""
    with ctx.db.transaction() as tx:
        conn = tx.conn
        _row(conn, connection_id)
        conn.execute(
            "UPDATE ai_connections SET enabled=?, updated_at=? WHERE id=?",
            (int(enabled), format_utc(ctx.clock.now()), connection_id),
        )
        return _view(_row(conn, connection_id))


def require_enabled(connection: AIConnectionView) -> AIConnectionView:
    """A turned-off connection is never picked for a new AI run."""
    if getattr(connection, "enabled", True) is False:
        raise AIConnectionDisabled(connection.label)
    return connection


def create_connection(ctx: AppContext, body: AIConnectionCreate) -> AIConnectionView:
    values = body.model_dump()
    if "base_url" not in body.model_fields_set and body.protocol not in ("gemini_native",):
        raise ValidationFailed("Enter the compatibility endpoint base URL")
    values["base_url"] = normalize_base_url(body.base_url, body.protocol)
    values["model"] = normalize_model(body.model, body.protocol)
    values["id"] = str(uuid4())
    values["updated_at"] = format_utc(ctx.clock.now())
    with ctx.db.transaction() as tx:
        conn = tx.conn
        conn.execute(
            """INSERT INTO ai_connections
               (id, label, provider, protocol, base_url, model, timeout_s, revision, updated_at)
               VALUES (:id, :label, :provider, :protocol, :base_url, :model, :timeout_s, 1,
                       :updated_at)""",
            values,
        )
        return _view(_row(conn, values["id"]))


def _retire_credential(ctx: AppContext, ref: str | None) -> None:
    if ref is None:
        return
    try:
        ctx.keystore.delete(ref)
    except Exception:  # noqa: BLE001 - OS keychain backends raise different errors
        # The DB has already detached this immutable entry. Never log keychain exception data.
        logger.warning("Could not remove a detached AI credential from the keychain")


def update_connection(
    ctx: AppContext, connection_id: str, body: AIConnectionUpdate
) -> AIConnectionView:
    changes = body.model_dump(exclude_none=True, exclude={"expected_revision"})
    with _connection_lock:
        with ctx.db.transaction() as tx:
            conn = tx.conn
            row = _row(conn, connection_id)
            _check_revision(row, body.expected_revision)
            values = dict(row) | changes
            values["base_url"] = normalize_base_url(values["base_url"], values["protocol"])
            values["model"] = normalize_model(values["model"], values["protocol"])
            destination_changed = any(
                values[field] != row[field] for field in ("base_url", "protocol")
            )
            old_ref = row["credential_ref"] if destination_changed else None
            if destination_changed:
                values["credential_ref"] = values["key_hint"] = None
            conn.execute(
                """UPDATE ai_connections
                   SET label=:label, provider=:provider, protocol=:protocol, base_url=:base_url,
                       model=:model, timeout_s=:timeout_s, credential_ref=:credential_ref,
                       key_hint=:key_hint, revision=revision+1, capabilities_json='{}', probe_status='untested',
                       probe_detail=NULL,
                       updated_at=:updated_at WHERE id=:id""",
                values | {"updated_at": format_utc(ctx.clock.now())},
            )
            view = _view(_row(conn, connection_id))
        _retire_credential(ctx, old_ref)
        return view


def set_credential(
    ctx: AppContext, connection_id: str, api_key: str | None, expected_revision: int | None = None
) -> AIConnectionView:
    if api_key is not None:
        validate_api_key(api_key)
    with _connection_lock:
        new_ref = None
        try:
            with ctx.db.transaction() as tx:
                conn = tx.conn
                row = _row(conn, connection_id)
                _check_revision(row, expected_revision)
                old_ref = row["credential_ref"]
                if api_key is not None:
                    new_ref = f"ai-connection:{connection_id}:{uuid4()}"
                    try:
                        ctx.keystore.set(new_ref, api_key)
                    except Exception:  # noqa: BLE001 - OS keychain backends raise different errors
                        raise FrameFlowError(
                            ErrorCode.CREDENTIAL_UNREADABLE,
                            "The OS keychain could not save the API key",
                            status_code=409,
                        ) from None
                conn.execute(
                    """UPDATE ai_connections
                       SET credential_ref=?, key_hint=?, revision=revision+1,
                           capabilities_json='{}',
                           probe_status='untested', probe_detail=NULL, updated_at=? WHERE id=?""",
                    (
                        new_ref,
                        mask_key(api_key) if api_key is not None else None,
                        format_utc(ctx.clock.now()),
                        connection_id,
                    ),
                )
                view = _view(_row(conn, connection_id))
        except BaseException:
            _retire_credential(ctx, new_ref)
            raise
        _retire_credential(ctx, old_ref)
        return view


def delete_connection(
    ctx: AppContext, connection_id: str, expected_revision: int | None = None
) -> None:
    with _connection_lock:
        try:
            with ctx.db.transaction() as tx:
                conn = tx.conn
                row = _row(conn, connection_id)
                _check_revision(row, expected_revision)
                conn.execute("DELETE FROM ai_connections WHERE id = ?", (connection_id,))
        except IntegrityError:
            raise InvalidStateTransition(
                "An active dependency still references this connection"
            ) from None
        _retire_credential(ctx, row["credential_ref"])


def request_snapshot(
    ctx: AppContext, connection_id: str, expected_revision: int | None
) -> tuple[AIConnectionView, str | None]:
    with _connection_lock:
        row = _row(ctx.db.connection(), connection_id)
        _check_revision(row, expected_revision)
        connection = _view(row)
        ref = row["credential_ref"]
        try:
            key = ctx.keystore.get(ref) if ref else None
        except Exception:  # noqa: BLE001 - OS keychain backends raise different errors
            raise FrameFlowError(
                ErrorCode.PROVIDER_AUTH_FAILED,
                "Unlock the OS keychain or re-enter this API key",
                status_code=401,
            ) from None
        if ref and not key:
            raise FrameFlowError(
                ErrorCode.PROVIDER_AUTH_FAILED, "Set the connection API key", status_code=401
            )
        require_key(connection.base_url, key)
        if ref and key and connection.key_hint is None:
            connection = _remember_hint(ctx, connection, ref, key)
        return connection, key


def _remember_hint(
    ctx: AppContext, connection: AIConnectionView, ref: str, key: str
) -> AIConnectionView:
    """Fill in the hint of a key saved before hints existed (no revision bump: nothing changed)."""
    hint = mask_key(key)
    if not ctx.db.connection().in_transaction:
        try:
            with ctx.db.transaction() as tx:
                tx.conn.execute(
                    "UPDATE ai_connections SET key_hint=? WHERE id=? AND credential_ref=?",
                    (hint, connection.id, ref),
                )
        except (FrameFlowError, SqliteError):
            logger.warning("Could not save the hint of an AI credential")
    return connection.model_copy(update={"key_hint": hint})


def record_probe(
    ctx: AppContext,
    connection_id: str,
    revision: int,
    capabilities: dict[str, bool | None],
    status: ProbeStatus,
    detail: str | None = None,
) -> AIConnectionView:
    with ctx.db.transaction() as tx:
        conn = tx.conn
        _check_revision(_row(conn, connection_id), revision)
        conn.execute(
            "UPDATE ai_connections SET capabilities_json=?, probe_status=?, probe_detail=?, updated_at=? WHERE id=?",
            (
                json.dumps(capabilities),
                status,
                detail[:500] if detail else None,
                format_utc(ctx.clock.now()),
                connection_id,
            ),
        )
        return _view(_row(conn, connection_id))
