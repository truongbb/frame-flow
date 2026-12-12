import math
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import tzinfo
from typing import Literal

from frameflow.db.connection import Transaction
from frameflow.db.repositories.spend_limits import get_spend_limit
from frameflow.db.rows import get, insert, select, update
from frameflow.domain.enums import ProviderRequestStatus
from frameflow.domain.provider import ProviderRequest
from frameflow.domain.time import local_day_start_utc
from frameflow.domain.types import new_id
from frameflow.errors import (
    InvalidStateTransition,
    NotFound,
    SpendCapReached,
    SpendLimitUnset,
    SpendPriceUnknown,
    ValidationFailed,
)


@dataclass(frozen=True)
class RecoveryResult:
    not_sent_ids: list[str]
    outcome_unknown_ids: list[str]


def spend_usage(conn: sqlite3.Connection, provider: str, since_utc: str) -> float:
    return float(
        conn.execute(
            "SELECT COALESCE(SUM(reserved_cost),0) FROM provider_requests WHERE provider=? AND created_at>=? AND status IN ('prepared','sent','succeeded','failed','outcome_unknown')",
            (provider, since_utc),
        ).fetchone()[0]
    )


def reserve_provider_request(
    tx: Transaction,
    *,
    job_attempt_id: str,
    segment_id: str | None,
    provider: str,
    operation: str,
    request_hash: str,
    idempotency_key: str | None,
    reserved_cost: float | None,
    tz: tzinfo | None = None,
) -> ProviderRequest:
    if not tx.immediate:
        raise ValueError("Spend reservation requires an IMMEDIATE transaction")
    if reserved_cost is None:
        raise SpendPriceUnknown("Provider price is unknown")
    if not math.isfinite(reserved_cost) or reserved_cost < 0:
        raise ValidationFailed("Reservation must be finite and nonnegative")
    limit = get_spend_limit(tx.conn, provider)
    if limit is None:
        raise SpendLimitUnset("Spend limit is not configured")
    usage = spend_usage(tx.conn, provider, local_day_start_utc(tx.now, tz))
    if usage + reserved_cost > limit.daily_cap:
        raise SpendCapReached(
            "Daily spend cap reached",
            details={
                "provider": provider,
                "daily_cap": limit.daily_cap,
                "usage": usage,
                "requested": reserved_cost,
            },
        )
    p = ProviderRequest(
        id=new_id(),
        job_attempt_id=job_attempt_id,
        segment_id=segment_id,
        provider=provider,
        operation=operation,
        request_hash=request_hash,
        idempotency_key=idempotency_key,
        status=ProviderRequestStatus.prepared,
        reserved_cost=reserved_cost,
        created_at=tx.now_iso,
    )
    return insert(tx, "provider_requests", p)


def _get(tx: Transaction, request_id: str) -> ProviderRequest:
    p = get(tx.conn, "provider_requests", ProviderRequest, "id", request_id)
    if p is None:
        raise NotFound("Provider request not found")
    return p


def _transition(tx: Transaction, request_id: str, status: ProviderRequestStatus) -> ProviderRequest:
    p = _get(tx, request_id)
    allowed = {
        ProviderRequestStatus.prepared: {
            ProviderRequestStatus.sent,
            ProviderRequestStatus.not_sent,
        },
        ProviderRequestStatus.sent: {
            ProviderRequestStatus.not_sent,
            ProviderRequestStatus.succeeded,
            ProviderRequestStatus.failed,
            ProviderRequestStatus.outcome_unknown,
        },
    }
    if status not in allowed.get(p.status, set()):
        raise InvalidStateTransition("Invalid provider request transition")
    return update(
        tx,
        "provider_requests",
        p.model_copy(
            update={
                "status": status,
                "resolved_at": None if status == ProviderRequestStatus.sent else tx.now_iso,
            }
        ),
    )


def mark_provider_request_sent(tx: Transaction, request_id: str) -> ProviderRequest:
    return _transition(tx, request_id, ProviderRequestStatus.sent)


def mark_provider_request_not_sent(tx: Transaction, request_id: str) -> ProviderRequest:
    return _transition(tx, request_id, ProviderRequestStatus.not_sent)


def resolve_provider_request(
    tx: Transaction,
    request_id: str,
    *,
    status: Literal["succeeded", "failed"],
    response_artifact_id: str | None,
    response_hash: str | None,
) -> ProviderRequest:
    p = _transition(tx, request_id, ProviderRequestStatus(status))
    return update(
        tx,
        "provider_requests",
        p.model_copy(
            update={"response_artifact_id": response_artifact_id, "response_hash": response_hash}
        ),
    )


def mark_provider_request_outcome_unknown(tx: Transaction, request_id: str) -> ProviderRequest:
    return _transition(tx, request_id, ProviderRequestStatus.outcome_unknown)


def list_unresolved_provider_requests(
    conn: sqlite3.Connection,
    *,
    job_attempt_id: str | None = None,
    job_id: str | None = None,
    request_hash: str | None = None,
    provider: str | None = None,
) -> list[ProviderRequest]:
    where = ["status IN ('sent','outcome_unknown')", "acknowledged_at IS NULL"]
    args: list[object] = []
    if job_attempt_id is not None:
        where.append("job_attempt_id=?")
        args.append(job_attempt_id)
    if job_id is not None:
        where.append("job_attempt_id IN (SELECT id FROM job_attempts WHERE job_id=?)")
        args.append(job_id)
    if request_hash is not None:
        where.append("request_hash=?")
        args.append(request_hash)
    if provider is not None:
        where.append("provider=?")
        args.append(provider)
    return select(conn, "provider_requests", ProviderRequest, " AND ".join(where), args)


def acknowledge_provider_requests(tx: Transaction, request_ids: Sequence[str]) -> None:
    tx.conn.executemany(
        "UPDATE provider_requests SET acknowledged_at=? WHERE id=? AND status IN ('sent','outcome_unknown') AND acknowledged_at IS NULL",
        [(tx.now_iso, i) for i in request_ids],
    )


def recover_provider_requests_on_startup(tx: Transaction) -> RecoveryResult:
    requests = select(
        tx.conn, "provider_requests", ProviderRequest, "status IN ('prepared','sent')"
    )
    not_sent = [p.id for p in requests if p.status == ProviderRequestStatus.prepared]
    unknown = [p.id for p in requests if p.status == ProviderRequestStatus.sent]
    tx.conn.execute(
        "UPDATE provider_requests SET status='not_sent',resolved_at=? WHERE status='prepared'",
        (tx.now_iso,),
    )
    tx.conn.execute(
        "UPDATE provider_requests SET status='outcome_unknown',resolved_at=? WHERE status='sent'",
        (tx.now_iso,),
    )
    return RecoveryResult(not_sent, unknown)
