"""Durable model/tool loop, scheduled independently of the media worker."""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import threading
import time
from collections.abc import Callable
from time import perf_counter
from typing import TYPE_CHECKING, Any

from frameflow.ai import audio_review, history, local_listen, retry, runs
from frameflow.ai.evidence_batches import (
    MAX_PARALLEL_EVIDENCE_REQUESTS,
    SplitBudget,
    consume_batch,
    media_rejected,
    parallel_batch_request,
    plan_parallel_batches,
    reject_media,
    run_bounded,
    select_batch,
    send_splitting,
    withhold_media,
)
from frameflow.ai.prompts import MAX_CALLS_PER_TURN
from frameflow.db.repositories.jobs import get_job
from frameflow.errors import AttemptFenceRejected, ErrorCode, FrameFlowError, ValidationFailed

if TYPE_CHECKING:
    from frameflow.api.context import AppContext

log = logging.getLogger(__name__)
_MAX_MEDIA_PER_TURN = 14_000_000
_EVIDENCE_TOOLS = {"get_frames", "get_audio_excerpt"}


def _is_skipped(content: Any) -> bool:
    if not isinstance(content, str):
        return False
    try:
        value = json.loads(content)
    except ValueError:
        return False
    return isinstance(value, dict) and value.get("status") == "skipped"


def _repeated_evidence(messages: list[dict[str, Any]]) -> bool:
    """Detect two mostly repeated evidence turns, independent of frame batching."""
    # Evidence that was never sent (over the turn's limits) may be asked for again.
    skipped = {
        m.get("tool_call_id") for m in messages
        if m.get("role") == "tool" and _is_skipped(m.get("content"))
    }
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
        calls = [c for c in calls if c.get("id") not in skipped]
        if not calls:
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


def _request_media_metrics(messages: list[dict[str, Any]]) -> tuple[int, int]:
    """Count encoded evidence in a request without retaining or logging its contents."""
    count = 0
    size = 0
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") == "text":
                continue
            count += 1
            data = block.get("data_base64")
            if isinstance(data, str):
                size += len(data)
    return count, size


_SOURCE_CONTEXT_MARK = history.SOURCE_CONTEXT_MARK

_EVIDENCE_BLOCKED_NOTICE = (
    "Repeated requests for the same evidence made no content progress. "
    "Source frame/audio fetching is disabled for this turn. Use the evidence "
    "already supplied to save supported findings/corrections in a batch, or "
    "request_review explaining what cannot be interpreted. Do not fabricate "
    "observations or pass reviews without evidence."
)
_BATCH_RESPONSE_RECOVERY = (
    "Your previous response for this evidence batch was invalid and was not "
    "accepted. No tool calls were executed and all pending media is still here. "
    "Return only non-empty plain-text observations, at most 400 words, "
    "about the samples in this batch. Do not call tools or claim to have seen "
    "samples outside this batch. If the media is unclear, state that uncertainty."
)

_RETRY_MESSAGES = {
    retry.GATEWAY: "The API endpoint is temporarily unavailable",
    retry.OUTCOME_UNKNOWN: "The connection was lost while the AI was replying",
}
# How often in a row the model may leave the same checks unresolved, within the run's repairs.
_MAX_SAME_REPAIRS = 5
# A long answer (a whole translation) arrives in one piece after minutes, and giving up early
# loses a request that is billed anyway. Runs use this unless the user set their own timeout;
# the connection's saved one (60 s by default) stays for quick calls such as the probe.
_MAX_REQUEST_TIMEOUT_S = 300
_UNKNOWN_DETAIL = "The interrupted operation's outcome is unknown."


