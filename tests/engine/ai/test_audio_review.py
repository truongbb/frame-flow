"""review_audio_candidates: parallel, history-free audio review that records the reports."""

import dataclasses
import json
import threading

import pytest
from frameflow.ai import audio_review, media_bridge, runs, tools
from frameflow.ai.contracts import AITurn
from frameflow.errors import ErrorCode, FrameFlowError, ValidationFailed

from tests.engine.ai.test_runs import _coordinator, _drain
from tests.engine.ai.test_voice_reuse import _retry

pytest_plugins = ("tests.engine.ai.test_voice_reuse",)


_SPOKEN = {}  # candidate ID -> its expected spoken text, learnt from the requests


def _ids(messages):
    text = messages[1]["content"][0]["text"].split("\n", 1)[1]
    candidates = json.loads(text)["candidates"]
    _SPOKEN.update({c["candidate_id"]: c["expected_spoken_text"] for c in candidates})
    return [c["candidate_id"] for c in candidates]


def _turn(verdicts, usage=None):
    return AITurn({"role": "assistant", "content": json.dumps(verdicts)}, [], usage or {})


def _pass(cid):
    return {"candidate_id": cid, "outcome": "pass", "heard_text": _SPOKEN.get(cid, "một"),
            "issues": [], "severity": "none"}


class _Reviewer:
    """A fake reviewer model: ``answer(ids)`` builds the reply for one chunk request."""

    def __init__(self, answer=None):
        self.requests = []
        self.lock = threading.Lock()
        self.answer = answer or (lambda ids: _turn([_pass(i) for i in ids], {"input_tokens": 5}))

    def __call__(self, messages, _label):
        ids = _ids(messages)
        with self.lock:
            self.requests.append((messages, ids))
        return self.answer(ids)


def _review(ctx, run, reviewer, command_id="review-1", **kwargs):
    run["command_id"] = command_id
    with audio_review.review_hooks(audio_review.ReviewHooks(reviewer)):
        return audio_review.review_audio_candidates(ctx, run, **kwargs)


def _reports(ctx, run):
    return ctx.db.connection().execute(
        "SELECT * FROM ai_quality_reports WHERE run_id=? AND kind='audio' ORDER BY rowid",
        (run["id"],),
    ).fetchall()


@pytest.fixture
def voiced(first_run, ffmpeg_tools):
    ctx, create, _source, _cues, _speech, run, _outcome = first_run
    return ctx, create, run, media_bridge.candidate_views(ctx, run)


def test_full_review_writes_fenced_reports_and_passes_readiness(voiced):
    ctx, _create, run, candidates = voiced
    reviewer = _Reviewer()
    result = _review(ctx, run, reviewer)
    assert result["status"] == "ok"
    assert (result["reviewed"], result["passed"], result["failed"]) == (2, 2, [])
    assert result["provider_usage"] == {"input_tokens": 5}
    assert len(reviewer.requests) == 1  # two clips fit one chunk
    messages, ids = reviewer.requests[0]
    assert ids == [c["id"] for c in candidates]
    assert len(messages) == 2 and messages[0]["role"] == "system"  # no conversation history
    assert sum(b["type"] == "audio" for b in messages[1]["content"]) == 2
    rows = _reports(ctx, run)
    assert {r["subject_id"] for r in rows} == {c["id"] for c in candidates}
    for row in rows:
        assert row["id"] == audio_review.report_id("review-1", row["subject_id"])
        assert row["editor_revision"] == run["expected_editor_revision"]
        assert row["speech_revision"] == 1
        report = json.loads(row["report_json"])
        assert (report["status"], report["scope"], report["issues"]) == ("pass", "audio", [])
        for eid in report["evidence_ids"]:
            evidence = ctx.db.connection().execute(
                "SELECT * FROM ai_evidence WHERE id=?", (eid,)
            ).fetchone()
            meta = json.loads(evidence["metadata_json"])
            assert meta["candidate_id"] == row["subject_id"] and meta["delegated_review"]
            assert evidence["speech_revision"] == 1
    issues = {i["type"] for i in tools.readiness(ctx, run)["issues"]}
    assert "audio_review_required" not in issues


