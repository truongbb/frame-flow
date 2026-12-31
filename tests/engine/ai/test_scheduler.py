from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from frameflow.ai import runs
from frameflow.ai.contracts import AITurn
from frameflow.ai.coordinator import AICoordinator
from frameflow.ai.scheduler import AICoordinatorPool
from frameflow.api.context import AppContext
from frameflow.api.schemas.ai_runs import AIRunCreate
from frameflow.config import SidecarSettings
from frameflow.security.keystore import MemoryKeyStore


@pytest.fixture
def scheduler_context(app_db, app_data_dir, publisher, frozen_clock, project, make_source_video):
    ctx = AppContext(
        settings=SidecarSettings(app_data_dir, "t" * 32, ()),
        db=app_db,
        publisher=publisher,
        clock=frozen_clock,
        probes=None,
        keystore=MemoryKeyStore(),
    )
    with app_db.transaction() as tx:
        tx.conn.execute(
            "INSERT INTO ai_connections (id,label,provider,protocol,base_url,model,"
            "timeout_s,revision,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("connection", "Gemini", "gemini", "gemini_native", "https://example.com/v1beta", "model", 20, 1, tx.now_iso),
        )

    def create():
        source = make_source_video()
        return runs.create_run(
            ctx, project.id, source.id,
            AIRunCreate(connection_id="connection", expected_editor_revision=source.editor_revision),
        )

    return ctx, create


def _pool(ctx, generate, concurrency=2):
    return AICoordinatorPool(
        ctx, concurrency=concurrency,
        coordinator_factory=lambda app: AICoordinator(
            app, generate=generate, definitions=list,
            initial_context=lambda _ctx, run: [{"role": "user", "content": run["id"]}],
            check_completion=lambda *_: {"status": "pass"},
        ),
    )


def _wait_for(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "the AI scheduler did not make progress"
        threading.Event().wait(0.01)


def test_same_connection_requests_overlap_but_never_exceed_two(scheduler_context, project):
    ctx, create = scheduler_context
    views = [create() for _ in range(3)]
    entered = []
    release = threading.Event()
    lock = threading.Lock()
    active = maximum = 0

    def generate(_ctx, _connection, messages, *_args, **_kwargs):
        nonlocal active, maximum
        with lock:
            entered.append(messages[0]["content"])
            active += 1
            maximum = max(maximum, active)
        assert release.wait(3)
        with lock:
            active -= 1
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    pool = _pool(ctx, generate)
    pool.start()
    try:
        _wait_for(lambda: len(entered) == 2)
        assert maximum == 2
        assert len(set(entered)) == 2
        release.set()
        _wait_for(lambda: all(runs.get_run(ctx, project.id, v.id).state == "completed" for v in views))
        assert maximum == 2
        assert sorted(entered) == sorted(v.id for v in views)
    finally:
        release.set()
        pool.stop()


def test_one_run_is_not_claimed_twice_while_provider_is_blocked(scheduler_context, project):
    ctx, create = scheduler_context
    view = create()
    started = threading.Event()
    release = threading.Event()
    count = 0

    def generate(*_args, **_kwargs):
        nonlocal count
        count += 1
        started.set()
        assert release.wait(3)
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    pool = _pool(ctx, generate)
    pool.start()
    try:
        assert started.wait(2)
        assert runs.claim(ctx.db) is None
        release.set()
        _wait_for(lambda: runs.get_run(ctx, project.id, view.id).state == "completed")
        assert count == 1
    finally:
        release.set()
        pool.stop()


def test_cancel_fences_a_late_response_without_stopping_another_run(scheduler_context, project):
    ctx, create = scheduler_context
    cancelled, other = create(), create()
    started = set()
    release = threading.Event()

    def generate(_ctx, _connection, messages, *_args, **_kwargs):
        started.add(messages[0]["content"])
        assert release.wait(3)
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    pool = _pool(ctx, generate)
    pool.start()
    try:
        _wait_for(lambda: len(started) == 2)
        runs.cancel_run(ctx, project.id, cancelled.id)
        release.set()
        _wait_for(lambda: runs.get_run(ctx, project.id, other.id).state == "completed")
        assert runs.get_run(ctx, project.id, cancelled.id).state == "cancelled"
    finally:
        release.set()
        pool.stop()


def test_shutdown_fences_every_inflight_request(scheduler_context, project):
    ctx, create = scheduler_context
    views = [create(), create()]
    started = set()
    release = threading.Event()

    def generate(_ctx, _connection, messages, *_args, **_kwargs):
        started.add(messages[0]["content"])
        assert release.wait(6)
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    pool = _pool(ctx, generate)
    pool.start()
    try:
        _wait_for(lambda: len(started) == 2)
        pool.stop()
        for view in views:
            final = runs.get_run(ctx, project.id, view.id)
            assert (final.state, final.step) == ("queued", "request")
            assert final.turn_count == 1  # it may have been billed
        release.set()
        for worker in pool.workers:
            worker.thread.join(timeout=1)
        assert all(not worker.thread.is_alive() for worker in pool.workers)
        assert all(runs.get_run(ctx, project.id, view.id).state == "queued" for view in views)
    finally:
        release.set()
        pool.stop()


@pytest.mark.parametrize("concurrency", [1, 2])
def test_provider_batch_microbenchmark(scheduler_context, project, concurrency):
    """Measure local scheduling overhead around four fixed 200 ms provider responses."""
    ctx, create = scheduler_context
    views = [create() for _ in range(4)]
    active = maximum = calls = 0
    lock = threading.Lock()

    def generate(*_args, **_kwargs):
        nonlocal active, maximum, calls
        with lock:
            active += 1
            calls += 1
            maximum = max(maximum, active)
        threading.Event().wait(0.2)
        with lock:
            active -= 1
        return AITurn({"role": "assistant", "content": "done"}, [], {})

    pool = _pool(ctx, generate, concurrency)
    started = time.monotonic()
    pool.start()
    try:
        _wait_for(lambda: all(runs.get_run(ctx, project.id, v.id).state == "completed" for v in views))
        elapsed = time.monotonic() - started
        assert calls == 4 and maximum == concurrency
        print(f"AI scheduler: workers={concurrency} requests={calls} peak={maximum} elapsed_ms={elapsed * 1000:.1f}")
    finally:
        pool.stop()


class FakeCoordinator:
    def __init__(self, _ctx: Any, index: int, ready: list[threading.Event], release: threading.Event) -> None:
        self.index = index
        self.ready = ready
        self.release = release
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, name=f"fake-ai-{index}", daemon=True)

    def _run(self) -> None:
        self.ready[self.index].set()
        self.release.wait()

    def interrupt(self) -> bool:
        self.stopping.set()
        self.release.set()
        return True


