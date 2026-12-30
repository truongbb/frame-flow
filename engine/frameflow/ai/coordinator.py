"""Durable model/tool loop, scheduled independently of the media worker."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from frameflow.ai import retry, runs
from frameflow.ai.evidence_batches import consume_batch, select_batch
from frameflow.db.repositories.jobs import get_job
from frameflow.errors import AttemptFenceRejected, ErrorCode, FrameFlowError, ValidationFailed

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)
_MAX_CALLS_PER_TURN = 8
_MAX_MEDIA_PER_TURN = 14_000_000
_EVIDENCE_TOOLS = {"get_frames", "get_audio_excerpt"}


def _repeated_evidence(messages: list[dict[str, Any]]) -> bool:
    """Detect two mostly repeated evidence turns, independent of frame batching."""
    seen: set[str] = set()
    repeats = 0
    for message in messages:
        if message.get("evidence_batch_summary"):
            continue
        if message.get("role") != "assistant":
            continue
        calls = message.get("tool_calls") or []
        only_evidence = bool(calls) and all(c["name"] in _EVIDENCE_TOOLS for c in calls)
        if not only_evidence:
            # Content edits and reviews start a fresh phase where refetching is legitimate.
            seen.clear()
            repeats = 0
            continue
        keys: set[str] = set()
        for call in calls:
            args = call["arguments"]
            timestamps = args.get("timestamps_ms")
            if call["name"] == "get_frames" and isinstance(timestamps, list) and timestamps:
                for timestamp in timestamps:
                    keys.add(json.dumps(
                        [call["name"], {**args, "timestamps_ms": [timestamp]}], sort_keys=True
                    ))
            else:
                keys.add(json.dumps([call["name"], args], sort_keys=True))
        # A handful of new timestamps must not hide a loop over the same source media.
        mostly_repeated = len(keys & seen) * 4 >= len(keys) * 3
        repeats = repeats + 1 if mostly_repeated else 0
        seen.update(keys)
    return repeats >= 2


def _accumulate_usage(totals: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
    result = dict(totals)
    for key, amount in usage.items():
        if type(amount) is int and amount >= 0:
            result[key] = result.get(key, 0) + amount
    return result


_SOURCE_CONTEXT_MARK = "CURRENT SOURCE CONTEXT:\n"

_EVIDENCE_BLOCKED_NOTICE = (
    "Repeated requests for the same evidence made no content progress. "
    "Source frame/audio fetching is disabled for this turn. Use the evidence "
    "already supplied to save supported findings/corrections in a batch, or "
    "request_review explaining what cannot be interpreted. Do not fabricate "
    "observations or pass reviews without evidence."
)

_GATEWAY_MESSAGE = "The API endpoint is temporarily unavailable"


def _retry_kind(error: FrameFlowError) -> str | None:
    """The automatic-retry class of a provider error; None when the user must decide."""
    details = error.details or {}
    if error.code == ErrorCode.PROVIDER_UNREACHABLE and details.get("auto_retry") is not False:
        return retry.UNREACHABLE
    if error.code == ErrorCode.PROVIDER_RATE_LIMITED and details.get("auto_retry") is not False:
        return retry.RATE_LIMITED
    if error.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN and details.get("not_processed") is True:
        return retry.GATEWAY
    return None


def _without_retry(current: dict[str, Any]) -> dict[str, Any]:
    """Changes that drop a stale "Retrying..." wait from a run requeued by a shutdown."""
    checkpoint = current["checkpoint"]
    if "auto_retry" not in checkpoint and not current.get("error_detail"):
        return {}
    checkpoint.pop("auto_retry", None)
    return {"checkpoint": checkpoint, "error_detail": None}


class AICoordinator:
    def __init__(
        self,
        ctx: AppContext,
        *,
        generate: Callable[..., Any] | None = None,
        dispatch: Callable[..., Any] | None = None,
        definitions: Callable[..., Any] | None = None,
        initial_context: Callable[..., Any] | None = None,
        check_completion: Callable[..., Any] | None = None,
    ) -> None:
        self.ctx = ctx
        self.generate = generate
        self.dispatch = dispatch
        self.definitions = definitions
        self.initial_context = initial_context
        self.check_completion = check_completion
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="frameflow-ai", daemon=True)
        self._active: dict[str, Any] | None = None
        self._active_lock = threading.Lock()

    def _checkpoint(self, run: dict[str, Any], **changes: Any) -> dict[str, Any]:
        with self.ctx.db.transaction() as tx:
            return runs.update_step(tx, run, **changes)

    def _next(self, run: dict[str, Any], step: str, **changes: Any) -> dict[str, Any]:
        return self._checkpoint(run, state="queued", step=step, **changes)

    def _pause(self, run: dict[str, Any], detail: str, **changes: Any) -> None:
        self._checkpoint(
            run,
            state="waiting_review",
            error_detail=detail,
            **changes,
        )

    def _initialize(self, run: dict[str, Any]) -> None:
        if self.initial_context is None:
            from frameflow.ai.tools import initial_context
        else:
            initial_context = self.initial_context
        checkpoint = run["checkpoint"]
        checkpoint["messages"] = initial_context(self.ctx, run)
        self._next(run, "request", checkpoint=checkpoint)

    def _request(self, run: dict[str, Any]) -> None:
        if run["turn_count"] >= run["max_turns"]:
            self._pause(run, "The AI run exhausted its model turn limit.", step="review_required")
            return
        if self.generate is None:
            from frameflow.ai.runtime import generate_turn
        else:
            generate_turn = self.generate
        if self.definitions is None:
            from frameflow.ai.tools import tool_definitions
        else:
            tool_definitions = self.definitions

        checkpoint = run["checkpoint"]
        definitions = tool_definitions()
        checkpoint["evidence_loop_blocked"] = _repeated_evidence(checkpoint["messages"])
        if checkpoint["evidence_loop_blocked"]:
            definitions = [d for d in definitions if d["name"] not in _EVIDENCE_TOOLS]
            # An automatic retry runs this step again on the saved checkpoint: add the notice once.
            last = checkpoint["messages"][-1] if checkpoint["messages"] else None
            if not (last and last.get("content") == _EVIDENCE_BLOCKED_NOTICE):
                checkpoint["messages"].append(
                    {"role": "user", "content": _EVIDENCE_BLOCKED_NOTICE}
                )
        try:
            request_messages, selected_media, more_media = select_batch(checkpoint["messages"])
        except ValidationFailed as error:
            self._pause(run, error.message, step="review_required")
            return
        if more_media:
            definitions = []
        elif checkpoint.get("evidence_batch_count"):
            request_messages.append({
                "role": "user",
                "content": "This is the final pending evidence batch. Combine its media with "
                "the saved observations from earlier batches and continue the workflow. "
                "Earlier observations cover only their identified samples; retain uncertainty.",
            })
        self._checkpoint(
            run,
            step="request_inflight",
            turn_count=run["turn_count"] + 1,
            checkpoint=checkpoint,
            error_detail=None,  # a retry is under way: drop its "Retrying in ..." note
        )
        request_options = {"expected_revision": run["connection_revision"]}
        if checkpoint.get("request_timeout_s") is not None:
            request_options["timeout_s"] = checkpoint["request_timeout_s"]
        result = generate_turn(
            self.ctx,
            run["connection_id"],
            request_messages,
            definitions,
            **request_options,
        )
        # A successful request ends any run of automatic retries.
        checkpoint.pop("auto_retry", None)
        if more_media:
            observation = result.assistant_message.get("content")
            if (result.tool_calls or not isinstance(observation, str)
                    or not observation.strip() or len(observation) > 8000):
                self._pause(
                    run, "The model did not return text observations for this evidence batch. "
                    "Pending media is kept; no requested tools were executed.",
                    step="review_required", usage=_accumulate_usage(run["usage"], result.usage),
                )
                return
            consume_batch(checkpoint["messages"], selected_media)
            checkpoint["messages"].append({
                "role": "assistant", "content": observation, "evidence_batch_summary": True,
            })
            checkpoint["evidence_batch_count"] = checkpoint.get("evidence_batch_count", 0) + 1
            self._next(run, "request", checkpoint=checkpoint,
                       usage=_accumulate_usage(run["usage"], result.usage))
            return
        consume_batch(checkpoint["messages"], selected_media)
        checkpoint.pop("evidence_batch_count", None)
        checkpoint["messages"].append(result.assistant_message)
        # Run the first calls; the rest get a "deferred" result so the model can re-issue them
        # next turn instead of the whole response (and its paid turn) being discarded.
        checkpoint["calls"] = result.tool_calls[:_MAX_CALLS_PER_TURN]
        checkpoint["deferred_calls"] = result.tool_calls[_MAX_CALLS_PER_TURN:]
        checkpoint["call_index"] = 0
        checkpoint["media_messages"] = []
        checkpoint["tool_failures"] = []
        self._next(
            run,
            "tool" if result.tool_calls else "gate",
            checkpoint=checkpoint,
            usage=_accumulate_usage(run["usage"], result.usage),
        )

    def _dispatch(
        self, run: dict[str, Any], name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if self.dispatch is None:
            from frameflow.ai.tools import dispatch_tool
        else:
            dispatch_tool = self.dispatch
        if run["job_id"]:
            job = get_job(self.ctx.db.connection(), run["job_id"])
            if (
                job is None
                or job.project_id != run["project_id"]
                or job.source_video_id != run["source_id"]
            ):
                return {"status": "error", "issues": [{"code": "media_job_missing"}]}
        prior_result = runs.tool_receipt(self.ctx.db.connection(), run)
        if prior_result is not None:
            return prior_result
        return dispatch_tool(self.ctx, run, name, arguments)

    def _tool(self, run: dict[str, Any]) -> None:
        checkpoint = run["checkpoint"]
        index = checkpoint["call_index"]
        call = checkpoint["calls"][index]
        command_id = runs.command_id_for(run)
        self._checkpoint(run, step="tool_inflight")
        if checkpoint.get("evidence_loop_blocked") and call["name"] in _EVIDENCE_TOOLS:
            result: dict[str, Any] = {
                "status": "waiting_review",
                "issues": [
                    {
                        "type": "repeated_evidence",
                        "detail": "The model repeatedly requested the same evidence without saving "
                        "findings. Existing results are kept; review media support before resuming.",
                    }
                ],
            }
        else:
            result = self._dispatch(
                dict(run, command_id=command_id), call["name"], call["arguments"]
            )
        status = result["status"]
        if status == "waiting_job":
            job_id = result["job_id"]
            if job_id == run["job_id"]:
                self._pause(run, "The media job needs review.", step="review_required")
                return
            job = get_job(self.ctx.db.connection(), job_id)
            if (
                job is None
                or job.source_video_id != run["source_id"]
                or job.project_id != run["project_id"]
            ):
                raise ValueError("Invalid AI child job scope")
            self._checkpoint(run, state="waiting_job", step="tool", job_id=job_id)
            return

        media = result.get("media") or []
        payload = {key: value for key, value in result.items() if key != "media"}
        if media:
            media_messages = checkpoint["media_messages"]
            length = sum(
                len(block.get("data_base64", ""))
                for message in media_messages
                for block in message["content"]
            ) + sum(len(block.get("data_base64", "")) for block in media)
            if length > _MAX_MEDIA_PER_TURN:
                payload = {"status": "error", "issues": [{"code": "media_turn_limit"}]}
                status = "error"
            else:
                media_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"Evidence for tool {call['name']} ({call['id']}).",
                            },
                            *media,
                        ],
                    }
                )
        checkpoint["messages"].append(
            {
                "role": "tool",
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": json.dumps(payload, ensure_ascii=False),
            }
        )
        issues = payload.get("issues") or []
        if "completion_status" in payload and status != "ok":
            # Finishing too early is the completion check failing, not a broken tool call.
            checkpoint["finish_refused"] = True
        elif status != "ok":
            checkpoint["tool_failures"].extend(issues or [{"code": status, "tool": call["name"]}])
        changes: list[dict[str, Any]] = run["changes"]
        if any(key in payload for key in ("applied_revision", "artifacts", "job_id")):
            changes.append(
                {
                    "tool": call["name"],
                    "command_id": command_id,
                    **{
                        key: payload[key]
                        for key in ("applied_revision", "artifacts", "job_id")
                        if key in payload
                    },
                }
            )
        checkpoint["call_index"] += 1
        halt = status == "waiting_review" or (call["name"] == "finish_run" and status == "ok")
        if halt:
            for pending in checkpoint["calls"][checkpoint["call_index"] :]:
                checkpoint["messages"].append(
                    {
                        "role": "tool",
                        "tool_call_id": pending["id"],
                        "name": pending["name"],
                        "content": json.dumps(
                            {"status": "skipped", "reason": "Workflow stopped this turn"}
                        ),
                    }
                )
            checkpoint["call_index"] = len(checkpoint["calls"])
        more = checkpoint["call_index"] < len(checkpoint["calls"])
        next_step = "tool"
        if not more:
            for deferred in checkpoint.pop("deferred_calls", None) or []:
                checkpoint["messages"].append(
                    {
                        "role": "tool",
                        "tool_call_id": deferred["id"],
                        "name": deferred["name"],
                        "content": json.dumps(
                            {
                                "status": "skipped",
                                "reason": f"Not executed: at most {_MAX_CALLS_PER_TURN} tool "
                                "calls run per turn. Request it again next turn if still needed.",
                            }
                        ),
                    }
                )
            checkpoint["messages"].extend(checkpoint.pop("media_messages"))
            finish_refused = checkpoint.pop("finish_refused", False)
            if checkpoint["tool_failures"]:
                next_step = "repair"
            elif finish_refused or halt or run["turn_count"] >= run["max_turns"]:
                next_step = "gate"
            else:
                next_step = "request"
        if status == "waiting_review":
            reason = payload.get("reason") or "; ".join(
                str(issue.get("detail") or issue.get("message") or issue.get("reason"))
                for issue in issues
                if issue.get("detail") or issue.get("message") or issue.get("reason")
            )
            self._pause(
                run,
                str(reason or "The workflow paused without specifying a review item."),
                step="review_required",
                checkpoint=checkpoint,
                issues=issues,
                changes=changes,
                job_id=None,
            )
            return
        # Content updates the run revision atomically with each mutation. It is never
        # adopted from a model argument or an unfenced tool response.
        self._next(
            run,
            next_step,
            checkpoint=checkpoint,
            issues=issues or run["issues"],
            changes=changes,
            job_id=None,
        )

    def _repair(self, run: dict[str, Any], issues: list[dict[str, Any]], *, origin: str) -> None:
        from frameflow.ai.content import get_speech_plan

        checkpoint = run["checkpoint"]
        progressed = False
        if origin == "completion":
            # A long video is reviewed over many turns and the gate runs whenever the model
            # answers in text. Fewer outstanding checks than last time is work getting done,
            # not a repair; the turn limit still bounds it.
            pending = runs.pending_checks(issues)
            progressed = set(pending) < set(checkpoint.get("pending_checks") or [])
            checkpoint["pending_checks"] = pending
        issue_keys = sorted(
            {
                str(
                    issue.get("code")
                    or issue.get("type")
                    or issue.get("id")
                    or issue.get("message")
                    or issue.get("issue")
                    or issue.get("summary")
                )
                for issue in issues
            }
        )
        # A tool batch can record a failing review, then repair that same content.
        # Give a newer revision a fresh review turn; only unchanged inputs count as
        # the same unsuccessful repair. The repair budget still bounds progress.
        speech = get_speech_plan(self.ctx, run)
        signature = {
            "issues": issue_keys,
            "origin": origin,
            "editor_revision": run["expected_editor_revision"],
            "speech_revision": speech["revision"],
        }
        refresh_needed = any(
            # A finding is the model's own object, so its ``details`` may be plain text.
            isinstance(details := issue.get("details"), dict)
            and details.get("recovery_action") == "refresh_source_context"
            or speech.get("stale") and issue.get("type") == "speech_plan_required"
            for issue in issues
        )
        if refresh_needed:
            from frameflow.ai.tools import source_context

            current = source_context(self.ctx, run)
            # Every request resends the conversation: keep only the latest copy of the source.
            for message in checkpoint["messages"]:
                content = message.get("content")
                if (
                    message.get("role") == "user"
                    and isinstance(content, str)
                    and _SOURCE_CONTEXT_MARK in content
                ):
                    message["content"] = "An older source context was here. Use the latest one below."
            checkpoint["messages"].append(
                {
                    "role": "user",
                    "content": (
                        "A command failed validation or the speech plan is stale. The coordinator "
                        "has refreshed the current source context below. Use its exact segment IDs "
                        "and the field errors to correct the rejected command. A failed batch was "
                        "rolled back in full. Do not delete subtitles to bypass speech coverage; "
                        "save one complete speech plan covering all current voice-enabled segments. "
                        "Do not repeat the rejected payload or assume the database is corrupt.\n\n"
                        + _SOURCE_CONTEXT_MARK
                        + json.dumps(current, ensure_ascii=False)
                    ),
                }
            )
        if not progressed:
            stopped = None
            if run["repair_count"] >= run["max_repairs"]:
                stopped = "The AI run exhausted its repair limit."
            elif checkpoint.get("repair_signature") == signature:
                stopped = "The latest repair did not resolve the reported issues."
            if stopped:
                self._pause(
                    run, stopped, step="review_required", checkpoint=checkpoint, issues=issues
                )
                return
        checkpoint["repair_signature"] = signature
        checkpoint["messages"].append(
            {
                "role": "user",
                "content": "These checks still need attention. Use the relevant tools to repair them: "
                + json.dumps(issues, ensure_ascii=False),
            }
        )
        self._next(
            run,
            "request",
            checkpoint=checkpoint,
            issues=issues,
            repair_count=run["repair_count"] + (not progressed),
        )

    def _gate(self, run: dict[str, Any]) -> None:
        if self.check_completion is None:
            from frameflow.ai.tools import check_completion
        else:
            check_completion = self.check_completion
        result = check_completion(self.ctx, run)
        status = result["status"]
        issues = result.get("issues") or []
        if status == "pass":
            with self.ctx.db.transaction() as tx:
                runs.assert_run_write(tx, run)
                runs.update_step(
                    tx, run, state="completed", step="completed", issues=issues, error_detail=None
                )
        elif status in {"fail", "incomplete"}:
            self._repair(run, issues, origin="completion")
        else:
            raise ValueError("Invalid AI completion gate result")

    def _schedule_retry(self, run: dict[str, Any], error: FrameFlowError, kind: str) -> bool:
        """Requeue the run for a later automatic retry; False once its tries are used up."""
        checkpoint = run["checkpoint"]
        delays = retry.DELAYS[kind]
        attempts = dict((checkpoint.get("auto_retry") or {}).get("attempts") or {})
        used = int(attempts.get(kind, 0))
        if used >= len(delays):
            return False
        delay = float(delays[used])
        retry_after = (error.details or {}).get("retry_after_s")
        if kind == retry.RATE_LIMITED and isinstance(retry_after, int | float) and retry_after >= 0:
            delay = min(max(float(retry_after), 1.0), retry.MAX_WAIT_S)
        attempts[kind] = used + 1
        checkpoint["auto_retry"] = {
            "code": kind,
            "attempt": used + 1,
            "limit": len(delays),
            "next_at": time.time() + delay,
            "attempts": attempts,
        }
        message = _GATEWAY_MESSAGE if kind == retry.GATEWAY else error.message
        # Nothing was processed: the turn this request counted is given back.
        self._checkpoint(
            run,
            state="queued",
            step="request",
            turn_count=run["turn_count"],
            checkpoint=checkpoint,
            error_detail=f"{message}. Retrying in {math.ceil(delay)} s ({used + 1}/{len(delays)})",
        )
        return True

    def _handle_error(self, run: dict[str, Any], error: FrameFlowError) -> None:
        code = error.code
        kind = _retry_kind(error)
        if kind is not None and run["step"] == "request" and self._schedule_retry(run, error, kind):
            return
        # Retries are spent (or the error is not retryable): the pause below is the user's
        # turn, and a later resume starts with a fresh budget.
        persisted: dict[str, Any] = {}
        if run["checkpoint"].pop("auto_retry", None) is not None:
            persisted["checkpoint"] = run["checkpoint"]
        if code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN:
            # The request may have been processed (and billed): its turn stays counted.
            self._pause(
                run,
                "The provider request may have been processed. Its outcome is unknown.",
                step="request_unknown",
                **persisted,
            )
        elif code in {ErrorCode.PROVIDER_AUTH_FAILED, ErrorCode.PROVIDER_RATE_LIMITED}:
            state = "waiting_auth" if code == ErrorCode.PROVIDER_AUTH_FAILED else "waiting_quota"
            # Nothing was processed, so the turn this request counted is given back.
            self._checkpoint(
                run,
                state=state,
                step="request",
                turn_count=run["turn_count"],
                error_detail=error.message,
                **persisted,
            )
        elif code == ErrorCode.PROVIDER_UNREACHABLE:
            # Nothing was processed: keep the run, so it can go on once the network is back.
            self._pause(
                run,
                error.message,
                step="connection_failed",
                turn_count=run["turn_count"],
                **persisted,
            )
        elif code in {
            ErrorCode.REVISION_CONFLICT,
            ErrorCode.NOT_FOUND,
            ErrorCode.DEPENDENCIES_STALE,
        }:
            self._pause(run, error.message, step="review_required", **persisted)
        else:
            self._checkpoint(
                run,
                state="failed",
                step="failed",
                error_detail=error.message,
                **persisted,
            )

    def process_once(self) -> bool:
        """Advance one durable step. Used by the worker and deterministic tests."""
        with self._active_lock:
            if self.stopping.is_set():
                return False
            run = runs.claim(self.ctx.db)
            self._active = run
        if run is None:
            return False
        heartbeat_stop = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat,
            args=(run, heartbeat_stop),
            daemon=True,
            name="frameflow-ai-lease",
        )
        heartbeat.start()
        try:
            with self.ctx.db.transaction() as tx:
                if run["step"] == "tool" and run["job_id"]:
                    from frameflow.ai.setup_tools import adopt_extraction_revision

                    # A finished run_extraction job activated its result (revision +1).
                    adopt_extraction_revision(tx, run, job_id=run["job_id"])
                runs.assert_run_write(tx, run)
            step = run["step"]
            if step == "repair":
                self._repair(run, run["checkpoint"]["tool_failures"], origin="tools")
            else:
                {
                    "initialize": self._initialize,
                    "request": self._request,
                    "tool": self._tool,
                    "gate": self._gate,
                }[step](run)
        except AttemptFenceRejected:
            pass
        except FrameFlowError as error:
            try:
                self._handle_error(run, error)
            except AttemptFenceRejected:
                pass
        except Exception:  # noqa: BLE001 - Persist unexpected interruption without provider contents.
            log.error("AI run step %s failed", run["step"])
            try:
                with self.ctx.db.transaction() as tx:
                    current = runs.leased_run(tx, run)
                    state = "failed"
                    step = "failed"
                    detail = "The AI workflow could not process its current step."
                    if current["step"] in {"request_inflight", "tool_inflight"}:
                        state = "waiting_review"
                        step = current["step"].replace("_inflight", "_unknown")
                        detail = "The interrupted operation's outcome is unknown."
                    runs.update_step(tx, run, state=state, step=step, error_detail=detail)
            except AttemptFenceRejected:
                pass
        finally:
            heartbeat_stop.set()
            heartbeat.join()
            with self._active_lock:
                self._active = None
        return True

    def _heartbeat(self, run: dict[str, Any], stop: threading.Event) -> None:
        while not stop.wait(runs.LEASE_SECONDS / 3):
            try:
                with self.ctx.db.transaction() as tx:
                    runs.leased_run(tx, run)
                    tx.conn.execute(
                        "UPDATE ai_runs SET lease_until=? WHERE id=?",
                        (time.time() + runs.LEASE_SECONDS, run["id"]),
                    )
            except AttemptFenceRejected:
                return
            except FrameFlowError:
                log.warning("AI lease heartbeat could not update")

    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                if self.process_once():
                    continue
            except FrameFlowError as error:
                log.warning("AI coordinator could not advance a run (%s)", error.code)
            self.stopping.wait(0.5)

    def stop(self) -> None:
        with self._active_lock:
            self.stopping.set()
            run = self._active
            if run:
                try:
                    with self.ctx.db.transaction() as tx:
                        current = runs.leased_run(tx, run)
                        step = current["step"]
                        if step == "tool_inflight" and runs.tool_receipt(tx.conn, current):
                            runs.update_step(
                                tx, run, state="queued", step="tool", **_without_retry(current)
                            )
                        elif step in {"request_inflight", "tool_inflight"}:
                            runs.update_step(
                                tx,
                                run,
                                state="waiting_review",
                                step=step.replace("_inflight", "_unknown"),
                                error_detail="Shutdown interrupted the operation. Its outcome is unknown.",
                            )
                        else:
                            runs.update_step(tx, run, state="queued", **_without_retry(current))
                except AttemptFenceRejected:
                    pass
        self.thread.join(timeout=2)


def start_ai_coordinator(ctx: AppContext) -> None:
    if ctx.settings.run_job_worker and ctx.worker_lock is not None and ctx.ai_coordinator is None:
        coordinator = AICoordinator(ctx)
        ctx.ai_coordinator = coordinator
        coordinator.thread.start()


def stop_ai_coordinator(ctx: AppContext) -> None:
    if isinstance(ctx.ai_coordinator, AICoordinator):
        ctx.ai_coordinator.stop()
        ctx.ai_coordinator = None
