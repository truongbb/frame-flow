# Pipeline controls and resource handling — 16 December 2026

## Behavior

- Video cards use an ordered, full-width step strip. Only the next available step is actionable; running/queued work locks the other actions. Retry is attached to the failed step, including the existing possible-charge acknowledgement. Completed preview rendering leaves final export available as a separate action.
- Starting download affects one source and creates download → proxy. Starting from extraction retains the existing pipeline; starting from translation or voice reuses the active extraction and queues the remaining steps. Existing configuration, reference-voice, revision and dependency checks still apply.
- Progress bars retain accessible task labels without printing a duplicate task title. Operational details (downloaded/total size, speed, remaining time, extraction status and measured percentage) stay visible as small text below the bar. Cancellation uses a responsive circular danger control alongside the bar and requires confirmation. Dialogs render outside card containers, trap keyboard focus, and restore it on close.
- Watermark drawing and selection belong to the watermark section. Subtitle/logo boxes are separate. Object lists are compact and bounded; only the selected watermark has an editor. Preview labels appear on selection, hover or focus to avoid overlapping labels.
- Reference transcript fields display their actual character limits and current counts. Source setup accepts 2,000 characters; the preset uploader retains its 500-character limit.
- The shell has one breadcrumb/back-navigation line. Destructive actions use filled danger styling. Toasts appear at the top center with individual close controls.
- Step spacing follows the card width. Icon controls adapt to their context and use 44 px touch targets. Toolbars, pagination, form controls and workspace actions wrap; narrow setup layouts stack and preserve the preview aspect ratio.
- Model onboarding waits for startup probes, reads installed model/provider status, and rechecks model installation state immediately before issuing install requests. Already installed/installing models are skipped.

## Memory policy

Cold model admission now reserves 2 GiB, while continuing a resident operation needs 0.75 GiB rather than another complete model-load reserve. Critical macOS memory pressure blocks both. macOS dynamic swap occupancy alone is not interpreted as a fixed full swap partition; if the OS pressure signal is unavailable, the existing conservative swap check remains in effect. Storage checks and device allocator limits remain enabled.

Ollama loaded-model detection runs inside the exclusive resource lease before each call. The selected resident model uses the continuing-operation check. Heavy in-process inference and Ollama requests remain serialized.

With less than 4 GiB available after importing its runtime, F5 selects CPU automatically. CPU checkpoint loading uses a read-only memory map before applying EMA weights, reducing an additional anonymous checkpoint allocation. This path is slower and pageable; it does not guarantee every model/input will fit or prevent all kernel failures. Explicit device selection is preserved. Normal Metal runs retain the bounded allocator budget and CPU checkpoint staging.

## Validation

### Resource recovery and platform badge follow-up

- Worker-owned heavy models are released in a job scope before completion is published. The next step therefore starts after the previous model has closed and device caches have been collected.
- Capacity waits run in the worker with a shared 15-minute budget and cancellation. The UI renders an indeterminate purple striped `Initializing` bar using theme accent tokens, without a stale percentage while waiting.
- F5 keeps completed host audio chunks, releases the failed engine, and retries the remaining chunks on a CPU engine for bounded recovery. If recovery cannot fit, the job returns a stable actionable OOM result.
- Platform text pills were removed. Rednote, Bilibili and Douyin use local Simple Icons SVG marks in the thumbnail's top-left corner with an accessible tooltip; attribution is in `apps/desktop/src/assets/platforms/README.md`.
- Follow-up tests: 118 backend tests passed (2 optional real-model tests skipped); all 279 UI tests and 88 packaging tests passed. TypeScript, scoped ESLint, Ruff and mypy pass. Runtime source comparison matches all 231 Python/SQL files. Thumbnail logos and initializing stripes were inspected at 1120 and 1440 px. These tests use fake inference engines; real F5 recovery is not yet validated.
- The follow-up macOS app bundle was rebuilt with the purple theme tokens. Bundled resource verification returned no problems, all 231 Python/SQL files matched, and the isolated packaged-engine smoke reached ready with probes complete and FFmpeg integrity verified, then exited with code 0.

### Voice resume and invalid shortening follow-up

