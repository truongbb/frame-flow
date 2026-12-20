# AI run turn limit and evidence loop

Inspected the persisted checkpoint for run `323511a4-7d6b-4320-b661-6d99bd175a9f`.
Its 20 model turns requested `get_frames` 20 times (160 frame artifacts),
`get_audio_excerpt` 34 times and `get_quality_report` once. Many arguments repeat;
there are only 17 distinct tool/argument pairs. No AI content revision was saved.
The existing 67 subtitle cues and 67 translations remain at editor revision 71.
This was repeated evidence collection, not one translation request per cue.

The coordinator discards raw media after a model turn to bound context size.
Evidence IDs remain, but this model did not persist observations or advance to
content changes. The trace does not establish whether the proxy interpreted
all the supplied media correctly.

Changes:

- Create/resume accepts a total turn budget up to 200. Resume can increase the
  existing run's limit without resetting turn/repair counters, content, media,
  usage, or message history. An exhausted run proceeds to the next model request
  rather than immediately revisiting the same failed completion gate.
- Resume validates editor/connection pins. Unknown tool outcomes still block
  replay. Unknown model requests require explicit `retry_model_request=true`;
  no tool from an unreceived model response has executed. The UI explains the
  possible duplicate provider charge and requires a checkbox. No automatic retry.
  Limits cannot be decreased on resume.
- A per-run request timeout (1–300 seconds) is stored in the checkpoint without
  changing the pinned connection. It is forwarded to the actual HTTP request.
- The paused-run UI exposes the total limit and submits it with Resume.
- Batch instructions ask for all subtitle corrections/translations in one
  `apply_segment_changes` call, with scene batches if response size requires it.
  Existing whole-source context and multi-command tool support are retained.
- After two consecutive evidence-only turns that repeat earlier requests, source
  frame/audio tools are withheld for one turn. The model must use existing
  evidence to save supported findings/corrections or request review. If it still
  requests a withheld tool, the run pauses with a specific issue; quality gates
  are never automatically passed.

Validation: AI backend suite 51 passed; AI/Editor UI suite 82 passed;
TypeScript, Ruff, frontend build and bundle signature verification passed.
A SQLite backup was made before resuming the real run. Subtitle rows were
hashed and verified unchanged after restarting the updated app.

A mocked model response with one tool call was also run through the real
coordinator/content bridge: all 67 subtitle/translation pairs were saved in
one model turn and one content revision. This verifies batch persistence,
not the live provider's translation quality or compliance with the prompt.

The real run was resumed in the native UI from 20/20 to 20/40 and sent turn 21.
After about 61 seconds it paused at `request_unknown`, with no received model
response and no applied subtitle changes. The connection's timeout was 60s;
the generic unknown-outcome error does not identify the exact transport cause.

The final native build exposes explicit model retry and a per-run timeout.
The same run was explicitly resumed again with total limit 40 and timeout 300s,
without executing tools from the missing turn-21 response or resetting counts.

Live result: turn 22 returned ONE `apply_segment_changes` call containing all
67 patch commands. It saved editor revision 72: 67 translated texts changed,
2 source texts corrected, and all cue IDs/timings/voice-enabled settings retained.
All 194 earlier evidence rows remain. The before/after content revision is
visible in the native UI. At the final check, the run was executing turn 23/40;
speech generation and final media quality had not yet been verified.

## Voice continuation

The coordinator saved speech plan revision 1 with 62 utterances at editor
revision 72 and queued TTS job `60bbfa8c-b94c-4fdc-a9f6-8b2724098a90` using
the existing F5 local provider/reference. Source/translation review attempts
correctly rejected revision-71 evidence after the subtitle edit.

Follow-up fixes (53 AI tests pass): stale-review errors now explain which
evidence tools to call and require NEW evidence IDs on the next model turn;
explicit Resume after a repeated review issue gives the model a correction
turn rather than immediately failing the same gate. Counters and saved results
are retained; stale evidence and unknown tool outcomes remain blocked.

The active TTS job is being left running while these fixes are prepared.
Native stack sampling confirms CPU flash-attention inference. The existing
device admission rule selects CPU when load-time available memory is below
4 GiB; the reference is 13.82 seconds. No provider/reference or memory safety
limits were changed to accelerate generation.

## Voice finished; Editor reads the AI voice track

TTS job `60bbfa8c…` completed: 62/62 candidates ready and the AI voice track
(artifact `3883133f…`) was assembled at editor revision 72, speech revision 1.
The run then paused at `waiting_review`: the two review attempts still cited
revision-71 evidence (the fixed messaging is in the engine, but the running app
had not been restarted).

Editor/preview previously read only the legacy `source_voice_tracks`, so the AI
track appeared missing. New `services/ai_voice.current_ai_voice` returns the
newest AI track built for the latest speech plan at the current editor
revision (all selected candidates ready). Editor state, preview manifest and
render snapshots (Editor render / chain preview) fall back to it when no
legacy track is current. Any subtitle edit or new speech revision makes it
non-current. Regression test added in `tests/engine/ai/test_media_tools.py`.
Against the real DB (read-only): track `current`, 67/67 segments `ready`.

Engine suite: 1450 passed, 22 skipped; one pre-existing failure deselected
(`test_engine_never_resolves_media_tools_or_spawns_sys_executable`, flags the
new `engine/frameflow/optional_runtime.py`). The wheel was reinstalled into
`FrameFlow-resume.app` and re-signed; the app must be restarted to load it.

## Resume after restart: too many tool calls

After restart + Resume (turn 25/40) the model asked for fresh evidence with
more than 8 tool calls. The coordinator discarded that whole response and
paused ("too many tools for one turn"), so another Resume would repeat it.
Now the first 8 calls run and the rest receive a `skipped` result asking the
model to re-issue them next turn; it is not counted as a tool failure/repair.
Test: `test_extra_tool_calls_are_deferred_not_discarded`. Engine suite 1451
passed (same pre-existing deselect). Wheel reinstalled, app re-signed/restarted.

## Review gate rejected already-fixed findings; repair budget

With fresh revision-72 evidence, `record_review` still failed: the model listed
corrections it had already applied (`"status": "resolved"`) and any finding
blocked `pass`. A passing review may now list findings only when every one is
marked `resolved`; open findings still block it, and only open findings are
returned as issues. The tool description states the rule.

The run had used all 3 repairs. Resume now accepts `max_repairs` (up to 10,
never lower than the current limit) without resetting counters; the paused-run
UI has a "Total repair limit" field. Tests: engine 1452 passed (same
pre-existing deselect), AI/Editor UI 83 passed, TypeScript passed.

The AI also saved speech plan revision 2: 26 longer utterances covering all
67 cues, all with new spoken text, so TTS re-synthesizes them on CPU.
The app restart waits for that TTS job, since recovery would fail a running job.
