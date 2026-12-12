import sqlite3

import pytest
from frameflow.db.repositories.provider_requests import *
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.domain.provider import SpendLimit
from frameflow.errors import (
    InvalidStateTransition,
    SpendCapReached,
    SpendLimitUnset,
    SpendPriceUnknown,
)


def setup_limit(app_db, attempt):
    with app_db.transaction() as tx:
        put_spend_limit(
            tx,
            SpendLimit(
                provider="tts",
                billing_unit="kchar",
                unit_price=0.5,
                daily_cap=10,
                updated_at=tx.now_iso,
            ),
        )


def reserve(app_db, attempt, cost=2):
    with app_db.transaction() as tx:
        return reserve_provider_request(
            tx,
            job_attempt_id=attempt.id,
            segment_id=None,
            provider="tts",
            operation="voice",
            request_hash="a" * 64,
            idempotency_key=None,
            reserved_cost=cost,
        )


def test_reservation_refusals_insert_nothing(app_db, attempt):
    with pytest.raises(SpendPriceUnknown), app_db.transaction() as tx:
        reserve_provider_request(
            tx,
            job_attempt_id=attempt.id,
            segment_id=None,
            provider="tts",
            operation="voice",
            request_hash="a" * 64,
            idempotency_key=None,
            reserved_cost=None,
        )
    with pytest.raises(SpendLimitUnset):
        reserve(app_db, attempt)
    assert app_db.connection().execute("SELECT count(*) FROM provider_requests").fetchone()[0] == 0


def test_cap_atomic_and_not_sent_releases(app_db, attempt):
    setup_limit(app_db, attempt)
    a = reserve(app_db, attempt, 6)
    with pytest.raises(SpendCapReached):
        reserve(app_db, attempt, 5)
    with app_db.transaction() as tx:
        mark_provider_request_not_sent(tx, a.id)
    assert spend_usage(app_db.connection(), "tts", "2026-12-11T00:00:00.000Z") == 0


def test_sent_failure_keeps_reserved_and_transitions(app_db, attempt):
    setup_limit(app_db, attempt)
    a = reserve(app_db, attempt, 4)
    with app_db.transaction() as tx:
        mark_provider_request_sent(tx, a.id)
        resolve_provider_request(
            tx, a.id, status="failed", response_artifact_id=None, response_hash=None
        )
    assert spend_usage(app_db.connection(), "tts", "2026-12-11T00:00:00.000Z") == 4
    with pytest.raises(InvalidStateTransition), app_db.transaction() as tx:
        mark_provider_request_sent(tx, a.id)


def test_startup_recovery(app_db, attempt):
    setup_limit(app_db, attempt)
    a = reserve(app_db, attempt, 2)
    b = reserve(app_db, attempt, 3)
    with app_db.transaction() as tx:
        mark_provider_request_sent(tx, b.id)
    with app_db.transaction() as tx:
        r = recover_provider_requests_on_startup(tx)
    assert r.not_sent_ids == [a.id] and r.outcome_unknown_ids == [b.id]
    assert spend_usage(app_db.connection(), "tts", "2026-12-11T00:00:00.000Z") == 3