The reported voice failure is `TRANSLATION_RESPONSE_INVALID` from optional local sentence shortening, not a memory error. A read-only check found 38 ready voice records among 134 cues; the completed audio remained cached. Invalid shortening previously propagated out of the whole voice handler, so retry could stop at the same cue. The progress loop also restarted at zero while revisiting cached cues.

The voice handler now counts current audio only after checking both raw and fitted files, skips those completed cues, and starts measured progress from that count. Missing files are marked stale and regenerated through the existing cache path. An invalid optional shortening response keeps the original translation/audio, records the cue as a duration overflow requiring review, and lets subsequent cues run. It never truncates audio or renders unresolved overflows. Regression coverage verifies interruption/retry, invalid shortening, retry after shortening recovery, missing raw files and dependency checks: 73 passed, 1 optional real-model test skipped; Ruff and mypy passed.

The macOS app was repackaged with the updated engine and its signature verified. All 231 bundled Python/SQL sources matched; static resource verification and the isolated packaged-engine startup/shutdown smoke passed (exit 0). The user's actual synthesis job was not restarted or edited.

### Running step elapsed time

Progress details now include `Elapsed mm:ss` (or `h:mm:ss`) while a step runs, including resource initialization. The timer uses the engine's current-attempt `started_at` from snapshots or the running state-change event timestamp; it survives navigation/reconnection and resets for a new attempt. Queued jobs and missing/invalid timestamps do not display an invented timer. Timers stop on unmount or when the start timestamp clears, and do not announce every tick to screen readers. Transfer details remain visible; the time label wraps as one unit on narrow cards. This is elapsed wall time for the current attempt, including initialization, rather than an ETA or a sum of previous retries.

The full UI suite passed 282 tests, including clock advancement, remount, initialization, retry reset, event/snapshot timing and timer cleanup. TypeScript and scoped ESLint passed (existing Fast Refresh warnings only).

### Per-video Logs and complete breadcrumb

The source workspace now has a fourth Logs tab. It displays the video's step/attempt history and recent worker logs with timestamps, severity and attempt number, a warning/error filter, manual refresh and a pausable three-second refresh while visible. Reads are project-scoped. Worker records are attributed to the active video/thread, redacted before persistence and again before API delivery, and limited to two rotating 2 MiB files per video. No model response body or global log is copied into another video's history. Historical jobs retain status/error history; detailed logs only exist for runs started with this version.

The video breadcrumb now resolves the batch name and link: Workspace / project / batch / Video. The parent back button remains in the shared breadcrumb line. The fourth tab and log panels were visually checked at 760, 1120 and 1440 px.

F5 unexpected exceptions now record their stage and full redacted traceback in the video's logs, with a stage/type message in the job detail. The generic card no longer tells users to replace their reference for every `TTS_LOCAL_FAILED`.

#### Traced namespace-package failure

The actual `NotADirectoryError` now has a high-confidence cause: the running app bundle was replaced during F5 reload. The sidecar began at 14:35:40 from the original target bundle. That bundle's replacement birthtime is 14:58:47; the error was logged at 14:59:44.636; `site-packages/f5_tts` was only recreated at 15:00:52 and its config at 15:00:53. The runtime tree finished copying around 15:03:05. These are local times on 16 December 2026.

`f5_tts` is a namespace package (no `__init__.py`). `F5Engine.load` reads `importlib.resources.files("f5_tts")` to locate `configs/F5TTS_Base.yaml`. Ollama shortening releases the resident F5 model, so the following audio synthesis reloads it and reads that package path again. Python 3.12's `MultiplexedPath` raises `NotADirectoryError("MultiplexedPath only supports directories")` when an already imported namespace directory disappears. A pure-stdlib temporary-directory reproduction using the bundled Python confirmed exactly this exception, without importing torch or running inference. The old incident did not retain a traceback, so the exact historical syscall is not independently recorded; the resource mechanism, timing and reproduction align closely.

The fix is build isolation: compile native code with `tauri build --no-bundle`, stage the resulting executable under a fresh artifact target, then invoke `tauri bundle` with `CARGO_TARGET_DIR` pointing to that target. Never replace a bundle while its app/sidecar is running. This build is emitted separately under `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-16-video-logs/`. Reference clips and installed model weights do not need replacement for this failure mechanism.