def _retry_kind(error: FrameFlowError) -> str | None:
    """The automatic-retry class of a provider error; None when the user must decide."""
    details = error.details or {}
    if error.code == ErrorCode.PROVIDER_UNREACHABLE and details.get("auto_retry") is not False:
        return retry.UNREACHABLE
    if error.code == ErrorCode.PROVIDER_RATE_LIMITED and details.get("auto_retry") is not False:
        return retry.RATE_LIMITED
    if error.code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN:
        if details.get("not_processed") is True:
            return retry.GATEWAY
        if details.get("response_received") is True:
            return retry.INVALID_RESPONSE
        return retry.OUTCOME_UNKNOWN
    return None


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
        # Set by the lease heartbeat when the active run was cancelled or its lease lost.
        self._lost = threading.Event()
        self.thread =threading.Thread(target=self._loop, name="frameflow-ai", daemon=True)
        self._active: dict[str, Any] | None = None
        self._active_lock = threading.Lock()

    def _checkpoint(self, run: dict[str, Any], **changes: Any) -> dict[str, Any]:
        with self.ctx.db.transaction() as tx:
            return runs.update_step(tx, run, **changes)

    def _next(self, run: dict[str, Any], step: str, **changes: Any) -> dict[str, Any]:
        """The step succeeded: go on, with a fresh automatic-retry budget."""
        retry.clear(run["checkpoint"])
        changes.setdefault("checkpoint", run["checkpoint"])
        return self._checkpoint(run, state="queued", step=step, **changes)

    def _stop_run(self, run: dict[str, Any], state: str, detail: str, **changes: Any) -> None:
        """The run waits for the user (or failed); it keeps how many retries were made."""
        if retry.give_up(run["checkpoint"]):
            changes.setdefault("checkpoint", run["checkpoint"])
        self._checkpoint(run, state=state, error_detail=detail, **changes)

    def _pause(self, run: dict[str, Any], detail: str, **changes: Any) -> None:
        self._stop_run(run, "waiting_review", detail, **changes)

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
            self._pause(run, runs.TURN_LIMIT_DETAIL, step="review_required")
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
        request_options = {
            "expected_revision": run["connection_revision"],
            "timeout_s": checkpoint.get("request_timeout_s") or _MAX_REQUEST_TIMEOUT_S,
        }
        withheld = local_listen.withheld_kinds(run)
        if withheld and (dropped := withhold_media(checkpoint["messages"], withheld)):
            # Saved before this fix (or by a resumed run): media the connection's probe says the
            # model cannot take is rejected (HTTP 400) or silently ignored, never reviewed.
            log.warning(
                "AI media withheld run_id=%s source_id=%s kinds=%s blocks=%s: the connection "
                "does not accept them",
                run["id"], run["source_id"], ",".join(sorted(withheld)), dropped,
            )
        try:
            request_messages, selected_media, more_media = select_batch(checkpoint["messages"])
            chunks = None
            if more_media or (checkpoint.get("evidence_batch_count") and selected_media):
                # Media that needs several requests (or what a partly failed round left over)
                # is reviewed in small chunks at the same time, not one request after another.
                planned = plan_parallel_batches(checkpoint["messages"])
                if more_media or len(planned) > 1:
                    chunks = planned
        except ValidationFailed as error:
            self._pause(run, error.message, step="review_required")
            return
        if chunks is not None:
            self._request_parallel(run, generate_turn, chunks, request_options)
            return
        recovery_prompt = checkpoint.get("response_recovery_prompt")
        if checkpoint.get("evidence_batch_count"):
            request_messages.append({
                "role": "user",
                "content": "This is the final pending evidence batch. Combine its media with "
                "the saved observations from earlier batches and continue the workflow. "
                "Earlier observations cover only their identified samples; retain uncertainty."
                if selected_media else
                "All requested media was reviewed in evidence chunks; their observations are "
                "saved above. Combine them and continue the workflow. Each observation covers "
                "only its identified samples; retain uncertainty.",
            })
        # The saved batch recovery notice forbids tools: it must not reach this tool turn.
        if recovery_prompt and recovery_prompt != _BATCH_RESPONSE_RECOVERY:
            request_messages.append({"role": "user", "content": recovery_prompt})
        self._checkpoint(
            run,
            step="request_inflight",
            turn_count=run["turn_count"] + 1,
            checkpoint=checkpoint,
            error_detail=None,  # a retry is under way: drop its "Retrying in ..." note
        )
        try:
            result = self._timed_request(
                run, generate_turn, request_messages, definitions, request_options,
                run["turn_count"] + 1,
            )
        except FrameFlowError as error:
            if not selected_media or not media_rejected(error):
                raise  # no media to blame: history compaction already had its retry
            # The provider refused a request carrying media. Review that media in observation
            # requests that split it until the refused item(s) are found; the next turn then
            # continues from the saved observations, with the refused media as placeholders.
            log.warning(
                "AI model request with media rejected run_id=%s turn=%s media_count=%s: "
                "isolating the rejected media",
                run["id"], run["turn_count"] + 1, len(selected_media),
            )
            self._request_parallel(run, generate_turn, [selected_media], request_options)
            return
        # A usable response, rather than merely an HTTP success, ends automatic recovery.
        checkpoint.pop("response_recovery_prompt", None)
        consume_batch(checkpoint["messages"], selected_media)
        checkpoint.pop("evidence_batch_count", None)
        checkpoint["messages"].append(result.assistant_message)
        # Run the first calls; the rest get a "deferred" result so the model can re-issue them
        # next turn instead of the whole response (and its paid turn) being discarded.
        checkpoint["calls"] = result.tool_calls[:MAX_CALLS_PER_TURN]
        checkpoint["deferred_calls"] = result.tool_calls[MAX_CALLS_PER_TURN:]
        checkpoint["call_index"] = 0
        checkpoint["media_messages"] = []
        checkpoint["tool_failures"] = []
        self._next(
            run,
            "tool" if result.tool_calls else "gate",
            checkpoint=checkpoint,
            usage=_accumulate_usage(run["usage"], result.usage),
        )

    def _timed_request(
        self, run: dict[str, Any], generate_turn: Callable[..., Any],
        messages: list[dict[str, Any]], definitions: list[dict[str, Any]],
        options: dict[str, Any], turn: int, chunk: str = "",
    ) -> Any:
        """One provider call with its metrics logged (never the media or text itself).

        A long history is sent compacted (``history``); the saved checkpoint is not changed. A
        large request the provider rejects (HTTP 400/413, maybe over the context window) is sent
        once more, compacted further, within the same turn: a rejected request is not billed.
        Safe to run in a worker thread: it reads ``run`` and never writes the checkpoint.
        """
        size = history.text_bytes(messages)
        level = history.level_for(size)
        request = history.compact(messages, level)
        sent = history.text_bytes(request) if level else size
        try:
            return self._attempt(
                run, generate_turn, request, definitions, options, turn, level, sent, chunk
            )
        except FrameFlowError as error:
            if level >= history.AGGRESSIVE or not history.should_retry_compacted(error, sent):
                raise
            smaller = history.compact(messages, history.AGGRESSIVE)
            smaller_size = history.text_bytes(smaller)
            if not history.worth_retrying(sent, smaller_size):
                raise
            log.warning(
                "AI model request rejected run_id=%s turn=%s http_status=%s rejection=%s "
                "text_bytes=%s: retrying once with compaction=aggressive text_bytes=%s",
                run["id"], turn, (error.details or {}).get("http_status"),
                (error.details or {}).get("rejection") or "unknown", sent, smaller_size,
            )
            return self._attempt(
                run, generate_turn, smaller, definitions, options, turn,
                history.AGGRESSIVE, smaller_size, chunk,
            )

    def _should_stop(self) -> bool:
        return self.stopping.is_set() or self._lost.is_set()

    def _attempt(
        self, run: dict[str, Any], generate_turn: Callable[..., Any],
        messages: list[dict[str, Any]], definitions: list[dict[str, Any]],
        options: dict[str, Any], turn: int, level: int, text_bytes: int, chunk: str = "",
    ) -> Any:
        from frameflow.ai.runtime import stop_check

        media_count, media_bytes = _request_media_metrics(messages)
        started = perf_counter()
        status = "error"
        try:
            # Waiting for a connection's request slot must end once the run is stopped or lost.
            with stop_check(self._should_stop):
                result = generate_turn(
                    self.ctx, run["connection_id"], messages, definitions, **options
                )
            status = "ok"
            return result
        finally:
            log.info(
                "AI model request run_id=%s source_id=%s turn=%s%s media_count=%s media_bytes=%s "
                "text_bytes=%s compaction=%s elapsed_ms=%.1f status=%s",
                run["id"], run["source_id"], turn, f" chunk={chunk}" if chunk else "",
                media_count, media_bytes, text_bytes,
                history.LEVEL_NAMES[level], (perf_counter() - started) * 1000, status,
            )

    def _request_parallel(
        self, run: dict[str, Any], generate_turn: Callable[..., Any],
        chunks: list[set[tuple[int, int]]], options: dict[str, Any],
    ) -> None:
        """Review all pending media in small observation-only requests sent at the same time.

        Only this (the coordinator's) thread writes the run: the workers just call the provider.
        Each chunk that answers properly is saved and its media dropped; the others stay pending
        and go through the usual retry rules.
        """
        checkpoint = run["checkpoint"]
        messages = checkpoint["messages"]
        # The whole round is one turn: its chunks are slices of one review, and the connection's
        # request limit (not the turn budget) bounds how many are in flight.
        sent = chunks
        recovery = checkpoint.get("response_recovery_prompt")
        budget = SplitBudget()

        def build(group: list[tuple[int, int]], number: int) -> list[dict[str, Any]]:
            request = parallel_batch_request(messages, set(group), number, len(chunks))
            if recovery:
                request.append({"role": "user", "content": _BATCH_RESPONSE_RECOVERY})
            return request

        base_turn = run["turn_count"]
        self._checkpoint(
            run,
            step="request_inflight",
            turn_count=base_turn + 1,
            checkpoint=checkpoint,
            error_detail=None,  # a retry is under way: drop its "Retrying in ..." note
        )
        wall_started = perf_counter()

        def task(selected: set[tuple[int, int]], number: int) -> Callable[[], Any]:
            label = f"{number}/{len(chunks)}"

            def send(group: list[tuple[int, int]]) -> Any:
                part = "" if len(group) == len(selected) else f" part={len(group)}of{len(selected)}"
                return self._timed_request(
                    run, generate_turn, build(group, number), [], options, base_turn + 1,
                    label + part,
                )

            # A chunk the provider rejects (HTTP 400, not its size) is split to find the media
            # item(s) it refuses; the rest is still reviewed. Workers only read ``messages``.
            return lambda: send_splitting(sorted(selected), send, budget)

        outcomes = run_bounded(
            [task(selected, number) for number, selected in enumerate(sent, 1)],
            max_workers=MAX_PARALLEL_EVIDENCE_REQUESTS,
            should_stop=self._should_stop,
        )
        log.info(
            "AI evidence parallel run_id=%s source_id=%s chunks=%s sent=%s split_requests=%s "
            "wall_ms=%.1f",
            run["id"], run["source_id"], len(chunks), len(sent), budget.used,
            (perf_counter() - wall_started) * 1000,
        )

        usage = run["usage"]
        answered = 0  # requests that got a response: they are billed, valid or not
        saved = 0
        invalid = False
        first_error: Exception | None = None
        rejected: set[tuple[int, int]] = set()
        rejection: Exception | None = None
        for number, outcome in enumerate(outcomes, 1):
            if outcome.error is not None:
                first_error = first_error or outcome.error
                continue
            if not outcome.done:
                continue  # never started (shutting down): nothing was sent or billed
            split = outcome.value
            for _group, error in split.failed:
                first_error = first_error or error
            rejected.update(split.rejected)
            rejection = rejection or split.rejection
            parts = len(split.answered) > 1 or bool(split.rejected) or bool(split.failed)
            for part, (group, result) in enumerate(split.answered, 1):
                answered += 1
                usage = _accumulate_usage(usage, result.usage)
                observation = result.assistant_message.get("content")
                if (result.tool_calls or not isinstance(observation, str)
                        or not observation.strip() or len(observation) > 8000):
                    invalid = True
                    continue
                consume_batch(messages, set(group))
                suffix = f", part {part}" if parts else ""
                messages.append({
                    "role": "assistant",
                    "content": f"[Evidence chunk {number} of {len(chunks)}{suffix}] {observation}",
                    "evidence_batch_summary": True,
                })
                saved += 1
        if rejected and not answered:
            # Nothing in the round got through: no sign the provider takes any media at all
            # (a wrong model, key or setting also answers HTTP 400). Keep the media pending
            # and fail as before rather than blame every item.
            first_error = first_error or rejection
            rejected = set()
        if rejected:
            refs = reject_media(messages, rejected)
            self._mark_unseen(run, [eid for _label, eid in refs if eid])
            log.warning(
                "AI evidence media rejected by the provider run_id=%s source_id=%s count=%s "
                "items=%s",
                run["id"], run["source_id"], len(refs),
                "; ".join(label for label, _eid in refs)[:1000],
            )
            saved += 1  # the round made progress: those items are settled, as placeholders
        if saved:
            checkpoint["evidence_batch_count"] = checkpoint.get("evidence_batch_count", 0) + saved
        # The round is billed as one turn as soon as any chunk got a response.
        billed = 1 if answered else 0
        if first_error is not None:
            # Keep what the other chunks achieved, then let the usual error handling classify
            # the failure (retry, pause or stop) exactly as for a single request.
            if answered or rejected:
                self._checkpoint(
                    run, step="request_inflight", turn_count=base_turn + billed,
                    checkpoint=checkpoint, usage=usage,
                )
                # A failed chunk that may have been billed adds its own turn in the handler:
                # the round must not count twice.
                maybe_billed = (
                    isinstance(first_error, FrameFlowError)
                    and _retry_kind(first_error) in {retry.INVALID_RESPONSE, retry.OUTCOME_UNKNOWN}
                )
                run["turn_count"] = base_turn + (0 if maybe_billed else billed)
                run["usage"] = usage
            raise first_error
        if invalid:
            detail = (
                "The model did not return text observations for this evidence batch. "
                "Pending media is kept; no requested tools were executed."
            )
            checkpoint["response_recovery_prompt"] = _BATCH_RESPONSE_RECOVERY
            if self._schedule_retry(
                run, FrameFlowError(ErrorCode.PROVIDER_REQUEST_FAILED, detail, status_code=502),
                retry.INVALID_RESPONSE, processed=True, usage=usage, billed_turns=billed,
            ):
                return
            self._pause(
                run, detail, step="review_required", checkpoint=checkpoint, usage=usage,
                turn_count=base_turn + billed,
            )
            return
        checkpoint.pop("response_recovery_prompt", None)
        self._next(
            run, "request", checkpoint=checkpoint, usage=usage, turn_count=base_turn + billed
        )

    def _mark_unseen(self, run: dict[str, Any], evidence_ids: list[str]) -> None:
        """The model never received this evidence: record_review must not accept it."""
        if not evidence_ids:
            return
        with self.ctx.db.transaction() as tx:
            runs.assert_run_write(tx, run)  # a run cancelled or taken over meanwhile writes nothing
            tx.conn.executemany(
                "UPDATE ai_evidence SET metadata_json=json_set(metadata_json,'$.unseen',json('true')) "
                "WHERE run_id=? AND id=?",
                [(run["id"], eid) for eid in evidence_ids],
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
        started = perf_counter()
        if prior_result is not None:
            result = prior_result
            source = "receipt"
        else:
            result = dispatch_tool(self.ctx, run, name, arguments)
            source = "executed"
        log.info(
            "AI tool run_id=%s source_id=%s name=%s %s status=%s elapsed_ms=%.1f",
            run["id"], run["source_id"], name,
            source,
            result.get("status", "unknown"),
            (perf_counter() - started) * 1000,
        )
        return result

    def _tool(self, run: dict[str, Any]) -> None:
        checkpoint = run["checkpoint"]
        wait_started = checkpoint.pop("tool_wait_started_at", None)
        if isinstance(wait_started, int | float):
            log.info(
                "AI tool child job wait run_id=%s source_id=%s elapsed_ms=%.1f",
                run["id"], run["source_id"],
                max(0.0, time.time() - float(wait_started)) * 1000,
            )
        index = checkpoint["call_index"]
        call = checkpoint["calls"][index]
        command_id = runs.command_id_for(run)
        self._checkpoint(run, step="tool_inflight")
        if checkpoint.get("evidence_loop_blocked") and call["name"] in _EVIDENCE_TOOLS:
            # The model called a tool it was not offered: tell it, as a repair. The repair
            # budget decides when the user has to look.
            result: dict[str, Any] = {
                "status": "error",
                "issues": [
                    {
                        "type": "repeated_evidence",
                        "detail": "The model repeatedly requested the same evidence without saving "
                        "findings. Existing results are kept: save findings from them, or call "
                        "request_review if they cannot be interpreted.",
                    }
                ],
            }
        else:
            try:
                with audio_review.review_hooks(self._review_hooks(run)):
                    result = self._dispatch(
                        dict(run, command_id=command_id), call["name"], call["arguments"]
                    )
            except FrameFlowError as error:
                # Every reviewer request of review_audio_candidates failed with a provider error:
                # run the same tool call again later, like a failed model turn.
                kind = _retry_kind(error)
                if call["name"] != audio_review.TOOL_NAME or kind is None:
                    raise
                if self._schedule_retry(run, error, kind, step="tool"):
                    return
                result = {
                    "status": "error",
                    "issues": [{
                        "type": "audio_review_unavailable",
                        "detail": f"The reviewer requests failed ({error.message}). Call "
                        "review_audio_candidates again later, or listen with get_audio_excerpt.",
                    }],
                }
        status = result["status"]
        provider_usage = result.pop("provider_usage", None)
        if isinstance(provider_usage, dict) and provider_usage:
            run["usage"] = _accumulate_usage(run["usage"], provider_usage)
        if status == "waiting_job":
            job_id = result["job_id"]
            job = get_job(self.ctx.db.connection(), job_id)
            if (
                job is None
                or job.source_video_id != run["source_id"]
                or job.project_id != run["project_id"]
            ):
                raise ValueError("Invalid AI child job scope")
            # The same job again means it was queued anew (a retry): keep waiting for it. The run
            # wakes only when the job ends, so this cannot spin.
            checkpoint["tool_wait_started_at"] = time.time()
            retry.clear(checkpoint)
            self._checkpoint(run, state="waiting_job", step="tool", job_id=job_id, checkpoint=checkpoint)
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
                # Not a failure to repair: the model just asks again next turn. It gets no
                # evidence ID, so it cannot review what it was not sent.
                payload = {
                    "status": "skipped",
                    "reason": "This turn already carries as much media as one turn can. Review "
                    "it first, then request this evidence again.",
                }
                status = "ok"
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
        retry.clear(checkpoint)  # the tool call is done, whatever it reported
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
                                "reason": f"Not executed: at most {MAX_CALLS_PER_TURN} tool "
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
            usage=run["usage"],
        )

    def _review_hooks(self, run: dict[str, Any]) -> audio_review.ReviewHooks:
        """review_audio_candidates' reviewer requests go through this run's request path."""
        if self.generate is None:
            from frameflow.ai.runtime import generate_turn
        else:
            generate_turn = self.generate
        options = {
            "expected_revision": run["connection_revision"],
            "timeout_s": run["checkpoint"].get("request_timeout_s") or _MAX_REQUEST_TIMEOUT_S,
        }

        def request(messages: list[dict[str, Any]], label: str) -> Any:
            return self._timed_request(
                run, generate_turn, messages, [], options, run["turn_count"], label
            )

        return audio_review.ReviewHooks(request, self._should_stop)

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
        repeated = checkpoint.get("repair_signature") == signature
        if not progressed:
            stopped = None
            repeats = checkpoint.get("repair_repeats", 0) + 1 if repeated else 0
            if run["repair_count"] >= run["max_repairs"]:
                stopped = "The AI run exhausted its repair limit."
            elif repeats > _MAX_SAME_REPAIRS:
                stopped = "The latest repair did not resolve the reported issues."
            checkpoint["repair_repeats"] = repeats
            if stopped:
                self._pause(
                    run, stopped, step="review_required", checkpoint=checkpoint, issues=issues
                )
                return
        checkpoint["repair_signature"] = signature
        checkpoint["messages"].append(
            {
                "role": "user",
                "content": (
                    "The previous repair changed nothing: do not repeat it. Try a different "
                    "approach, or call request_review if only the user can resolve this. "
                    if repeated and not progressed
                    else ""
                )
                + "These checks still need attention. Use the relevant tools to repair them: "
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

    def _schedule_retry(
        self, run: dict[str, Any], error: FrameFlowError, kind: str, *,
        processed: bool = False, usage: dict[str, Any] | None = None,
        billed_turns: int | None = None, step: str = "request",
    ) -> bool:
        """Requeue the run for a later automatic retry; False when it must stop instead.

        ``processed``: the request was, or may have been, billed. It keeps its turn, so a retry
        needs another one within the run's limit. ``billed_turns`` counts the turns of several
        concurrent requests (one by default).
        """
        turns = int(processed) if billed_turns is None else billed_turns
        if processed and run["turn_count"] + max(turns, 1) >= run["max_turns"]:
            return False
        checkpoint = run["checkpoint"]
        delay = retry.schedule(
            checkpoint, kind, time.time(), retry_after_s=(error.details or {}).get("retry_after_s")
        )
        if delay is None:
            return False
        message = _RETRY_MESSAGES.get(kind, error.message)
        attempt = checkpoint["auto_retry"]["attempt"]
        if kind == retry.RATE_LIMITED:
            from frameflow.db.repositories.auto_mode import get_settings
            from frameflow.services.auto_mode_quota import quota_resume_at

            if get_settings(self.ctx.db.connection()).enabled:
                deadline = quota_resume_at(
                    run["connection_id"], self.ctx.clock.now(),
                    (error.details or {}).get("retry_after_s"),
                )
                checkpoint["auto_mode_quota_until"] = deadline.timestamp()
                checkpoint["auto_retry"]["next_at"] = deadline.timestamp()
        self._checkpoint(
            run,
            state="queued",
            step=step,
            turn_count=run["turn_count"] + turns,
            checkpoint=checkpoint,
            error_detail=f"{message}. Retrying in {math.ceil(delay)} s "
            f"({attempt}/{retry.MAX_RETRIES})",
            **({"usage": usage} if usage is not None else {}),
        )
        return True

    def _interrupted(
        self, run: dict[str, Any], *, detail: str = _UNKNOWN_DETAIL, immediate: bool = False
    ) -> None:
        """Continue later from the saved step: what this worker holds in memory is lost."""
        with self.ctx.db.transaction() as tx:
            current = runs.leased_run(tx, run)
            changes = runs.interrupted_changes(
                tx.conn, current, time.time(), detail=detail, immediate=immediate
            )
            runs.update_step(tx, run, **changes)

    def _handle_error(self, run: dict[str, Any], error: FrameFlowError) -> None:
        code = error.code
        if code == ErrorCode.DATABASE_BUSY:  # the database was busy: nothing is wrong with the run itself
            self._interrupted(run)
            return
        kind = _retry_kind(error) if run["step"] == "request" else None
        processed = kind in {retry.INVALID_RESPONSE, retry.OUTCOME_UNKNOWN}
        usage = None
        timed_out_s = (error.details or {}).get("timed_out_s")
        if kind == retry.OUTCOME_UNKNOWN and isinstance(timed_out_s, int | float):
            # The same request would time out again: give the next tries more time.
            run["checkpoint"]["request_timeout_s"] = min(
                _MAX_REQUEST_TIMEOUT_S, math.ceil(timed_out_s) * 2
            )
        if kind == retry.INVALID_RESPONSE:
            provider_usage = (error.details or {}).get("usage")
            if isinstance(provider_usage, dict):
                usage = _accumulate_usage(run["usage"], provider_usage)
            # Often an answer cut off at the output limit: the same prompt would be cut again.
            run["checkpoint"].setdefault(
                "response_recovery_prompt",
                "Your previous answer was cut off or could not be read, so nothing in it was "
                "applied. Answer again with less in one turn: at most about 20 cues per "
                "apply_segment_changes call, and continue with the rest in the next turns.",
            )
        if kind is not None and self._schedule_retry(
            run, error, kind, processed=processed, usage=usage
        ):
            return
        # Retries are spent (or the error is not retryable): the pause below is the user's
        # turn, and a later resume starts with a fresh budget.
        if code == ErrorCode.PROVIDER_OUTCOME_UNKNOWN:
            if (error.details or {}).get("response_received") is True:
                self._pause(
                    run,
                    error.message,
                    step="review_required",
                    checkpoint=run["checkpoint"],
                    **({"usage": usage} if usage is not None else {}),
                )
            elif processed and run["turn_count"] + 1 >= run["max_turns"]:
                self._pause(run, runs.TURN_LIMIT_DETAIL, step="review_required")
            else:
                # The request may have been processed (and billed): its turn stays counted.
                self._pause(
                    run,
                    "The provider request may have been processed. Its outcome is unknown.",
                    step="request_unknown",
                )
        elif code in {ErrorCode.PROVIDER_AUTH_FAILED, ErrorCode.PROVIDER_RATE_LIMITED}:
            # Nothing was processed, so the turn this request counted is given back.
            self._stop_run(
                run,
                "waiting_auth" if code == ErrorCode.PROVIDER_AUTH_FAILED else "waiting_quota",
                error.message,
                step="request",
                turn_count=run["turn_count"],
            )
        elif code == ErrorCode.PROVIDER_UNREACHABLE:
            # Nothing was processed: keep the run, so it can go on once the network is back.
            self._pause(
                run, error.message, step="connection_failed", turn_count=run["turn_count"]
            )
        elif code in {
            ErrorCode.REVISION_CONFLICT,
            ErrorCode.NOT_FOUND,
            ErrorCode.DEPENDENCIES_STALE,
        }:
            self._pause(run, error.message, step="review_required")
        else:
            self._stop_run(run, "failed", error.message, step="failed")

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
        lost = self._lost = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat,
            args=(run, heartbeat_stop, lost),
            daemon=True,
            name="frameflow-ai-lease",
        )
        heartbeat.start()
        try:
            with self.ctx.db.transaction() as tx:
                if run["step"] == "tool" and (job_id := runs.child_job_id(tx.conn, run)):
                    from frameflow.ai.setup_tools import adopt_extraction_revision

                    # A finished run_extraction job activated its result (revision +1).
                    adopt_extraction_revision(tx, run, job_id=job_id)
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
                self._interrupted(run)
            except AttemptFenceRejected:
                pass
        finally:
            heartbeat_stop.set()
            heartbeat.join()
            with self._active_lock:
                self._active = None
        return True

    def _heartbeat(
        self, run: dict[str, Any], stop: threading.Event, lost: threading.Event | None = None
    ) -> None:
        interval = runs.LEASE_SECONDS / 3
        delay = interval
        while not stop.wait(delay):
            try:
                with self.ctx.db.transaction() as tx:
                    runs.leased_run(tx, run)
                    tx.conn.execute(
                        "UPDATE ai_runs SET lease_until=? WHERE id=?",
                        (time.time() + runs.LEASE_SECONDS, run["id"]),
                    )
                delay = interval
            except AttemptFenceRejected:
                # Cancelled or the lease went to another worker: stop sending parallel requests.
                if lost is not None:
                    lost.set()
                return
            except (FrameFlowError, sqlite3.Error):
                log.warning("AI lease heartbeat could not update")
                # A SQLite busy wait may already have consumed most of the lease.
                delay = 1.0

    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                if self.process_once():
                    continue
            except FrameFlowError as error:
                log.warning("AI coordinator could not advance a run (%s)", error.code)
            except Exception as error:  # noqa: BLE001 - A dead worker would strand its runs.
                log.error("AI coordinator step failed (%s)", type(error).__name__)
            self.stopping.wait(0.5)

    def interrupt(self) -> bool:
        """Stop claiming and release the current run, without waiting for its slow request.

        The run is fenced, so a late answer changes nothing, and queued to go on at the next
        start. False when the database is busy: its lease then expires and ``claim`` does this.
        """
        self.stopping.set()
        with self._active_lock:
            run = self._active
            if run is None:
                return True
            try:
                with self.ctx.db.transaction() as tx:
                    current = runs.leased_run(tx, run)
                    if current["step"] in {"request_inflight", "tool_inflight"}:
                        changes = runs.interrupted_changes(
                            tx.conn,
                            current,
                            time.time(),
                            detail="Shutdown interrupted the operation. Its outcome is unknown.",
                            immediate=True,
                        )
                    else:
                        # Nothing was lost: drop a stale "Retrying..." wait as well.
                        retry.clear(current["checkpoint"])
                        changes = {
                            "state": "queued",
                            "checkpoint": current["checkpoint"],
                            "error_detail": None,
                        }
                    runs.update_step(tx, run, **changes)
            except AttemptFenceRejected:
                pass
            except (FrameFlowError, sqlite3.Error):
                log.warning("AI run could not be released at shutdown; it continues after a restart")
                return False
        return True

    def stop(self) -> None:
        self.interrupt()
        self.thread.join(timeout=2)


def start_ai_coordinator(ctx: AppContext) -> None:
    if ctx.settings.run_job_worker and ctx.worker_lock is not None and ctx.ai_coordinator is None:
        # Import lazily: scheduler owns AICoordinator instances and imports this module.
        from frameflow.ai.scheduler import AICoordinatorPool

        pool = AICoordinatorPool(ctx)
        ctx.ai_coordinator = pool
        pool.start()


def stop_ai_coordinator(ctx: AppContext) -> None:
    from frameflow.ai.scheduler import AICoordinatorPool

    coordinator = ctx.ai_coordinator
    if isinstance(coordinator, AICoordinator | AICoordinatorPool):
        coordinator.stop()
        ctx.ai_coordinator = None