def test_activation_switches_one(app_db):
    from frameflow.db.repositories.tool_installs import (
        activate_tool_install,
        get_active_tool_install,
        insert_tool_install,
    )
    from frameflow.domain.tools import ToolInstall
    from frameflow.domain.types import new_id

    with app_db.transaction() as tx:
        insert_tool_install(
            tx,
            ToolInstall(
                id=new_id(),
                tool="yt-dlp",
                version="1",
                sha256="a" * 64,
                path="tools/a",
                installed_at=tx.now_iso,
                is_active=True,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            insert_tool_install(
                tx,
                ToolInstall(
                    id=new_id(),
                    tool="yt-dlp",
                    version="2",
                    sha256="b" * 64,
                    path="tools/b",
                    installed_at=tx.now_iso,
                    is_active=True,
                ),
            )
    with app_db.transaction() as tx:
        b = insert_tool_install(
            tx,
            ToolInstall(
                id=new_id(),
                tool="yt-dlp",
                version="2",
                sha256="b" * 64,
                path="tools/b",
                installed_at=tx.now_iso,
                is_active=False,
            ),
        )
        activate_tool_install(tx, "yt-dlp", b.id)
    assert get_active_tool_install(app_db.connection(), "yt-dlp").id == b.id


def test_reservation_is_atomic_under_concurrency(app_db, attempt):
    from concurrent.futures import ThreadPoolExecutor

    setup_limit(app_db, attempt)

    def work(_):
        try:
            reserve(app_db, attempt, 2)
            return True
        except SpendCapReached:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(work, range(8)))
    assert sum(results) == 5
    assert spend_usage(app_db.connection(), "tts", "2026-12-11T00:00:00.000Z") == 10


@pytest.mark.parametrize("job_state", ["failed", "cancelled", "waiting_review"])
@pytest.mark.parametrize("request_state", ["sent", "outcome_unknown"])
def test_retry_acknowledges_unresolved_old_attempts(app_db, make_job, job_state, request_state):
    from frameflow.db.repositories.jobs import list_job_attempts
    from frameflow.domain.enums import JobAttemptState, JobState
    from frameflow.errors import AcknowledgementRequired
    from frameflow.jobs.service import cancel_job, retry_job, transition_job

    job = make_job(state="running")
    a = list_job_attempts(app_db.connection(), job.id)[0]
    setup_limit(app_db, a)
    request = reserve(app_db, a, 2)
    with app_db.transaction() as tx:
        mark_provider_request_sent(tx, request.id)
        if request_state == "outcome_unknown":
            mark_provider_request_outcome_unknown(tx, request.id)
        if job_state == "cancelled":
            cancel_job(tx, job.id)
        else:
            transition_job(tx, job.id, JobState(job_state), attempt_state=JobAttemptState.failed)
    with pytest.raises(AcknowledgementRequired), app_db.transaction() as tx:
        retry_job(tx, job.id, acknowledge_possible_charge=False)
    with app_db.transaction() as tx:
        queued = retry_job(tx, job.id, acknowledge_possible_charge=True)
    assert queued.active_attempt_id is None and queued.finished_at is None
    assert list_unresolved_provider_requests(app_db.connection(), job_id=job.id) == []
    assert (
        app_db.connection()
        .execute("SELECT acknowledged_at FROM provider_requests WHERE id=?", (request.id,))
        .fetchone()[0]
    )
    if request_state == "sent":
        with app_db.transaction() as tx:
            resolve_provider_request(
                tx, request.id, status="succeeded", response_artifact_id=None, response_hash=None
            )
        assert (
            app_db.connection()
            .execute("SELECT acknowledged_at FROM provider_requests WHERE id=?", (request.id,))
            .fetchone()[0]
        )
    assert spend_usage(app_db.connection(), "tts", "2026-12-11T00:00:00.000Z") == 2


def test_source_credential_upsert_and_result(app_db):
    from frameflow.db.repositories.source_credentials import (
        delete_source_credential,
        list_source_credentials,
        record_credential_result,
        upsert_source_credential,
    )
    from frameflow.domain.credentials import SourceCredential
    from frameflow.domain.enums import Platform

    with app_db.transaction() as tx:
        credential = SourceCredential(
            platform="bilibili",
            kind="cookies_txt",
            encrypted_path="credentials/bilibili.enc",
            imported_at=tx.now_iso,
        )
        upsert_source_credential(tx, credential)
        upsert_source_credential(tx, credential)
        failed = record_credential_result(
            tx, Platform.bilibili, success=False, failure_code="SOURCE_AUTH_REQUIRED"
        )
    assert failed.status == "failing" and failed.last_failure_code == "SOURCE_AUTH_REQUIRED"
    with app_db.transaction() as tx:
        working = record_credential_result(tx, Platform.bilibili, success=True)
    assert working.last_success_at and working.status == "working"
    assert len(list_source_credentials(app_db.connection())) == 1
    with app_db.transaction() as tx:
        assert delete_source_credential(tx, Platform.bilibili).platform == "bilibili"
