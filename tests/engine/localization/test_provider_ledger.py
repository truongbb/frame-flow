import httpx
import pytest
from frameflow.db.repositories.provider_requests import (
    list_unresolved_provider_requests,
    recover_provider_requests_on_startup,
    spend_usage,
)
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.db.rows import select
from frameflow.domain.provider import ProviderRequest, SpendLimit
from frameflow.domain.time import local_day_start_utc
from frameflow.errors import (
    DependenciesStale,
    SpendCapReached,
    SpendLimitUnset,
    SpendPriceUnknown,
)
from frameflow.jobs.handlers import JobCancelled
from frameflow.jobs.service import start_attempt
from frameflow.providers import ledger
from frameflow.providers.errors import (
    ProviderHttpError,
    ProviderOutcomeUnknown,
    ProviderResponseInvalid,
    ProviderUnreachable,
)
from frameflow.providers.http import make_http_client
from frameflow.providers.ledger import (
    ProviderCallSpec,
    idempotency_key_for,
    provider_response_commit,
    record_provider_failure,
    record_provider_success,
    run_provider_call,
)


@pytest.fixture
def day_start(frozen_clock):
    return local_day_start_utc(frozen_clock.now())


def spec(units=1.0, request_hash="a" * 64, provider="llm-test"):
    return ProviderCallSpec(
        provider_id=provider,
        operation="translate",
        segment_id=None,
        request_hash=request_hash,
        billing_units=units,
        idempotency_key=None,
    )


def rows(db):
    return select(db.connection(), "provider_requests", ProviderRequest)


def only_row(db):
    [r] = rows(db)
    return r


def failing_through_transport(exc):
    def handler(request):
        raise exc

    def send():
        client = make_http_client(
            timeout=httpx.Timeout(2.0), transport=httpx.MockTransport(handler)
        )
        client.post("https://provider.test/x", content=b"{}")

    return send


def ssl_handshake_connect_error():
    import ssl

    err = httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number")
    err.__cause__ = ssl.SSLError("wrong version number")
    return err


def test_success_leaves_sent_until_recorded_then_succeeded(
    app_db, attempt, configured_providers, day_start
):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=2.0), send=lambda: "ok")
    assert call.request.status == "sent" and call.value == "ok"
    with app_db.transaction() as tx:
        r = record_provider_success(
            tx, call.request.id, response_artifact_id=None, response_hash="ab" * 32
        )
    assert (
        r.status == "succeeded" and spend_usage(app_db.connection(), "llm-test", day_start) == 2.0
    )


def test_sent_is_committed_before_send_is_called(app_db, attempt, configured_providers):
    seen = []

    def send():
        import threading

        def look():
            from frameflow.db.connection import Database

            other = Database(app_db.path)
            with other.read() as conn:
                seen.extend(
                    r.status
                    for r in list_unresolved_provider_requests(conn, job_attempt_id=attempt.id)
                )
            other.close()

        t = threading.Thread(target=look)
        t.start()
        t.join()
        return "ok"

    run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=send)
    assert seen == ["sent"]


@pytest.mark.parametrize(
    "exc", [httpx.ConnectError("dns"), httpx.ConnectTimeout("t"), ssl_handshake_connect_error()]
)
def test_dns_connect_or_tls_failure_is_not_sent_and_releases_reservation(
    app_db, attempt, configured_providers, exc, day_start
):
    with pytest.raises(ProviderUnreachable):
        run_provider_call(
            app_db, attempt_id=attempt.id, spec=spec(units=5.0), send=failing_through_transport(exc)
        )
    assert only_row(app_db).status == "not_sent"
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 0.0


@pytest.mark.parametrize(
    "exc", [httpx.ReadTimeout("t"), httpx.WriteError("w"), httpx.RemoteProtocolError("closed")]
)
def test_failure_after_first_byte_is_outcome_unknown(
    app_db, attempt, configured_providers, exc, day_start
):
    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(
            app_db, attempt_id=attempt.id, spec=spec(units=5.0), send=failing_through_transport(exc)
        )
    assert only_row(app_db).status == "outcome_unknown"
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 5.0