def test_pool_starts_independent_workers_without_serializing_a_slow_request() -> None:
    ready = [threading.Event(), threading.Event()]
    release = threading.Event()
    created = 0

    def factory(ctx: Any) -> FakeCoordinator:
        nonlocal created
        worker = FakeCoordinator(ctx, created, ready, release)
        created += 1
        return worker

    pool = AICoordinatorPool(object(), concurrency=2, coordinator_factory=factory)  # type: ignore[arg-type]
    pool.start()
    assert all(event.wait(1) for event in ready), "the pool must not serialize model requests"
    pool.stop()
    assert all(worker.stopping.is_set() for worker in pool.workers)
    assert all(not worker.thread.is_alive() for worker in pool.workers)


def test_pool_stop_requests_all_workers_before_joining() -> None:
    ready = [threading.Event(), threading.Event()]
    release = threading.Event()
    created = 0

    def factory(ctx: Any) -> FakeCoordinator:
        nonlocal created
        worker = FakeCoordinator(ctx, created, ready, release)
        created += 1
        return worker

    pool = AICoordinatorPool(
        object(),
        concurrency=2,
        coordinator_factory=factory,  # type: ignore[arg-type]
    )
    pool.start()
    assert all(event.wait(1) for event in ready)
    pool.stop()
    assert all(worker.stopping.is_set() for worker in pool.workers)


@pytest.mark.parametrize("value", [0, 11, True, 1.0])
def test_pool_rejects_unbounded_or_non_integer_concurrency(value: object) -> None:
    with pytest.raises(ValueError, match="AI concurrency"):
        AICoordinatorPool(object(), concurrency=value)  # type: ignore[arg-type]


def test_pool_start_and_stop_are_idempotent() -> None:
    ready = [threading.Event()]
    release = threading.Event()
    pool = AICoordinatorPool(
        object(),
        concurrency=1,
        coordinator_factory=lambda ctx: FakeCoordinator(ctx, 0, ready, release),  # type: ignore[arg-type]
    )
    pool.start()
    pool.start()
    assert ready[0].wait(1)
    pool.stop()
    pool.stop()


def test_default_pool_has_ten_workers() -> None:
    pool = AICoordinatorPool(object())  # type: ignore[arg-type]
    assert len(pool.workers) == 10


def test_five_workers_never_take_the_same_run(scheduler_context):
    ctx, create = scheduler_context
    views = [create() for _ in range(5)]
    start = threading.Barrier(5)
    taken: list[str | None] = []

    def claim():
        start.wait(3)
        for _ in range(3):
            run = runs.claim(ctx.db)
            taken.append(run["id"] if run else None)

    threads = [threading.Thread(target=claim) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(t for t in taken if t) == sorted(v.id for v in views)


def test_shutdown_with_five_slow_requests_is_fast(scheduler_context, project):
    ctx, create = scheduler_context
    views = [create() for _ in range(5)]
    started = set()
    release = threading.Event()

    def generate(_ctx, _connection, messages, *_args, **_kwargs):
        started.add(messages[0]["content"])
        release.wait(20)
        return AITurn({"role": "assistant", "content": "late"}, [], {})

    pool = _pool(ctx, generate, 5)
    pool.start()
    try:
        _wait_for(lambda: len(started) == 5)
        begin = time.monotonic()
        pool.stop()
        assert time.monotonic() - begin < 4
        assert {runs.get_run(ctx, project.id, v.id).state for v in views} == {"queued"}
    finally:
        release.set()
        for worker in pool.workers:
            worker.thread.join(timeout=3)