def test_chunks_are_reviewed_concurrently(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    monkeypatch.setattr(audio_review, "CHUNK_SIZE", 1)
    barrier = threading.Barrier(2, timeout=10)

    def answer(ids):
        barrier.wait()  # both chunk requests must be in flight at once
        return _turn([_pass(i) for i in ids])

    reviewer = _Reviewer(answer)
    result = _review(ctx, run, reviewer)
    assert result["passed"] == 2
    assert sorted(ids for _m, ids in reviewer.requests) == sorted([c["id"]] for c in candidates)


def test_invalid_chunk_and_foreign_ids_are_not_reviewed(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    monkeypatch.setattr(audio_review, "CHUNK_SIZE", 1)
    first, second = (c["id"] for c in candidates)

    def answer(ids):
        if ids == [first]:
            # A verdict for the other chunk's candidate must be ignored.
            return _turn([{"candidate_id": second, "outcome": "fail", "issues": ["x"]}])
        return AITurn({"role": "assistant", "content": "not json"}, [], {})

    result = _review(ctx, run, _Reviewer(answer))
    assert result["status"] == "ok" and result["reviewed"] == 0
    assert {n["candidate_id"]: n["reason"] for n in result["not_reviewed"]} == {
        first: "missing from the answer", second: "invalid reviewer answer",
    }
    assert _reports(ctx, run) == []


def test_failed_verdict_is_recorded_and_returned(voiced):
    ctx, _create, run, candidates = voiced
    bad = candidates[0]["id"]

    def answer(ids):
        return _turn([
            {"candidate_id": i, "outcome": "fail", "heard_text": "mốt",
             "issues": ["wrong tone"], "severity": "major"} if i == bad else _pass(i)
            for i in ids
        ])

    result = _review(ctx, run, _Reviewer(answer))
    assert result["status"] == "error"
    assert [(f["candidate_id"], f["heard_text"], f["issues"]) for f in result["failed"]] == [
        (bad, "mốt", ["wrong tone"])
    ]
    assert result["issues"][0]["type"] == "audio_review_failed"
    report = {r["subject_id"]: json.loads(r["report_json"]) for r in _reports(ctx, run)}[bad]
    assert report["status"] == "fail" and report["issues"][0]["detail"] == "wrong tone"
    types = {(i["type"], i.get("candidate_id")) for i in tools.readiness(ctx, run)["issues"]}
    assert ("audio_review_required", bad) in types


def test_partial_provider_failure_keeps_the_answered_chunks(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    monkeypatch.setattr(audio_review, "CHUNK_SIZE", 1)
    first, second = (c["id"] for c in candidates)

    def answer(ids):
        if ids == [second]:
            raise FrameFlowError(ErrorCode.PROVIDER_RATE_LIMITED, "429", status_code=429)
        return _turn([_pass(i) for i in ids])

    result = _review(ctx, run, _Reviewer(answer))
    assert result["status"] == "ok" and result["passed"] == 1
    assert [n["candidate_id"] for n in result["not_reviewed"]] == [second]
    assert [r["subject_id"] for r in _reports(ctx, run)] == [first]
    # Asked again for only the missing one, it completes the review.
    again = _review(ctx, run, _Reviewer(), command_id="review-2", candidate_ids=[second])
    assert again["passed"] == 1
    assert "audio_review_required" not in {i["type"] for i in tools.readiness(ctx, run)["issues"]}


def test_all_chunks_failing_with_a_retryable_error_raises(voiced, monkeypatch):
    ctx, _create, run, _candidates = voiced
    monkeypatch.setattr(audio_review, "CHUNK_SIZE", 1)

    def answer(_ids):
        raise FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "down", status_code=503)

    with pytest.raises(FrameFlowError) as raised:
        _review(ctx, run, _Reviewer(answer))
    assert raised.value.code == ErrorCode.PROVIDER_UNREACHABLE
    assert _reports(ctx, run) == []


def test_replay_writes_nothing_twice_and_asks_no_model(voiced):
    ctx, _create, run, candidates = voiced
    _review(ctx, run, _Reviewer())
    replay = _Reviewer()
    result = _review(ctx, run, replay, candidate_ids=[c["id"] for c in candidates])
    assert result["passed"] == 2 and replay.requests == []
    assert len(_reports(ctx, run)) == 2


def test_silent_candidate_fails_without_the_model(voiced):
    ctx, _create, run, candidates = voiced
    silent = candidates[0]["id"]
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_audio_candidates SET report_json=? WHERE id=?",
            (json.dumps({"status": "fail", "issues": [
                {"type": "silent_audio", "detail": "Almost all audio is silent."}
            ]}), silent),
        )
    reviewer = _Reviewer()
    result = _review(ctx, run, reviewer)
    assert [f["candidate_id"] for f in result["failed"]] == [silent]
    assert result["failed"][0]["source"] == "technical_check"
    assert all(silent not in ids for _m, ids in reviewer.requests)


def test_reused_voice_candidates_are_reviewable(voiced):
    ctx, create, run, candidates = voiced
    again = _retry(ctx, create, run)
    result = _review(ctx, again, _Reviewer())
    assert result["passed"] == 2
    assert {r["subject_id"] for r in _reports(ctx, again)} == {c["id"] for c in candidates}
    assert "audio_review_required" not in {
        i["type"] for i in tools.readiness(ctx, again)["issues"]
    }


def test_record_review_refuses_delegated_evidence(voiced):
    ctx, _create, run, candidates = voiced
    _review(ctx, run, _Reviewer())
    report = json.loads(_reports(ctx, run)[0]["report_json"])
    run["turn_count"] += 1
    with pytest.raises(ValidationFailed):
        tools.record_review(
            ctx, run, scope="audio", subject_id=candidates[0]["id"],
            evidence_ids=report["evidence_ids"], outcome="pass", summary="ok", findings=[],
        )


def test_unknown_ids_are_refused(voiced):
    ctx, _create, run, _candidates = voiced
    with pytest.raises(ValidationFailed):
        _review(ctx, run, _Reviewer(), candidate_ids=["nope"])


def test_coordinator_retries_the_tool_call_and_adds_its_usage(
    run_context, source_with_active_set, project, clock
):
    ctx, create = run_context
    view = create(source_with_active_set[0])
    call = {"id": "r1", "name": "review_audio_candidates", "arguments": {}}
    turns = []
    dispatched = []

    def generate(_ctx, _conn, messages, *_a, **_k):
        turns.append([dict(m) for m in messages])
        if len(turns) == 1:
            return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    def dispatch(_ctx, run, name, _args):
        dispatched.append(run["command_id"])
        if len(dispatched) == 1:
            raise FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "down", status_code=503)
        return {"status": "ok", "passed": 3, "provider_usage": {"input_tokens": 7}}

    _drain(_coordinator(ctx, generate, dispatch))
    row = ctx.db.connection().execute(
        "SELECT state, step FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()
    assert (row["state"], row["step"]) == ("queued", "tool")
    clock.advance(10)
    _drain(_coordinator(ctx, generate, dispatch))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert dispatched[0] == dispatched[1]  # the same call, so its reports stay idempotent
    result = next(m for m in turns[1] if m.get("role") == "tool")
    assert "provider_usage" not in json.loads(result["content"])
    usage = json.loads(ctx.db.connection().execute(
        "SELECT usage FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()["usage"])
    assert usage.get("input_tokens", 0) >= 7


def test_real_dispatch_lets_a_retryable_review_error_reach_the_coordinator(
    run_context, source_with_active_set, project, clock, monkeypatch
):
    """Through the real dispatch_tool: a provider outage is retried, not charged as a repair."""
    ctx, create = run_context
    view = create(source_with_active_set[0])
    call = {"id": "r1", "name": "review_audio_candidates", "arguments": {}}
    ran = []

    def review(_ctx, run, **_kwargs):
        ran.append(run["command_id"])
        if len(ran) == 1:
            raise FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "down", status_code=503)
        return {"status": "ok", "passed": 3}

    monkeypatch.setattr(audio_review, "review_audio_candidates", review)
    turns = []

    def generate(_ctx, _conn, messages, *_a, **_k):
        turns.append(1)
        if len(turns) == 1:
            return AITurn({"role": "assistant", "tool_calls": [call]}, [call], {})
        return AITurn({"role": "assistant", "content": "Done"}, [], {})

    _drain(_coordinator(ctx, generate, tools.dispatch_tool))
    row = ctx.db.connection().execute(
        "SELECT state, step, repair_count FROM ai_runs WHERE id=?", (view.id,)
    ).fetchone()
    assert (row["state"], row["step"], row["repair_count"]) == ("queued", "tool", 0)
    clock.advance(10)
    _drain(_coordinator(ctx, generate, tools.dispatch_tool))
    assert runs.get_run(ctx, project.id, view.id).state == "completed"
    assert len(ran) == 2 and ran[0] == ran[1]  # the same tool call ran again


def test_dispatch_still_reports_a_non_retryable_review_error_to_the_model(
    run_context, source_with_active_set, monkeypatch
):
    ctx, create = run_context
    create(source_with_active_set[0])
    run = dict(runs.claim(ctx.db), command_id="c")

    def review(*_a, **_k):
        raise FrameFlowError(ErrorCode.PROVIDER_UNREACHABLE, "no", status_code=503,
                             details={"auto_retry": False})

    monkeypatch.setattr(audio_review, "review_audio_candidates", review)
    result = tools.dispatch_tool(ctx, run, "review_audio_candidates", {})
    assert result["status"] == "error"
    assert result["issues"][0]["type"] == str(ErrorCode.PROVIDER_UNREACHABLE)


def _answer_with(**fields):
    return lambda ids: _turn([{**_pass(i), **fields} for i in ids])


def test_a_pass_without_heard_text_is_not_reviewed(voiced):
    ctx, _create, run, _candidates = voiced
    result = _review(ctx, run, _Reviewer(_answer_with(heard_text="  ")))
    assert result["passed"] == 0 and _reports(ctx, run) == []
    assert {n["reason"] for n in result["not_reviewed"]} == {
        "the reviewer did not say what it heard"
    }


def test_a_pass_that_heard_something_else_is_not_reviewed(voiced):
    ctx, _create, run, _candidates = voiced
    result = _review(ctx, run, _Reviewer(_answer_with(heard_text="completely different words")))
    assert result["passed"] == 0 and _reports(ctx, run) == []
    assert {n["reason"] for n in result["not_reviewed"]} == {
        "the heard text does not match spoken_text"
    }


def test_a_pass_tolerates_case_and_punctuation_in_heard_text(voiced):
    ctx, _create, run, _candidates = voiced

    def answer(ids):
        return _turn([{**_pass(i), "heard_text": _SPOKEN[i].upper() + "!"} for i in ids])

    assert _review(ctx, run, _Reviewer(answer))["passed"] == 2


def test_a_fail_is_recorded_even_when_the_heard_text_differs(voiced):
    ctx, _create, run, _candidates = voiced

    def answer(ids):
        return _turn([
            {"candidate_id": i, "outcome": "fail", "heard_text": "", "issues": ["garbled"],
             "severity": "major"}
            for i in ids
        ])

    result = _review(ctx, run, _Reviewer(answer))
    assert len(result["failed"]) == 2 and result["not_reviewed"] == []
    assert {json.loads(r["report_json"])["status"] for r in _reports(ctx, run)} == {"fail"}


def test_a_short_excerpt_is_not_reviewed_and_never_sent(voiced, monkeypatch):
    ctx, _create, run, _candidates = voiced
    real = media_bridge.cut_excerpt
    # Shrink only the first candidate's excerpt: its audio is shorter than the candidate.
    calls = []
    lock = threading.Lock()

    def cut_first(ffmpeg, item, run_, start, end, **kwargs):
        cutout = real(ffmpeg, item, run_, start, end, **kwargs)
        with lock:
            calls.append(cutout)
            first = len(calls) == 1
        return dataclasses.replace(cutout, actual_ms=10) if first else cutout

    monkeypatch.setattr(media_bridge, "cut_excerpt", cut_first)
    reviewer = _Reviewer()
    result = _review(ctx, run, reviewer)
    assert result["passed"] == 1
    assert [n["reason"] for n in result["not_reviewed"]] == [
        "the audio excerpt does not cover the whole candidate"
    ]
    (sent,) = (ids for _m, ids in reviewer.requests)
    assert result["not_reviewed"][0]["candidate_id"] not in sent


# --- Connections that cannot hear, clips a provider rejects, invalid clips ------------------

_DEAF = {"capabilities": {"text": True, "tools": True, "image": True, "audio": False}}


def _rejected_400():
    return FrameFlowError(
        ErrorCode.PROVIDER_REQUEST_FAILED, "API request rejected (HTTP 400)", status_code=502,
        details={"http_status": 400},
    )


def _segment(text):
    return [type("Cue", (), {"start_ms": 0, "end_ms": 300, "text": text})()]


def test_a_deaf_connection_reviews_local_transcripts_and_sends_no_audio(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    run["connection_snapshot"] = _DEAF
    heard = {"text": None}
    languages = []

    def recognize(_ctx, wav, language):
        languages.append(language)
        return _segment(heard["text"] or "một")

    monkeypatch.setattr(audio_review.local_listen, "recognize", recognize)
    reviewer = _Reviewer(lambda ids: _turn([
        {"candidate_id": i, "outcome": "pass", "heard_text": "(echo)", "issues": [],
         "severity": "none"} for i in ids
    ]))
    result = _review(ctx, run, reviewer)
    (messages, ids), = reviewer.requests
    assert ids == [c["id"] for c in candidates]
    assert not any(b["type"] == "audio" for b in messages[1]["content"])  # text only
    assert "cannot hear audio" in messages[0]["content"]
    header = json.loads(messages[1]["content"][0]["text"].split("\n", 1)[1])
    assert [c["local_transcript"] for c in header["candidates"]] == ["một", "một"]
    assert "rms_dbfs" in header["candidates"][0]["audio_metrics"][0]
    assert set(languages) == {"vi"}
    # "một" matches the first line; the second ("hai") is not proven by its transcript.
    assert result["passed"] == 1
    assert [n["reason"] for n in result["not_reviewed"]] == [
        "the heard text does not match spoken_text"
    ]
    (row,) = _reports(ctx, run)
    report = json.loads(row["report_json"])
    assert report["heard_text"] == "một"  # the local transcript, not the model's echo
    assert report["coverage"] == audio_review.TRANSCRIPT_COVERAGE
    meta = json.loads(ctx.db.connection().execute(
        "SELECT metadata_json FROM ai_evidence WHERE id=?", (report["evidence_ids"][0],)
    ).fetchone()[0])
    assert meta["delivery"] == "local_transcript" and meta["transcript"] == "một"


def test_a_deaf_connection_without_local_asr_reviews_nothing(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    run["connection_snapshot"] = _DEAF
    monkeypatch.setattr(audio_review.local_listen, "recognize", lambda *_a: None)
    reviewer = _Reviewer()
    result = _review(ctx, run, reviewer)
    assert reviewer.requests == [] and result["passed"] == 0 and result["failed"] == []
    assert {n["candidate_id"] for n in result["not_reviewed"]} == {c["id"] for c in candidates}
    assert "local speech recognition is unavailable" in result["not_reviewed"][0]["reason"]
    assert _reports(ctx, run) == []


def test_a_clip_the_provider_rejects_is_isolated_and_not_reviewed(voiced):
    ctx, _create, run, candidates = voiced
    bad, good = candidates[0]["id"], candidates[1]["id"]

    def answer(ids):
        if bad in ids:
            raise _rejected_400()
        return _turn([_pass(i) for i in ids])

    reviewer = _Reviewer(answer)
    result = _review(ctx, run, reviewer)
    assert [ids for _m, ids in reviewer.requests] == [[bad, good], [bad], [good]]
    assert result["passed"] == 1 and result["failed"] == []
    assert result["not_reviewed"] == [{
        "candidate_id": bad, "utterance_id": candidates[0]["utterance_id"],
        "reason": "the AI provider rejected this clip (HTTP 400)",
    }]
    assert [r["subject_id"] for r in _reports(ctx, run)] == [good]


def test_a_reviewer_that_got_no_audio_does_not_fail_the_line(voiced):
    ctx, _create, run, _candidates = voiced

    def answer(ids):
        return _turn([
            {"candidate_id": i, "outcome": "fail", "heard_text": "Audio not available for review",
             "issues": ["Audio clip not attached"], "severity": "major"} for i in ids
        ])

    result = _review(ctx, run, _Reviewer(answer))
    assert result["failed"] == [] and result["status"] == "ok"
    assert {n["reason"] for n in result["not_reviewed"]} == {
        "the reviewer did not receive the audio"
    }
    assert _reports(ctx, run) == []


def test_get_audio_excerpt_gives_a_deaf_connection_a_transcript(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    run["connection_snapshot"] = _DEAF
    monkeypatch.setattr(
        audio_review.local_listen, "recognize", lambda *_a: _segment("một")
    )
    cid = candidates[0]["id"]
    result = media_bridge.audio_excerpt(ctx, run, candidate_id=cid)
    assert "media" not in result
    assert result["audio_transcript"]["text"] == "một"
    assert result["audio_transcript"]["language"] == "vi"
    assert result["audio_metrics"]["duration_ms"] > 0
    assert "cannot hear audio" in result["note"]
    # The transcript is evidence record_review accepts for the candidate.
    run["turn_count"] += 1
    recorded = tools.record_review(
        ctx, run, scope="audio", subject_id=cid, evidence_ids=[result["evidence_id"]],
        outcome="pass", summary="Transcript matches the line.", findings=[],
    )
    assert recorded["status"] == "ok"


def test_get_audio_excerpt_refuses_when_a_deaf_connection_has_no_local_asr(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    run["connection_snapshot"] = _DEAF
    monkeypatch.setattr(audio_review.local_listen, "recognize", lambda *_a: None)
    with pytest.raises(ValidationFailed, match="local speech recognition is not available"):
        media_bridge.audio_excerpt(ctx, run, candidate_id=candidates[0]["id"])


def test_get_frames_refuses_a_connection_that_cannot_see(voiced):
    ctx, _create, run, _candidates = voiced
    run["connection_snapshot"] = {"capabilities": {"image": False}}
    with pytest.raises(ValidationFailed, match="cannot see images"):
        media_bridge.get_frames(ctx, run, [0])


def test_an_empty_excerpt_is_never_emitted(voiced):
    ctx, _create, run, candidates = voiced
    # The candidate is well under 20 s long: this range holds no audio at all.
    with pytest.raises(ValidationFailed, match="No audio in this range"):
        media_bridge.audio_excerpt(
            ctx, run, candidate_id=candidates[0]["id"], start_ms=20_000, end_ms=25_000
        )


def test_valid_audio_block_rejects_empty_and_malformed_payloads():
    import base64
    import struct

    def wav(data: bytes) -> dict:
        fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
        body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data"
        body += struct.pack("<I", len(data)) + data
        raw = b"RIFF" + struct.pack("<I", len(body)) + body
        return {"type": "audio", "mime_type": "audio/wav",
                "data_base64": base64.b64encode(raw).decode()}

    assert media_bridge.valid_audio_block(wav(b"\x00\x01" * 800))
    assert not media_bridge.valid_audio_block(wav(b""))
    assert not media_bridge.valid_audio_block(
        {"type": "audio", "mime_type": "audio/wav", "data_base64": "bm90IGF1ZGlv"}
    )
    assert not media_bridge.valid_audio_block(
        {"type": "audio", "mime_type": "audio/mpeg", "data_base64": ""}
    )


def test_record_review_refuses_evidence_the_model_never_received(voiced):
    ctx, _create, run, candidates = voiced
    cid = candidates[0]["id"]
    heard = media_bridge.audio_excerpt(ctx, run, candidate_id=cid)
    rejected = media_bridge.audio_excerpt(ctx, run, candidate_id=cid)
    run["turn_count"] += 1
    # The provider rejected this clip (the coordinator marks it), so it cannot back a review.
    with ctx.db.transaction() as tx:
        tx.conn.execute(
            "UPDATE ai_evidence SET metadata_json=json_set(metadata_json,'$.unseen',json('true')) "
            "WHERE id=?", (rejected["evidence_id"],),
        )

    def review(eid):
        return tools.record_review(
            ctx, run, scope="audio", subject_id=cid, evidence_ids=[eid], outcome="pass",
            summary="ok", findings=[],
        )

    with pytest.raises(ValidationFailed, match="never received"):
        review(rejected["evidence_id"])
    # Audio sent before the connection was known to be deaf was never heard either.
    run["connection_snapshot"] = _DEAF
    with pytest.raises(ValidationFailed, match="never received"):
        review(heard["evidence_id"])
    run["connection_snapshot"] = {}
    assert review(heard["evidence_id"])["status"] == "ok"


def test_a_short_tail_past_the_excerpt_limit_still_covers_the_candidate(voiced, monkeypatch):
    ctx, _create, run, candidates = voiced
    # Candidates of ~400 ms with 300 ms excerpts: the 100 ms tail is too short to cut alone.
    monkeypatch.setattr(audio_review, "MAX_EXCERPT_MS", 300)
    assert all(400 <= audio_review._listen_ms(c) < 500 for c in candidates)
    reviewer = _Reviewer()
    result = _review(ctx, run, reviewer)
    assert result["passed"] == 2 and result["not_reviewed"] == []
    for row in _reports(ctx, run):
        assert len(json.loads(row["report_json"])["evidence_ids"]) == 2  # 0-300 and the tail


def test_anthropic_connections_never_take_audio_and_metadata_wav_is_valid():
    import base64
    import struct

    from frameflow.ai import local_listen

    anthropic = {"connection_snapshot": {"protocol": "anthropic_messages", "capabilities": {
        "image": True, "audio": None}}}
    assert not local_listen.accepts(anthropic, "audio")
    assert local_listen.accepts(anthropic, "image")
    assert local_listen.accepts({"connection_snapshot": {"capabilities": {}}}, "audio")
    # FFmpeg copies source metadata (LIST/INFO) before the audio: the data chunk comes late.
    fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
    info = b"INFO" + b"x" * 4096
    data = b"\x00\x01" * 1600
    body = (b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"LIST"
            + struct.pack("<I", len(info)) + info + b"data" + struct.pack("<I", len(data)) + data)
    raw = b"RIFF" + struct.pack("<I", len(body)) + body
    assert media_bridge.valid_audio_block(
        {"type": "audio", "mime_type": "audio/wav", "data_base64": base64.b64encode(raw).decode()}
    )