def test_unclassifiable_exception_is_outcome_unknown(app_db, attempt, configured_providers):
    def send():
        raise ValueError("odd")

    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=send)
    assert only_row(app_db).status == "outcome_unknown"


def test_cancel_during_send_is_outcome_unknown(app_db, attempt, configured_providers):
    def send():
        raise JobCancelled()

    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=send)
    assert only_row(app_db).status == "outcome_unknown"


def test_prequeued_matching_unknown_request_blocks_before_send_across_jobs(
    app_db, attempt, configured_providers, make_job, day_start
):
    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(
            app_db,
            attempt_id=attempt.id,
            spec=spec(units=1.0),
            send=failing_through_transport(httpx.ReadTimeout("t")),
        )
    other_job = make_job(state="queued")
    with app_db.transaction() as tx:
        _, other = start_attempt(tx, other_job.id)
    calls = []
    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(
            app_db, attempt_id=other.id, spec=spec(units=1.0), send=lambda: calls.append(1)
        )
    assert calls == []
    assert sorted(r.status for r in rows(app_db)) == ["not_sent", "outcome_unknown"]
    # a different request hash is not blocked
    run_provider_call(
        app_db, attempt_id=other.id, spec=spec(request_hash="b" * 64), send=lambda: calls.append(1)
    )
    assert calls == [1]


def test_acknowledged_unknown_no_longer_blocks(app_db, attempt, configured_providers):
    from frameflow.db.repositories.provider_requests import acknowledge_provider_requests

    with pytest.raises(ProviderOutcomeUnknown):
        run_provider_call(
            app_db,
            attempt_id=attempt.id,
            spec=spec(),
            send=failing_through_transport(httpx.ReadTimeout("t")),
        )
    with app_db.transaction() as tx:
        acknowledge_provider_requests(tx, [only_row(app_db).id])
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "again")
    assert call.value == "again"


def test_pre_send_validation_stale_is_not_sent_and_releases(
    app_db, attempt, configured_providers, day_start
):
    calls = []

    def validate(tx):
        raise DependenciesStale("changed")

    with pytest.raises(DependenciesStale):
        run_provider_call(
            app_db,
            attempt_id=attempt.id,
            spec=spec(units=4.0),
            send=lambda: calls.append(1),
            pre_send_validate=validate,
        )
    assert calls == [] and only_row(app_db).status == "not_sent"
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 0.0


def test_fenced_attempt_never_sends(app_db, attempt, configured_providers):
    from frameflow.errors import AttemptFenceRejected
    from frameflow.jobs.service import cancel_job

    with app_db.transaction() as tx:
        cancel_job(tx, attempt.job_id)
    calls = []
    with pytest.raises(AttemptFenceRejected):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: calls.append(1))
    assert calls == [] and only_row(app_db).status == "not_sent"


@pytest.mark.parametrize("exc", [OSError("disk full"), JobCancelled(), ValueError("normalize")])
def test_response_commit_disk_error_or_cancel_persists_unknown_and_reservation(
    app_db, attempt, configured_providers, exc, day_start
):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=3.0), send=lambda: "ok")
    with pytest.raises(ProviderOutcomeUnknown), provider_response_commit(app_db, call):
        raise exc
    assert only_row(app_db).status == "outcome_unknown"
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 3.0


def test_response_commit_without_recording_becomes_unknown(app_db, attempt, configured_providers):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "ok")
    with pytest.raises(ProviderOutcomeUnknown), provider_response_commit(app_db, call):
        pass
    assert only_row(app_db).status == "outcome_unknown"


