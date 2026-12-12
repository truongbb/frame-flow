"""Every paid provider call goes through the ProviderRequest ledger (canonical R20).

``run_provider_call`` reserves spend and publishes ``prepared`` -> ``sent`` in committed
transactions before the request is handed to the HTTP client, then classifies failures:
before the first byte -> ``not_sent`` (reservation released); a provider error response ->
``failed`` (reservation kept, it may be billed); anything else -> ``outcome_unknown``.
A request whose outcome is unknown is never resent without an explicit acknowledgement.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

from frameflow.db.connection import Database, Transaction
from frameflow.db.repositories.jobs import check_attempt_fence, get_job, get_job_attempt
from frameflow.db.repositories.provider_requests import (
    list_unresolved_provider_requests,
    mark_provider_request_not_sent,
    mark_provider_request_outcome_unknown,
    mark_provider_request_sent,
    reserve_provider_request,
    resolve_provider_request,
)
from frameflow.db.repositories.spend_limits import get_spend_limit
from frameflow.db.rows import get
from frameflow.domain.enums import ProviderRequestStatus
from frameflow.domain.hashing import sha256_bytes
from frameflow.domain.provider import ProviderRequest
from frameflow.errors import DependenciesStale, NotFound, SpendLimitUnset
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderOutcomeUnknown,
    ProviderResponseInvalid,
    ProviderUnreachable,
)
from frameflow.providers.http import TransportPhase, classify_transport_exception

log = logging.getLogger(__name__)

R = TypeVar("R")
Operation = Literal["translate", "translate_shorten", "tts"]


@dataclass(frozen=True)
class ProviderCallSpec:
    provider_id: str
    operation: Operation
    segment_id: str | None
    request_hash: str
    billing_units: float
    idempotency_key: str | None


@dataclass(frozen=True)
class SentCall(Generic[R]):
    request: ProviderRequest  # status == "sent"
    value: R


def idempotency_key_for(job_id: str, request_hash: str) -> str:
    return sha256_bytes(f"{job_id}:{request_hash}".encode())[:40]


def _status(db: Database, request_id: str) -> ProviderRequestStatus | None:
    row = get(db.connection(), "provider_requests", ProviderRequest, "id", request_id)
    return row.status if row else None


def _release(db: Database, request_id: str) -> None:
    """Best effort prepared -> not_sent; startup recovery does the same after a crash."""
    try:
        with db.transaction() as tx:
            mark_provider_request_not_sent(tx, request_id)
    except Exception:  # noqa: BLE001 - recovery converts a leftover prepared row
        log.warning("Could not release a prepared provider request; recovery will release it")


def run_provider_call(
    db: Database,
    *,
    attempt_id: str,
    spec: ProviderCallSpec,
    send: Callable[[], R],
    pre_send_validate: Callable[[Transaction], None] | None = None,
) -> SentCall[R]:
    # 1. Reserve (refusals propagate before any row exists).
    limit = get_spend_limit(db.connection(), spec.provider_id)
    if limit is None:
        raise SpendLimitUnset("Spend limit is not configured")
    cost = None if limit.unit_price is None else spec.billing_units * limit.unit_price
    with db.transaction() as tx:
        row = reserve_provider_request(
            tx,
            job_attempt_id=attempt_id,
            segment_id=spec.segment_id,
            provider=spec.provider_id,
            operation=spec.operation,
            request_hash=spec.request_hash,
            idempotency_key=spec.idempotency_key,
            reserved_cost=cost,
        )

    # 2. Transmission-time gate, then publish ``sent`` (committed before send()).
    conn = db.connection()
    attempt = get_job_attempt(conn, attempt_id)
    job = get_job(conn, attempt.job_id) if attempt else None
    if attempt is None or job is None:
        _release(db, row.id)
        raise NotFound("Job attempt not found")
    blocked = False
    stale: DependenciesStale | None = None
    try:
        with db.transaction() as tx:
            check_attempt_fence(
                tx.conn,
                job_id=job.id,
                attempt_id=attempt_id,
                input_snapshot_hash=job.input_snapshot_hash,
            )
            earlier = [
                p
                for p in list_unresolved_provider_requests(
                    tx.conn, provider=spec.provider_id, request_hash=spec.request_hash
                )
                if p.id != row.id
            ]
            if earlier:
                mark_provider_request_not_sent(tx, row.id)
                blocked = True
            else:
                if pre_send_validate is not None:
                    try:
                        pre_send_validate(tx)
                    except DependenciesStale as exc:
                        stale = exc
                if stale is not None:
                    mark_provider_request_not_sent(tx, row.id)
                else:
                    row = mark_provider_request_sent(tx, row.id)
    except Exception:
        _release(db, row.id)
        raise
    if blocked:
        raise ProviderOutcomeUnknown(
            "An earlier identical request has an unknown outcome; acknowledge it to resend"
        )
    if stale is not None:
        raise stale

    # 3. Send.
    try:
        value = send()
    except (ProviderHttpError, ProviderResponseInvalid):
        try:
            with db.transaction() as tx:
                resolve_provider_request(
                    tx, row.id, status="failed", response_artifact_id=None, response_hash=None
                )
        except Exception as exc:  # noqa: BLE001 - durable sent row stays unresolved
            raise ProviderOutcomeUnknown() from exc
        raise
    except Exception as exc:
        phase = classify_transport_exception(exc)
        if phase == TransportPhase.before_first_byte:
            try:
                with db.transaction() as tx:
                    mark_provider_request_not_sent(tx, row.id)
            except Exception as db_exc:  # noqa: BLE001 - sent stays durable and blocks resend
                raise ProviderOutcomeUnknown() from db_exc
            raise ProviderUnreachable() from exc
        _mark_unknown(db, row.id)
        raise ProviderOutcomeUnknown() from exc
    return SentCall(row, value)


def _mark_unknown(db: Database, request_id: str) -> None:
    try:
        with db.transaction() as tx:
            current = get(tx.conn, "provider_requests", ProviderRequest, "id", request_id)
            if current is not None and current.status == ProviderRequestStatus.sent:
                mark_provider_request_outcome_unknown(tx, request_id)
    except Exception:  # noqa: BLE001 - the durable sent row blocks resend until recovery
        log.warning("Could not persist an unknown provider outcome; it stays unresolved")


def record_provider_success(
    tx: Transaction, request_id: str, *, response_artifact_id: str | None, response_hash: str | None
) -> ProviderRequest:
    return resolve_provider_request(
        tx,
        request_id,
        status="succeeded",
        response_artifact_id=response_artifact_id,
        response_hash=response_hash,
    )


def record_provider_failure(db: Database, request_id: str) -> ProviderRequest:
    """sent -> failed in its own transaction (a known, possibly billed, bad response)."""
    with db.transaction() as tx:
        return resolve_provider_request(
            tx, request_id, status="failed", response_artifact_id=None, response_hash=None
        )


@contextmanager
def provider_response_commit(db: Database, call: SentCall[R]) -> Iterator[SentCall[R]]:
    """Guard the interval between a provider response and its durable success commit.

    On any Exception (including JobCancelled) while the request is still ``sent``, it becomes
    ``outcome_unknown`` (reservation retained) and ProviderOutcomeUnknown is raised. A row
    already committed as succeeded or failed is never demoted; the original error propagates.
    SystemExit and other hard deaths bypass this and leave ``sent`` for startup recovery.
    """
    try:
        yield call
    except Exception as exc:
        try:
            status = _status(db, call.request.id)
        except Exception:  # noqa: BLE001 - cannot read: the durable row is unresolved
            raise ProviderOutcomeUnknown() from exc
        if status in (ProviderRequestStatus.succeeded, ProviderRequestStatus.failed):
            raise
        if isinstance(exc, ProviderOutcomeUnknown):
            _mark_unknown(db, call.request.id)
            raise
        _mark_unknown(db, call.request.id)
        raise ProviderOutcomeUnknown() from exc
    status = _status(db, call.request.id)
    if status == ProviderRequestStatus.sent:
        _mark_unknown(db, call.request.id)
        raise ProviderOutcomeUnknown("The provider response was not recorded")