Validation: all 284 UI tests passed, plus 118 backend tests (1 optional real-model test skipped), scoped Ruff, mypy and ESLint. Coverage includes per-video/project isolation, secret redaction, traceback capture, bounded log rotation, polling cleanup, breadcrumb linking and four-tab navigation.

The final isolated app is `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-16-video-logs/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app`. Signature verification passed; static resource validation returned no problems; all 232 bundled Python/SQL files matched source. The isolated packaged-engine smoke reached ready with probes complete and exited cleanly with code 0. The old bundle's F5 config inode/mtime/ctime remained unchanged across isolated bundling. The user's synthesis job was not restarted; actual F5 inference/recovery is still unverified.

- Backend integration: 162 passed, 2 optional real-model tests skipped.
- Final UI suite: 278 passed after the accessibility-label and responsive adjustments.
- TypeScript and frontend ESLint pass (0 errors, 28 existing warnings). Ruff, mypy and whitespace checks pass.
- Rendered desktop previews were inspected at 760, 920, 1120 and 1440 px, including dark/light themes, long labels, multiple watermarks, active/error/ready cards, cancellation controls and centered toast dismissal. Screenshots are retained under the chat visualization directory. Temporary fixture pages are removed before building.
- No stress test, real F5 synthesis or full video render was performed for these changes.

## Verified application

`apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app`

The final production web build and native app bundle completed. The application has a local ad-hoc signature and passes `codesign --verify --deep --strict`. All 231 bundled Python/SQL files match current engine source; pinned resource validation passes. The isolated packaged-engine smoke test reached ready with probes complete and FFmpeg integrity verified, passed its doctor check, and shut down with exit code 0. The final UI suite passed all 278 tests after operational progress details were restored. All 88 packaging tests passed.


## Completed step navigation and subtitle regeneration

Completed video-card steps now open their existing detail screens: Download opens Setup, Subtitles opens Subtitle extraction, and Translation/Voice/Render open the Editor. Viewing completed work remains available while a later step runs. Unstarted steps keep the sequential processing action.

A separate two-arrow regeneration control appears on the completed Subtitles step on hover or keyboard focus (always shown on touch devices). It asks for confirmation, requests a fresh extraction using the current source hash/config revision, and opens Subtitle extraction. It does not retry the old voice job. The confirmation explains conditional replacement review and the need to regenerate downstream translation/voice.

Source summaries expose only `pending_extraction_id`; the complete pending extraction remains detail-only. A card links directly to replacement approval and blocks new downstream processing while replacement review is pending. The extraction page refreshes when its started job finishes, labels the replacement action `Use new subtitles`, and explicitly explains automatic activation when there is no replacement to approve. OCR review flags are reviewed in the Editor.

TTS overflow copy recommends checking repeated/short subtitle timing and regenerating subtitles if needed. Stale-input copy explains that retry retains frozen inputs. A dedicated `Restart Translation and Voice` card action starts a fresh chain using current revisions. An explicit translation restart atomically retires paused stale/overflow localization jobs so their orphaned chain tails no longer prevent the new run. Running/queued jobs and unknown provider outcomes continue to block restart; existing audio and extraction artifacts are retained.

Validation: all 293 UI tests pass; 88 backend tests covering source start, extraction API, intake, batch listing and chain handling pass. Scoped TypeScript/build, ESLint, Ruff, mypy and whitespace checks pass. Native packaging and bundle smoke validation are recorded separately below when complete. User project jobs are not started by these checks.

The added completion-refresh regression also passed (11/11 extraction-screen tests), verifying that replacement approval appears without manually leaving the page. The native executable was built with `bundle.resources=[]` and `--no-bundle` to avoid repeatedly copying the Python runtime, then placed in a cloned app with the current wheel installed. The executable embeds frontend `index-cswHq8gi.js`; all 232 Python/SQL files match source. `codesign --verify --deep --strict`, pinned-resource validation and packaged sidecar startup/shutdown smoke all pass. Smoke reports complete probes, `h264_videotoolbox`, verified FFmpeg integrity and exit 0 with no problems.

Usable app: `/Users/buibatruong/.codex/artifacts/frameflow/2026-12-16-subtitle-review/FrameFlow.app`. The running `2026-12-16-ocr-consensus` app and the user's jobs were not replaced/restarted. No end-to-end synthesis was started by this change.