def test_response_commit_after_success_does_not_demote(app_db, attempt, configured_providers):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "ok")
    with pytest.raises(RuntimeError), provider_response_commit(app_db, call):
        with app_db.transaction() as tx:
            record_provider_success(
                tx, call.request.id, response_artifact_id=None, response_hash=None
            )
        raise RuntimeError("after commit")
    assert only_row(app_db).status == "succeeded"


def test_response_commit_known_semantic_failure_stays_failed_not_unknown(
    app_db, attempt, configured_providers, day_start
):
    from frameflow.errors import ErrorCode

    call = run_provider_call(
        app_db, attempt_id=attempt.id, spec=spec(units=2.0), send=lambda: "bad"
    )
    with pytest.raises(ProviderResponseInvalid), provider_response_commit(app_db, call):
        record_provider_failure(app_db, call.request.id)
        raise ProviderResponseInvalid(ErrorCode.TRANSLATION_RESPONSE_INVALID, reason="missing")
    assert (
        only_row(app_db).status == "failed"
        and list_unresolved_provider_requests(app_db.connection()) == []
    )
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 2.0


def test_response_commit_system_exit_leaves_sent(app_db, attempt, configured_providers):
    call = run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "ok")
    with pytest.raises(SystemExit), provider_response_commit(app_db, call):
        raise SystemExit("killed")
    assert only_row(app_db).status == "sent"


def test_provider_error_response_is_failed_and_keeps_reservation(
    app_db, attempt, configured_providers, day_start
):
    def send():
        raise ProviderHttpError(500)

    with pytest.raises(ProviderHttpError):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(units=2.5), send=send)
    assert only_row(app_db).status == "failed"
    assert spend_usage(app_db.connection(), "llm-test", day_start) == 2.5


def test_rate_limit_is_failed_with_rate_limited_code(app_db, attempt, configured_providers):
    def send():
        raise ProviderHttpError(429, retry_after_s=2.0)

    with pytest.raises(ProviderHttpError) as e:
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=send)
    assert e.value.code == "PROVIDER_RATE_LIMITED" and only_row(app_db).status == "failed"


def test_spend_cap_reached_inserts_nothing_and_never_sends(app_db, attempt, configured_providers):
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="llm-test",
                billing_unit="1k_tokens",
                unit_price=1.0,
                daily_cap=3.0,
                updated_at=tx.now_iso,
            ),
        )
    calls = []
    with pytest.raises(SpendCapReached):
        run_provider_call(
            app_db, attempt_id=attempt.id, spec=spec(units=5.0), send=lambda: calls.append(1)
        )
    assert calls == [] and rows(app_db) == []


def test_unknown_price_refused_without_row(app_db, attempt):
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="llm-test",
                billing_unit="u",
                unit_price=None,
                daily_cap=3.0,
                updated_at=tx.now_iso,
            ),
        )
    with pytest.raises(SpendPriceUnknown):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "x")
    assert rows(app_db) == []


def test_missing_spend_limit_refused_with_limit_unset(app_db, attempt):
    with pytest.raises(SpendLimitUnset):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "x")
    assert rows(app_db) == []


def test_crash_between_reserve_and_sent_recovers_to_not_sent(
    app_db, attempt, configured_providers, monkeypatch
):
    def die(tx, request_id):
        raise SystemExit("killed")

    monkeypatch.setattr(ledger, "mark_provider_request_sent", die)
    with pytest.raises(SystemExit):
        run_provider_call(app_db, attempt_id=attempt.id, spec=spec(), send=lambda: "x")
    row = only_row(app_db)
    assert row.status == "prepared"
    with app_db.transaction() as tx:
        rec = recover_provider_requests_on_startup(tx)
    assert rec.not_sent_ids == [row.id]


def test_idempotency_key_is_stable_per_job_and_request():
    assert (
        idempotency_key_for("j", "h")
        == idempotency_key_for("j", "h")
        != idempotency_key_for("j2", "h")
    )
    assert len(idempotency_key_for("j", "h")) == 40
