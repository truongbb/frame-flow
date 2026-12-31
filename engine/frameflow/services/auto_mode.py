"""Persistent admission, retry budgets and lifecycle for unattended videos."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING

from frameflow.api.context import AppContext
from frameflow.db.repositories.auto_mode import get_settings, log_action, put_settings
from frameflow.db.repositories.projects import get_project
from frameflow.domain.auto_mode import (
    AutoModeActionView,
    AutoModeCounts,
    AutoModeItem,
    AutoModeSettings,
    AutoModeStatus,
)
from frameflow.domain.time import format_utc, parse_utc
from frameflow.services.project_folder import root_available

if TYPE_CHECKING:
    from frameflow.services.auto_mode_actions import AutoAction

log = logging.getLogger(__name__)
# Settings writes and automatic actions serialize within the single lock-owning engine.
_actions_lock = threading.RLock()


def read_status(ctx: AppContext) -> AutoModeStatus:
    with ctx.db.read() as conn:
        settings = get_settings(conn)
        rows = conn.execute(
            "SELECT * FROM auto_mode_items ORDER BY started_at,source_id"
        ).fetchall()
        items = [
            AutoModeItem(
                id=r["source_id"],
                source_id=r["source_id"],
                project_id=r["project_id"],
                state=r["status"],
                detail=r["detail"],
                started_at=r["started_at"],
                next_attempt_at=r["next_attempt_at"],
            )
            for r in rows
            if r["status"] != "done"
        ]
        counts = AutoModeCounts(
            running=sum(r["status"] == "active" for r in rows),
            queued=sum(r["status"] == "retry_wait" for r in rows),
            waiting_quota=sum(r["status"] == "quota_wait" for r in rows),
            gave_up=sum(r["status"] == "gave_up" for r in rows),
            needs_human=sum(r["status"] == "needs_human" for r in rows),
        )
        state_row = conn.execute("SELECT state_json FROM auto_mode WHERE id=1").fetchone()
        if state_row:
            counts.queued += int(json.loads(state_row[0]).get("queued", 0))
        actions = [
            AutoModeActionView(
                id=str(r["id"]),
                at=r["at"],
                project_id=r["project_id"],
                source_id=r["source_id"],
                action=r["action"],
                detail=r["detail"],
            )
            for r in conn.execute("SELECT * FROM auto_mode_log ORDER BY id DESC LIMIT 50")
        ]
        times = [
            r["next_attempt_at"]
            for r in rows
            if r["status"] == "quota_wait" and r["next_attempt_at"]
        ]
        return AutoModeStatus(
            settings=settings,
            counts=counts,
            items=items,
            recent_actions=actions,
            next_resume_at=min(times) if times else None,
        )


def save_settings(ctx: AppContext, settings: AutoModeSettings) -> AutoModeStatus:
    with _actions_lock:
        with ctx.db.transaction() as tx:
            previous = get_settings(tx.conn)
            put_settings(tx, settings)
            if settings != previous:
                log_action(tx, "settings_updated")
        return read_status(ctx)


def candidate_sources(ctx: AppContext) -> list[tuple[str, str]]:
    """Batch FIFO with durable insertion-order ties and offline projects excluded."""
    conn = ctx.db.connection()
    available: dict[str, bool] = {}
    result = []
    for row in conn.execute(
        "SELECT s.id,s.project_id FROM source_videos s LEFT JOIN batches b ON b.id=s.batch_id "
        "ORDER BY coalesce(b.created_at,s.created_at),coalesce(b.rowid,s.rowid),s.created_at,s.rowid"
    ).fetchall():
        project_id = row[1]
        if project_id not in available:
            project = get_project(conn, project_id)
            available[project_id] = project is not None and root_available(project)
        if available[project_id]:
            result.append((row[0], project_id))
    return result


def _set_item(
    ctx: AppContext,
    source_id: str,
    project_id: str,
    status: str,
    *,
    fingerprint: str,
    detail: str | None,
    next_at: str | None = None,
    action: str | None = None,
    increment: bool = False,
) -> None:
    with ctx.db.transaction() as tx:
        old = tx.conn.execute(
            "SELECT status,fingerprint FROM auto_mode_items WHERE source_id=?", (source_id,)
        ).fetchone()
        tx.conn.execute(
            "INSERT INTO auto_mode_items(source_id,project_id,status,started_at,updated_at,"
            "fingerprint,detail,next_attempt_at,last_action,attempts) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(source_id) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at,"
            "fingerprint=excluded.fingerprint,detail=excluded.detail,next_attempt_at=excluded.next_attempt_at,"
            "last_action=coalesce(excluded.last_action,auto_mode_items.last_action),"
            "attempts=auto_mode_items.attempts+excluded.attempts",
            (
                source_id,
                project_id,
                status,
                tx.now_iso,
                tx.now_iso,
                fingerprint,
                detail,
                next_at,
                action,
                int(increment),
            ),
        )
        if old is None or old[0] != status or old[1] != fingerprint or action is not None:
            log_action(
                tx, action or status, source_id=source_id, project_id=project_id, detail=detail
            )


class AutoModeWorker:
    def __init__(self, ctx: AppContext, *, interval_s: float = 5) -> None:
        self.ctx = ctx
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="frameflow-auto-mode", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=15)
            if self._thread.is_alive():
                raise RuntimeError("Automatic scheduler did not stop")
            self._thread = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                # Also supports takeover after the engine starts without the app-data lock.
                if self.ctx.worker_lock is not None:
                    self.tick()
            except Exception:  # noqa: BLE001 -- keep the background loop alive; never log secrets
                log.error("Automatic scheduler tick failed", exc_info=False)

    def tick(self) -> None:
        from frameflow.services.auto_mode_actions import next_action

        with _actions_lock:
            settings = get_settings(self.ctx.db.connection())
            if not settings.enabled:
                return
            now = self.ctx.clock.now()
            plans = []
            for source_id, project_id in candidate_sources(self.ctx):
                try:
                    action = next_action(
                        self.ctx,
                        source_id,
                        allow_connection_switch=settings.allow_connection_switch,
                        now=now,
                        time_limit_hours=settings.time_limit_hours,
                    )
                    plans.append((source_id, project_id, action))
                except Exception:  # noqa: BLE001 -- isolate broken videos without exposing errors
                    # A broken project/video must not starve unrelated projects.
                    log.error("Could not inspect automatic work source_id=%s", source_id)
            # Existing manual work is part of the same video cap.
            occupied = {sid for sid, _, action in plans if action.kind == "running"}
            conn = self.ctx.db.connection()
            occupied.update(
                row[0]
                for row in conn.execute(
                    "SELECT source_id FROM auto_mode_items WHERE status IN ('active','retry_wait','quota_wait')"
                )
            )
            occupied.intersection_update(sid for sid, _, _ in plans)
            queued = 0
            for source_id, project_id, action in plans:
                if self._stop.is_set():
                    return
                row = conn.execute(
                    "SELECT * FROM auto_mode_items WHERE source_id=?", (source_id,)
                ).fetchone()
                if action.kind in ("done", "cancelled", "needs_human", "give_up"):
                    if row is not None or action.kind != "done":
                        _set_item(
                            self.ctx,
                            source_id,
                            project_id,
                            "done"
                            if action.kind == "done"
                            else ("gave_up" if action.kind == "give_up" else "needs_human"),
                            fingerprint=action.fingerprint,
                            detail=action.detail,
                        )
                    occupied.discard(source_id)
                    continue
                if row is not None and row["status"] == "gave_up":
                    # A manual restart may still finish, but never replenishes the auto budget.
                    continue
                if source_id not in occupied and len(occupied) >= settings.max_concurrent_videos:
                    queued += 1
                    continue
                occupied.add(source_id)
                self._process(source_id, project_id, action, settings)
            with self.ctx.db.transaction() as tx:
                tx.conn.execute(
                    "UPDATE auto_mode SET state_json=? WHERE id=1",
                    (json.dumps({"queued": queued}),),
                )

    def _process(
        self,
        source_id: str,
        project_id: str,
        action: AutoAction,
        settings: AutoModeSettings,
    ) -> None:
        from frameflow.services.auto_mode_actions import apply_action

        ctx = self.ctx
        row = (
            ctx.db.connection()
            .execute("SELECT * FROM auto_mode_items WHERE source_id=?", (source_id,))
            .fetchone()
        )
        now = ctx.clock.now()
        if action.kind == "running":
            _set_item(
                ctx,
                source_id,
                project_id,
                "active",
                fingerprint=action.fingerprint,
                detail=action.detail,
            )
            return
        if row is not None and now - parse_utc(row["started_at"]) >= timedelta(
            hours=settings.time_limit_hours
        ):
            _set_item(
                ctx,
                source_id,
                project_id,
                "gave_up",
                fingerprint=action.fingerprint,
                detail="Automatic retry time limit reached",
            )
            return
        same = row is not None and row["fingerprint"] == action.fingerprint
        due = parse_utc(row["next_attempt_at"]) if same and row["next_attempt_at"] else None
        if row is not None and row["status"] == "retry_wait" and due and due > now:
            return
        if action.kind == "waiting_quota":
            if due is None:
                due = action.resume_at or now + timedelta(minutes=25)
                _set_item(
                    ctx,
                    source_id,
                    project_id,
                    "quota_wait",
                    fingerprint=action.fingerprint,
                    detail=action.detail,
                    next_at=format_utc(due),
                )
                return
            if due > now:
                return
            action = replace(action, kind="resume_quota", resume_at=None)
        elif action.kind in ("retry_job", "retry_ai", "resume_review"):
            if due is None:
                attempts = row["attempts"] if row else 0
                due = now + timedelta(seconds=min(60 * 2 ** min(attempts, 6), 1800))
                _set_item(
                    ctx,
                    source_id,
                    project_id,
                    "retry_wait",
                    fingerprint=action.fingerprint,
                    detail=action.detail,
                    next_at=format_utc(due),
                )
                return
            if due > now:
                return
        if row is None:
            # Admission and its wall-clock budget survive a crash after the side effect commits.
            _set_item(
                ctx,
                source_id,
                project_id,
                "active",
                fingerprint=action.fingerprint,
                detail=action.detail,
            )
        try:
            changed = apply_action(ctx, source_id, action)
        except Exception:  # noqa: BLE001 -- persist a retry without secret-bearing provider text
            # Never persist raw provider errors: they can include credentials or access URLs.
            attempts = row["attempts"] if row else 0
            due = now + timedelta(seconds=min(60 * 2 ** min(attempts, 6), 1800))
            _set_item(
                ctx,
                source_id,
                project_id,
                "retry_wait",
                fingerprint=action.fingerprint,
                detail="Automatic action failed; scheduled another attempt",
                next_at=format_utc(due),
                increment=True,
            )
            return
        if changed:
            _set_item(
                ctx,
                source_id,
                project_id,
                "active",
                fingerprint=action.fingerprint,
                detail=action.detail,
                action=action.kind,
                increment=True,
            )
        else:
            attempts = row["attempts"] if row else 0
            due = now + timedelta(seconds=min(60 * 2 ** min(attempts, 6), 1800))
            _set_item(
                ctx,
                source_id,
                project_id,
                "retry_wait",
                fingerprint=action.fingerprint,
                detail="Work changed before the automatic action; checking again later",
                next_at=format_utc(due),
                increment=True,
            )


def start_auto_mode_hook(ctx: AppContext) -> None:
    if not ctx.settings.run_job_worker or ctx.auto_mode_worker is not None:
        return
    ctx.auto_mode_worker = AutoModeWorker(ctx)
    ctx.auto_mode_worker.start()


def stop_auto_mode_hook(ctx: AppContext) -> None:
    if isinstance(ctx.auto_mode_worker, AutoModeWorker):
        ctx.auto_mode_worker.stop()
        ctx.auto_mode_worker = None
