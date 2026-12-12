# FrameFlow Phase 1 Full Implementation Plan

> For agentic workers: use the subagent-driven or executing-plans skill to implement this plan task by task. Each checkbox is a separately verifiable step. Do not start implementation until the user approves this plan.

## Goal

Build a private cross-platform desktop application for macOS ARM64 and Windows x64. The user can paste one or many Bilibili/Douyin URLs or import local video files, download them locally, extract burned-in subtitles or spoken dialogue, translate to Vietnamese, generate Vietnamese voice audio, edit subtitle/timing/blur/watermark settings, preview the result, and render a final MP4 locally.

## Architecture

The application has three runtime parts in one repository:

1. Tauri 2 and Rust provide the native window, file dialogs, application lifecycle, permissions and packaged sidecar startup.
2. React and TypeScript provide the project library, batch intake, editor, preview and progress UI.
3. A Python 3.12 FastAPI sidecar provides the local API, SQLite persistence, job runner, source adapters, OCR/ASR, translation/TTS adapters and FFmpeg rendering.

The React UI never invokes FFmpeg, reads provider secrets or owns durable job state. It calls the authenticated loopback API. The Python service never trusts a path received from the UI until it resolves inside an allowed project root. FFmpeg is the only component that writes final media.

## Technology decisions

- Shell: Tauri 2, Rust stable pinned by rust-toolchain.toml.
- UI: React, TypeScript, Vite, Zustand, React Testing Library and Vitest.
- Python: 3.12 pinned by pyproject.toml and the packaging build images.
- API: FastAPI, Uvicorn, Pydantic v2, WebSocket progress.
- Persistence: one application-wide SQLite database (WAL mode, explicit SQL migrations, repository functions) in the OS application-data directory. A project is a user-selected folder plus a `projects` row; it holds media files, not its own database.
- Queue: one FIFO worker over the single application database, serving all projects in enqueue order; no Redis or n8n in phase 1.
- Source: the standalone yt-dlp executable, managed outside the app bundle so it can be updated without an app release (see "Source tooling and credentials"); isolated Bilibili and Douyin adapters; local-file adapter.
- Media probe: ffprobe JSON.
- OCR: OpenCV frame sampling plus one OCR backend selected by Task 0 from benchmarked candidates: RapidOCR (Paddle-derived models on ONNX Runtime) and PaddleOCR. ONNX is not assumed to be a drop-in replacement; the chosen model/backend pair is pinned after measurement.
- ASR: one backend selected by Task 0 from faster-whisper (CPU on Mac, CUDA on Windows), SenseVoice and Paraformer through FunASR tooling, and mlx-whisper on Mac. The selected backend must produce usable cue-level timestamps, not only accurate text.
- Source separation: optional vocals/background split. Candidates are Demucs (htdemucs) and audio-separator; the backend is selected by Task 0, which measures quality and speed.
- Translation and TTS: provider-neutral interfaces with exactly one configured implementation each for the first release. Translation uses a structured-output LLM API with a per-preset glossary; the Vietnamese TTS provider is chosen in Task 0 from Azure, Google Cloud, FPT.AI, Viettel AI and ElevenLabs.
- Render: pinned FFmpeg subprocess; NVENC, VideoToolbox or libx264 selected only after a real encode probe.
- Subtitle preview: JASSUB (libass compiled to WASM) renders the same ASS file the renderer burns in, with pinned fonts. It brings preview closer to the final render but does not replace the FFmpeg preview-render verification path.
- Secrets: OS keychain through keyring for provider keys and for the encryption key of stored source cookies; no secrets in SQLite or project files.
- Packaging: Task 0/Task 12 choose between a PyInstaller sidecar and a bundled python-build-standalone interpreter with a uv-managed, hash-pinned environment. Either way, build separately on Mac ARM64 and Windows x64 and test on a clean target. ML wheel compatibility, CUDA prerequisites, model size and licenses are verified regardless of the packaging mechanism.

## Non-goals

- VPS processing, remote web administration, public multi-user accounts, Telegram, Facebook publishing, TikTok publishing and n8n.
- Always-on execution while both computers are off.
- Full CapCut-style non-linear editing, arbitrary keyframes, transitions marketplace or mobile app.
- Bypassing CAPTCHA, platform access controls or login restrictions.

## Global invariants

- Media positions and durations are integer milliseconds in source time. Lifecycle timestamps are UTC ISO-8601 strings ending in Z; SQLite and API use the same serialized representation.
- Mask/crop coordinates are normalized to the orientation-correct source display frame before crop/mirror; watermark coordinates are normalized to the final output frame. Both use top-left origin and rectangles (x, y, width, height); finite values, positive area and frame containment are required.
- All media paths are relative to a project root and normalized before filesystem access.
- Every artifact has a SHA-256 hash, producer step, producer configuration hash and creation time.
- Local cache identity is the hash of the complete semantic request: every input that can change the result, including adjacent context, glossary, provider, model, voice and configuration version. A request whose outcome is unknown after it was sent is never resent automatically.
- A retry never overwrites an existing artifact; it creates a new attempt and promotes the successful artifact.
- Attempt fence: a result is promoted into current state only if its JobAttempt is still the job's active attempt, the job is in an allowed state (running), and its input revision/hash still matches. Any other result is kept only as a cache artifact.
- Source files are immutable. Rendered files are new files.
- User-visible failure messages have a stable error code, a safe summary and a detailed diagnostic available locally.
- Logs redact cookies, authorization headers, API keys, signed URLs and raw provider response bodies.
- Phase 1 defaults to one active render job. Concurrency is a measured setting, not a guessed optimization.

## Repository structure

    apps/desktop/
      src/app/
      src/features/projects/
      src/features/sources/
      src/features/jobs/
      src/features/editor/
      src/features/settings/
      src/lib/
      src-tauri/src/
    engine/frameflow/
      api/
      db/
      domain/
      jobs/
      media/sources/
      media/extraction/
      media/localization/
      media/render/
      providers/
      security/
      logging/
    tests/
      engine/
      ui/
      fixtures/
    fixtures/media/
    packaging/
      pyinstaller/
      ffmpeg/
      icons/
    docs/

## Domain model and database contract

The following entities are the shared contract. Implement them before feature-specific code.

Project:

- id: UUID string
- name: user-visible string
- root_path: absolute path selected by the user
- created_at, updated_at: UTC ISO timestamps
- schema_version: integer

Preset:

- id: UUID string; name: user-visible string; revision: integer starting at 1
- extraction_defaults: mode, normalized source-frame region, sample_fps, ocr_merge_gap_ms, asr/ocr model IDs
- render_spec_defaults: subtitle style, masks, watermarks (immutable preset-asset IDs, see below), transform, audio (including music mode) and output values, with the same validation as RenderSpec
- voice: TTS provider/model/voice ID; translation_profile: provider/model, prompt revision and glossary (source term → Vietnamese term)
- fitting: max_speed (default 1.2, configurable 1.0–1.5), allow_gap_borrow (default true), auto_shorten (default true)
- separation: off, auto, required
- auto_run_until: none, extracted, voiced, preview_rendered (default preview_rendered)
- created_at, updated_at: UTC ISO timestamps
- Presets are application-wide. Their image/font assets are preset-owned files stored under `<app-data>/presets/<preset_id>/assets/` with SHA-256 hashes; a preset asset cannot be deleted while any preset revision references it.
- Applying a preset freezes it: at batch creation the complete preset value (every field above) is stored in Batch.applied_preset, and preset assets are copied into the destination project as new project-owned immutable artifacts (hash-verified), with their IDs remapped in the frozen value. Each imported source then copies from Batch.applied_preset into its ExtractionConfig, RenderSpec and SourceVideo.localization_settings. Later preset edits or deletion never modify existing batches or sources.

Batch:

- id: UUID string
- project_id: UUID
- preset_id: UUID nullable; preset_revision: integer nullable
- applied_preset: JSON nullable; the complete frozen preset value with project-remapped asset IDs; the auto-run chain reads auto_run_until and separation from here, never from the mutable preset
- input_count, completed_count, failed_count: integers
- revision: integer incremented whenever counts, status or any member source's review state changes; clients use it to discard older responses
- created_at, started_at, completed_at: nullable UTC timestamps
- status: created, running, needs_review, completed, failed, cancelled

SourceVideo:

- id: UUID string
- batch_id: UUID nullable
- project_id: UUID
- platform: bilibili, douyin, local
- source_ref: sanitized URL or local import identifier
- platform_source_id: string nullable
- source_hash: SHA-256 nullable until downloaded
- source_path: relative path nullable until download/import succeeds
- proxy_path: relative path nullable
- thumbnail_path: relative path nullable
- duration_ms, width, height, frame_rate: nullable media facts
- source_status: queued, downloading, downloaded, failed
- preset_id: nullable UUID; preset_revision: nullable integer
- localization_settings: JSON; voice (provider/model/voice ID), translation_profile (provider/model, prompt revision, glossary) and fitting options, copied from Batch.applied_preset or set manually; changed only through the editor save, which bumps editor_revision
- active_extraction_id: nullable UUID
- editor_revision: integer starting at 1; the single optimistic-concurrency revision for the source's active segment set and RenderSpec
- separation_artifact_ids: nullable vocals/background artifact IDs

Extraction:

- id: UUID string
- source_video_id: UUID
- mode: embedded, ocr, asr, hybrid
- model_name, model_version: strings nullable
- region: normalized rectangle nullable
- config_revision: integer
- status: queued, running, complete, no_content, unsupported, failed
- result_artifact_id: UUID nullable until a complete result is persisted
- error_code: nullable stable code
- confidence_summary: JSON
- warnings: JSON array

ExtractionConfig:

- source_video_id: UUID; revision: integer starting at 1
- mode: embedded, ocr, asr, hybrid (explicit selection; inspect reports candidates, not guaranteed automatic detection)
- region: normalized source-frame rectangle, required for ocr and hybrid
- sample_fps: number, default 2.0, valid range 0.5–5.0
- ocr_merge_gap_ms: integer, default 750; an observed blank frame always breaks a segment
- asr_model_id, ocr_model_id: installed model identifiers
- source_hash: SHA-256; updated_at: UTC ISO timestamp

Segment:

- id: stable UUID within a source video
- extraction_id: UUID
- ordinal: integer
- start_ms, end_ms: integer
- source_text: string
- translated_text: string nullable
- source_confidence: float nullable
- translation_status: pending, complete, stale, context_stale, failed
- review_status: untouched, edited, needs_review, approved
- user_edited_at: nullable UTC ISO timestamp; sticky provenance set on user text/timing/voice/create/split/merge/delete changes. Automatic review flags never clear it. M3 migration 0005 adds/backfills it; M7 maintains it and M4 preserves it.
- source_video_id: UUID
- content_hash: SHA-256 of source_text, translated_text, start_ms, end_ms and voice_enabled; used for dependency and stale-result checks
- updated_at: UTC ISO timestamp; deleted_at: nullable UTC ISO timestamp
- voice_enabled: boolean default true; disabled cues keep subtitles but intentionally contribute silence to generated voice

Phase 1 has one editor per source, so concurrency is controlled by one revision per source (SourceVideo.editor_revision), not per segment. Every editor change goes through one atomic save: compare-and-swap on expected editor_revision and active extraction ID, apply segment commands (create/patch/split/merge/delete) and the RenderSpec, write invalidations, then increment editor_revision, all in one transaction. A mismatch returns 409 REVISION_CONFLICT with the current revision; the UI keeps the unsaved draft. PATCH preserves segment identity. Split creates two new IDs, accepts both source/translated text partitions explicitly, and tombstones the parent. Merge requires temporally adjacent ordered active IDs, creates a new ID and tombstones its parents. Delete tombstones the segment. Job outputs (translations, voice artifacts, extraction results) are written to their own tables/artifacts and attached only after the attempt fence and a content_hash check, never by overwriting editor rows with a stale value. Attaching a result to the active set (for example, writing translated_text) is itself one transaction: it verifies the segment's current content_hash equals the hash the request was built from, writes the value, and increments editor_revision. An editor with an older revision then receives REVISION_CONFLICT on save instead of silently overwriting the new result.

Segments must have 0 <= start_ms < end_ms <= source duration and no overlap in the single dialogue track. Split time must be strictly inside the parent interval. Re-extraction builds a new segment set and stops at waiting_review if existing edits exist: the user chooses to activate the replacement or keep the old set. It never silently overwrites edited text. Old sets and voice artifacts remain available to pinned render snapshots.

VoiceArtifact:

- id: UUID string
- segment_id: UUID
- provider, model, voice: strings
- input_hash, config_hash: SHA-256 strings
- path: relative path
- duration_ms: integer
- status: ready, failed, stale

RenderSpec:

- id: UUID string
- source_video_id: UUID
- revision: integer equal to the SourceVideo.editor_revision of the save that wrote it (no separate RenderSpec concurrency check)
- subtitle_style: font family, size, color, outline, shadow, alignment, margins
- masks: normalized source-frame rectangles with mode blur or solid, blur radius or RGBA fill, and enabled flag
- watermarks: text or immutable image artifact ID, normalized output-frame position/size, opacity and enabled flag
- transform: crop preset, target width/height, mirror, speed
- audio: original volume, voice volume, music mode (original: mix the full original audio at original volume; background_only: use the separated background stem; background_plus_vocals: background stem plus the separated vocals at a low, separate volume). The separated modes require ready separation artifacts.
- output: container, video codec, audio codec, bitrate/preset
- updated_at: UTC timestamp

RenderSnapshot:

- id, project_id, source_video_id: UUIDs; schema_version: 1
- immutable source artifact ID/hash, extraction ID, editor_revision, ordered segment IDs/content hashes and copies of their text/timing
- complete RenderSpec revision/value, extraction configuration revision, voice artifact IDs/hashes and assembled voice-track hash
- watermark image and bundled font artifact IDs/hashes
- selected renderer configuration/version; canonical JSON SHA-256; created_at: UTC ISO timestamp
- separation artifact IDs/hashes when the audio music mode uses them
- Created transactionally on render enqueue after checking expected editor_revision, ready voice artifacts and no unacknowledged overflow. Missing/stale dependencies return DEPENDENCIES_STALE (409) with the affected IDs; no render starts.
- Queued/running renders consume only the snapshot, never mutable editor rows. Later edits make the UI's current output stale but cannot change an existing snapshot or its output.

Artifact:

- id, project_id: UUIDs; source_video_id: nullable UUID for project-level watermark/font assets
- kind: source, proxy, thumbnail, vocals, background, extraction, translation, voice, voice_track, subtitle, watermark, font, snapshot, render, manifest
- path: relative path
- sha256, size_bytes: values
- producer_step, producer_config_hash: strings
- created_at: UTC timestamp

Job:

- id, project_id: UUIDs; project_id nullable only for tool_update and model_install; source_video_id: UUID nullable only for cleanup, model_install and tool_update
- kind: download, proxy, separate, extract, translate, tts, render, preview_render, model_install, tool_update, cleanup
- state: created, queued, running, waiting_review, completed, failed, cancelled
- step: stable stage name
- revision: integer incremented on every state/step/progress-checkpoint change; clients use it to discard older responses
- active_attempt_id: nullable UUID; the only attempt whose result may be promoted
- next_job_id: nullable UUID; set when the job is part of a preset auto-run chain
- attempts, max_attempts: integers
- input_snapshot_hash, output_artifact_id: values
- error_code, error_detail: nullable
- created_at, started_at, finished_at, updated_at: timestamps

JobAttempt:

- id, job_id: UUIDs; attempt_number: positive integer, unique per job
- input_snapshot_hash, work_path: strings; output_artifact_id: nullable UUID
- state: running, completed, failed, cancelled, outcome_unknown
- started_at, finished_at: UTC ISO timestamps; error_code: nullable

ProviderRequest (simplified for a personal app; the unknown-outcome guard is kept):

- id, job_attempt_id, segment_id: UUIDs (segment nullable for batch translation)
- provider, operation, request_hash: strings; idempotency_key: nullable, sent only when the provider supports it
- status: prepared, not_sent, sent, succeeded, failed, outcome_unknown. not_sent means the request never left the machine (spend cap, unknown price, validation or network error before the request was transmitted). failed means the provider answered with an error after the request was sent; it may still have been billed.
- reserved_cost: required number in the provider's billing unit; a conservative upper bound computed before sending from input size and the configured per-unit price. If the provider's price is not configured, the request is not sent (SPEND_PRICE_UNKNOWN).
- response_artifact_id, response_hash: nullable
- created_at, resolved_at: UTC ISO timestamps; acknowledged_at: nullable UTC ISO timestamp recording an explicit possible-charge acknowledgement (M1 schema).
- No capability matrix or automatic lookup reconciliation in phase 1. A request whose status is sent when the connection drops or the sidecar crashes becomes outcome_unknown; the attempt stops in waiting_review/PROVIDER_OUTCOME_UNKNOWN, and only an explicit user retry that acknowledges a possible extra charge sends it again.

SpendLimit (application setting):

- daily_cap per provider in its billing unit; usage is the sum of reserved_cost for requests that are prepared, sent, succeeded, failed or outcome_unknown since local midnight. Only not_sent releases its reservation; a post-send failure keeps it, because it may have been billed. The reservation is inserted in the same transaction as the prepared row, so the cap check and reservation are atomic. A request that would exceed the cap is not sent; the job goes to waiting_review/SPEND_CAP_REACHED.

JobEvent:

- sequence: in-memory increasing integer per sidecar process; events are notifications, not the source of truth
- job_id: UUID; project_id, source_video_id: nullable UUIDs copied from the job; job_revision: integer; batch_id: nullable UUID; batch_revision: nullable integer (the batch revision after the same transaction); event_type, state, step: strings; progress: nullable number
- artifact_id: nullable UUID; message: safe string; created_at: UTC ISO timestamp
- Durable Job/Batch rows in SQLite are authoritative. Events are published after the corresponding transaction commits. No durable event replay or retention window in phase 1.

SourceCredential:

- platform: bilibili, douyin (one active credential per platform)
- kind: cookies_txt (Netscape cookies file imported by the user)
- encrypted_path: file in the application-data directory, encrypted with a key held in the OS keychain (cookie files can exceed Windows Credential Manager size limits, so the file itself is not stored in the keychain)
- imported_at, last_success_at, last_failure_at: nullable UTC ISO timestamps; last_failure_code: nullable
- status: unverified, working, failing

ToolInstall:

- tool: yt-dlp; version: string; sha256: string; path: application-data path; installed_at: UTC ISO timestamp
- is_active: boolean; the previous version stays installed for rollback

## Source tooling and credentials

- yt-dlp runs as the official standalone executable from the application-data tools directory, invoked with argv arrays, never imported into the sidecar process. A bundled baseline version is copied there on first launch.
- A tool_update job downloads a newer release only from the official yt-dlp GitHub releases, verifies the published SHA-256 checksum, installs it beside the current version, runs `--version` as a smoke test, then switches is_active in one transaction. A failed smoke test keeps the old version. Settings show the active version and offer rollback to the previous one.
- Cookies are passed to yt-dlp through a temporary decrypted file in the private directory `<app-data>/tmp/credentials/` (owner-only permissions), created for that one invocation and deleted afterwards, including on cancellation. The startup orphan scrub runs as a RECOVERY_HOOK only after acquiring the exclusive application worker lock and before starting any handlers. A second sidecar/CLI that cannot acquire the lock never deletes these files. Each invocation deletes only its own temporary file on exit; there is no unconditional per-job sweep. Imports serialize encryption-key creation and encrypted-file publication across requests/processes. Every nonempty cookie value is registered for redaction, including short values.
- Error classification keeps causes distinct: SOURCE_AUTH_REQUIRED (the platform asks for login or fresh cookies), SOURCE_EXTRACTOR_FAILED (extractor error that a yt-dlp update may fix), SOURCE_UNAVAILABLE (removed, private or region-blocked), SOURCE_RATE_LIMITED. A "fresh cookies needed" message is reported as SOURCE_AUTH_REQUIRED with the suggestion to re-import cookies or update yt-dlp; it is not automatically treated as an expired login.
- The app never solves CAPTCHAs or bypasses platform access controls.

## Project filesystem contract

The application database lives at `<app-data>/frameflow.db`. For a project root P, the sidecar creates:

    P/sources/<source-video-id>/generations/<attempt-id>/original.<ext>
    P/sources/<source-video-id>/generations/<attempt-id>/proxy.mp4
    P/sources/<source-video-id>/generations/<attempt-id>/thumbnail.jpg
    P/work/<job-id>/attempt-<attempt-number>/separation/vocals.wav
    P/work/<job-id>/attempt-<attempt-number>/separation/background.wav
    P/work/<job-id>/attempt-<attempt-number>/extraction.json
    P/work/<job-id>/attempt-<attempt-number>/translation.json
    P/work/<job-id>/attempt-<attempt-number>/voice/<segment-id>/<raw-key>/<request-id>.raw.wav
    P/work/<job-id>/attempt-<attempt-number>/voice/<segment-id>/<fit-key>/<attempt-id>.wav
    P/work/<job-id>/attempt-<attempt-number>/voice-track.wav
    P/work/<job-id>/attempt-<attempt-number>/subtitles/source.srt
    P/work/<job-id>/attempt-<attempt-number>/subtitles/vi.ass
    P/assets/<artifact-id>.<ext>
    P/snapshots/<snapshot-id>.json
    P/previews/<snapshot-id>/<attempt-number>/video.mp4
    P/outputs/<source-video-id>/<snapshot-id>/<attempt-number>/video.mp4
    P/outputs/<source-video-id>/<snapshot-id>/<attempt-number>/vi.srt
    P/outputs/<source-video-id>/<snapshot-id>/<attempt-number>/vi.vtt
    P/outputs/<source-video-id>/<snapshot-id>/<attempt-number>/manifest.json

The database is the source of truth for ownership and status. A startup reconciliation compares expected artifacts with filesystem hashes and marks missing artifacts stale rather than deleting records.

Promote attempt results into registered immutable artifacts only after validation. Cleanup must not remove artifacts pinned by a queued/running render, retained output snapshot, active extraction or editor project. Reference checks and deletion scheduling are transactional. A missing pinned artifact fails the render with ARTIFACT_MISSING, never silently substitutes the newest artifact. Snapshot-specific output directories prevent collisions between two renders of the same RenderSpec revision.

## Job state machine

Allowed transitions:

- created → queued, cancelled
- queued → running, cancelled
- running → waiting_review, completed, failed, cancelled
- waiting_review → queued, completed, cancelled
- failed → queued, cancelled
- completed is terminal; a changed input/configuration creates a new job
- cancelled → queued only through an explicit user retry

Every transition increments Job.revision in its SQLite transaction and publishes a JobEvent (carrying job_revision) after commit. Retrying preserves the Job ID but creates a new JobAttempt number and work directory. A completed job is immutable; changed inputs create a new job rather than rewriting its success history.

Under the exclusive worker lock on startup, interrupted local-only attempts are closed failed/SIDECAR_INTERRUPTED and may be requeued within the configured retry limit. Every handler first reuses a durably promoted result for the same frozen input; it never reinserts an already-promoted segment set. Missing/stale media are regenerated under new immutable attempt/promotion-qualified paths, never into a registered path. ProviderRequests still in prepared become not_sent and release their reservations, because sent is always persisted before transmission. If an interrupted attempt contains a ProviderRequest in sent or outcome_unknown status, that request becomes outcome_unknown and the job becomes waiting_review with PROVIDER_OUTCOME_UNKNOWN; do not schedule another paid request automatically.

Before any provider network call, first reject an unacknowledged sent/outcome_unknown ProviderRequest with the same provider/request_hash across all jobs/attempts, then check the SpendLimit and persist prepared with its reservation in one transaction, then persist sent immediately before handing the request to the HTTP client. The transmission boundary is the first request byte written: an error raised in DNS resolution, TCP connect or TLS handshake, before any request byte is written, sets not_sent and releases the reservation; any error after that point (write, read, timeout, crash) sets outcome_unknown. The HTTP client wrapper must report which phase failed; if it cannot tell, the result is outcome_unknown. Guard response receipt, validation, serialization, file publication and database promotion as one exception-safe response-to-commit lifecycle. Persist the returned artifact and succeeded status together after validation; errors in this lifecycle are classified outcome_unknown; if database failure prevents the update, the existing durable sent row remains unresolved and equally blocks resend until recovery. If cancellation already won, retain the cancelled job state while persisting the unresolved request; retry still requires acknowledgement. A connection loss after sent is outcome_unknown, including a crash after response receipt but before persistence. When the provider supports an idempotency key, the explicit retry reuses it. In every case, the user must explicitly retry and acknowledge a possible extra charge. Cache reuse avoids known duplicate work but cannot promise exactly-once billing.

Cancel and retry: cancel marks the active attempt cancelled and clears active_attempt_id in the same transaction. Retry atomically checks unacknowledged sent/outcome_unknown ProviderRequests across every prior attempt, requires acknowledge_possible_charge=true when any exist and timestamps those acknowledgements, clears active_attempt_id and moves the failed/cancelled/waiting_review job back to queued; when the worker starts the job, it creates the next JobAttempt and sets it as active in the same transaction as the queued → running transition. A late result from a cancelled or superseded attempt fails the attempt fence (Global invariants) and is kept only as a cache artifact, even when its input revision/hash still matches.

Preset auto-run chain: when a batch has a preset whose auto_run_until is not none, each source gets a chain of jobs, linked through next_job_id: download → proxy (only if needed) → separate (if preset separation is auto/required and the audio music mode needs it) → extract → translate → tts → preview_render, stopping at the preset's auto_run_until stage. Completing a job enqueues its next_job_id in the same transaction. Any job that ends in waiting_review or failed stops the chain for that source only. Each finished source shows in the review list as ready, needs_attention (overflow, low confidence, hybrid disagreement, outcome_unknown) or failed. Final render always requires the user to open and approve, or to explicitly bulk-render ready sources.

## API contract

The sidecar binds 127.0.0.1 to an OS-assigned port. JSON API requests require Authorization: Bearer with a random per-launch API token; Rust supplies it through the child's inherited environment, not command-line arguments. It is never persisted or logged. Media access never uses the API token (see "Preview, media transport and events"). WebSocket authenticates its first message before any events are emitted. Allow only the configured Tauri production origins and explicit local Vite development origin; no wildcard CORS.

Endpoints:

- GET /health: version, process ID, schema version, FFmpeg version, yt-dlp version, OCR/ASR/separation availability and selected encoder.
- GET /capabilities: platform, architecture, CPU count, RAM estimate, CUDA/Metal/VideoToolbox probes, model installation state.
- POST /projects: name and root path; validates writable directory. GET /projects, GET /projects/{project_id}.
- GET/POST /presets, GET/PUT/DELETE /presets/{preset_id}: preset CRUD; PUT requires expected revision; DELETE is always allowed because batches use their frozen applied_preset; it removes the preset's own asset files only when no remaining preset references them.
- POST /projects/{project_id}/batches: list of URL/file references, optional preset_id and import options. Each source copies the preset's extraction/render defaults at import.
- GET /batches/{batch_id}: counts, per-video statuses and review state (ready, needs_attention, failed), each with its revision.
- POST /batches/{batch_id}/start: enqueue eligible videos; with a preset, enqueue the auto-run chain.
- POST /batches/{batch_id}/render-ready: explicit bulk render of sources in ready state; each source gets its own RenderSnapshot through the same checks as single render.
- POST /jobs/{job_id}/cancel: cancel the active attempt and terminate the current child process.
- POST /jobs/{job_id}/retry: requeue from the last safe stage; the worker creates the next attempt when it starts. If any attempt has an unacknowledged sent/outcome_unknown ProviderRequest, the body must include acknowledge_possible_charge=true, otherwise 409, including when the job is cancelled or has a different error code.
- GET /jobs/{job_id}: full job status, revision and current artifact.
- PUT /sources/{source_id}/extraction-config: expected_revision plus ExtractionConfig values; returns next revision.
- POST /sources/{source_id}/extract: saved config_revision and source_hash; returns job ID.
- POST /sources/{source_id}/separate: enqueue vocals/background separation; returns job ID.
- POST /sources/{source_id}/extractions/{extraction_id}/activate: expected_active_extraction_id, expected editor_revision and replace_edited flag; resolves replacement review and increments editor_revision.
- GET /sources/{source_id}/editor: active extraction, editor_revision, active segments with content hashes, RenderSpec, dependency statuses and assets.
- PUT /sources/{source_id}/editor: atomic EditorDraft save (see below).
- POST /presets/{preset_id}/assets: multipart image or font upload with the same validation as project assets; stores a preset-owned asset under `<app-data>/presets/<preset_id>/assets/` and returns its preset-asset ID/hash. Preset PUT may reference only preset-asset IDs returned here (or copied from another preset).
- POST /sources/{source_id}/translate: expected editor_revision and either explicit segment_ids or scope=stale (all pending, stale and context_stale segments); creates a new translate job with a new input snapshot. Completed translate jobs are never reopened.
- POST /sources/{source_id}/voice: expected editor_revision and the segment IDs to (re)generate; enqueue generation without destroying artifacts pinned by older snapshots.
- POST /sources/{source_id}/render: expected editor_revision and selected voice IDs; atomically create RenderSnapshot and render job. Return snapshot_id and job_id or 409 DEPENDENCIES_STALE.
- GET /sources/{source_id}/preview: PreviewManifest with active source/proxy, voice-track and dependency state.
- POST /sources/{source_id}/preview-render: snapshot-backed low-resolution preview render using the same dependency checks as final render.
- POST /media-access: artifact_id; returns a media URL for that one registered artifact (asset-protocol URL, or a fallback stream URL with a media-only ticket).
- POST /projects/{project_id}/assets: multipart image or font import; validate content, copy into assets, return immutable Artifact ID/hash. Watermarks accept PNG/JPEG/WebP only; reject SVG/HTML and oversized images (20 MB, 40 megapixels). Fonts are bundled approved assets or explicit imported fonts, not mutable machine font names alone.
- GET /artifacts/{artifact_id}/download: local file stream after ownership check.
- GET/PUT /settings/providers: provider/model/voice IDs, nonsecret capabilities and SpendLimit; responses show key_present, never key values.
- PUT/DELETE /settings/providers/{provider_id}/credential: write/delete OS-keychain value, return presence only.
- GET /settings/source-credentials; PUT/DELETE /settings/source-credentials/{platform}: import (multipart cookies.txt) or delete; responses show status and timestamps, never cookie values.
- GET /tools; POST /tools/yt-dlp/update; POST /tools/yt-dlp/rollback: version state and update/rollback jobs.
- GET /models and POST /models/{model_id}/install: installed status and explicit download job; no implicit model installation on extraction.
- WebSocket /events: first message {token}; authentication deadline 5 seconds; then live JobEvents for all projects, each carrying project_id, job_id and job_revision.

Error envelope:

    { code, message, retryable, field_errors, diagnostic_id }

The UI displays message and field_errors. Diagnostic details stay in a local log referenced by diagnostic_id.

EditorDraft save: PUT /sources/{source_id}/editor takes expected_editor_revision, expected active extraction ID, segment commands (create/patch/split/merge/delete), the full RenderSpec and, optionally, the full SourceVideo.localization_settings (voice, translation_profile, fitting). A localization_settings change invalidates raw TTS and voice when the voice changes, marks translations stale when the translation profile or glossary changes, and invalidates fitting when fitting options change. It validates everything, applies it in one transaction, increments editor_revision once, resolves draft IDs to durable UUIDs, and returns the complete editor state and ID map. A validation or revision failure rolls back the whole save. There are no separate per-segment mutation endpoints in phase 1. Undo/redo affects only the unsaved draft; successful save resets history to the returned committed state. Enqueue render or regenerate voice first saves a dirty draft; a conflict blocks enqueue instead of rendering stale data.

All source/job requests identify the opened project through X-FrameFlow-Project. Reject a source/job/artifact ID belonging to another project. Failed optimistic edits return 409 REVISION_CONFLICT and the current revision; missing artifacts return 404, malformed fields 422. Do not silently reapply stale edits.

## Preview, media transport and events

- Generate a source-time H.264/AAC yuv420p MP4 proxy with faststart, orientation applied and longest side <= 1280 when the source cannot be played/searched reliably in either WebView. A proxy retains the source duration/timing; no crop or global speed is baked in. Production export always uses the original.
- Primary media transport is the Tauri v2 asset protocol, which handles byte ranges. The asset scope starts empty; for POST /media-access, the sidecar resolves the registered artifact (canonical path, symlinks resolved, inside the project root) and Rust adds only that exact file to the asset scope. No directory-wide or user-home scope.
- Fallback transport, used only if Task 0 shows the asset protocol cannot seek reliably in WKWebView or WebView2: the sidecar streams registered artifacts at GET/HEAD /media/{artifact_id}/stream?ticket=... with 200, single-range 206, 416, Content-Length/Content-Range/Accept-Ranges, a content-hash ETag and no-store; multi-range requests are rejected. Tickets are random, media-only (no API authority), bound to one project and artifact, expire after 10 minutes, are held in memory and never logged. Expired tickets return 401; the UI renews and resumes at the remembered time.
- PreviewManifest returns source/proxy artifact ID, orientation/dimensions, duration, active extraction ID, editor_revision, assembled source-time voice-track artifact ID, current RenderSpec and pending/stale dependencies.
- Preview uses video as the source-time master clock and one assembled generated-voice audio element. Seek/pause/buffer/rate changes apply to both; when playing, resync voice if drift exceeds 80 ms. Preserve pitch when changing rate. Source audio stays on video with its own gain. No voice track means visibly unavailable voice preview, not silent success.
- Subtitles are previewed with JASSUB from the same generated ASS file and pinned fonts used by the renderer. Masks, crop, mirror and watermark use canvas/CSS overlays. Both are approximations; a snapshot-backed low-resolution preview render is the verification path for typography, blur and audio differences.
- POST /sources/{source_id}/preview-render uses the same expected editor_revision and RenderSnapshot checks as final render; outputs a preview artifact without replacing final output.
- Event delivery and reconnect: events are notifications only; SQLite state is authoritative. On (re)connect the client (1) opens and authenticates the WebSocket and starts buffering events, (2) GETs the authoritative batch/job/PreviewManifest state, which includes revisions, (3) stores that state, then applies buffered and later events. Every state update, whether from a GET response or an event, is applied only if its revision is greater than the stored revision for that job or batch; older responses and events are discarded. Any event with a terminal or review state (completed, failed, cancelled, waiting_review) makes the client refetch the affected job and its batch; job events update batch views only through such refetches or through batch_revision. While any visible batch is not in a terminal state, the client also polls GET /batches/{batch_id} every 15 seconds as a supplement; polling responses obey the same revision rule and do not replace it.

## Geometry, timing and invalidation

- Apply orientation metadata first and use its display width/height as the normalized source frame. Reject out-of-frame saved rectangles; clamp pointer drags in UI before saving. Round source-space pixel edges outward and intersect at frame boundaries.
- Filter order: orientation → source-space blur/solid masks → source-space crop → horizontal mirror → scale/pad to output dimensions → Vietnamese ASS subtitles → output-space text/image watermark → global speed. A mask outside the selected crop is clipped away. Watermarks and Vietnamese text stay readable and are not mirrored. OCR always sees the untransformed source.
- Global speed s is limited to 0.5–2.0 in phase 1. All editor segment times remain source-time; output time = source time / s. FFmpeg adjusts video PTS and the mixed audio tempo once; preview sets both playback rates to s. Exported SRT/VTT divide segment timestamps by s. For a 10-second source at s=2, MP4 and subtitle/audio output span approximately 5 seconds.
- Translation length budget: each translation request carries a per-segment target length derived from the segment duration and a configurable speaking rate (default 4.5 Vietnamese syllables per second). This is a heuristic that reduces overflow; it does not guarantee duration.
- TTS fitting, in source time before global speed, in this order: (1) silence-pad short audio; (2) speed up to the preset's max_speed (default 1.2); (3) if allow_gap_borrow, extend the voice slot into the silence after the segment, up to 150 ms before the next segment's start, never overlapping the next segment's voice; (4) if auto_shorten, request one shorter re-translation for that segment, regenerate TTS and refit; the shortened text is marked needs_review so the user can check meaning. If the result still overflows, the segment is needs_review and render is blocked until text/timing/voice is corrected or voice is explicitly disabled for the segment. No silent truncation. The fitting cache key includes raw-audio hash, slot start/end, the borrowed gap end and the fitting configuration.
- Source-text change invalidates its translation, voice and render. Translated-text/voice/model change invalidates its voice and render. Timing change invalidates voice fitting/assembly and render, but reuses raw TTS if its text/voice hash is unchanged. Styling/blur/watermark/crop/mirror/speed/audio gain changes invalidate only preview/render, not extraction, translation or raw TTS. A music-mode change between original and separated modes invalidates only render.
- Translation context invalidation: a translation request includes up to N adjacent segments as context (default N=2 on each side). Changing the source text of a segment marks the cached translations of segments within N positions as context_stale. A context_stale translation is not re-sent automatically; the UI offers "re-translate with new context" for the affected segments, and the translation cache key includes the exact context and glossary sent.
- Create/split/merge/delete invalidate affected segment mappings and voice assembly, and mark context_stale the translations of segments within N positions of each changed position in both the old and the new ordering, since their exact context changed. Re-extraction creates a new set and invalidates downstream results only when activated. Provider results commit only if they pass the attempt fence and the input content_hash still matches; otherwise retain them as cache artifacts and mark stale instead of overwriting current edits.
- Snapshot pins survive current-editor invalidation. Output manifests list source hash, extraction ID, editor_revision, copied segment content hashes, voice/font/image/separation hashes, speed mapping, provider/model IDs and renderer version; never secrets.

## Contract amendments (from the M1 foundation plan)

These resolve gaps found while writing `2026-12-11-phase-1-m1-foundation.md`. Where this section and earlier text differ, this section wins; the exact names and signatures are in that plan's "Shared interfaces for later milestones".

- Attempt state on leaving running is passed explicitly by the caller (completed, failed, cancelled or outcome_unknown).
- Preset assets live in a separate `preset_assets` table (owner_preset_id nullable, so several presets may share one asset); they are not project Artifacts.
- Batch import copies from Batch.applied_preset, never from the mutable preset.
- ExtractionConfig.source_hash is nullable until the source is downloaded.
- JobEvent also carries project_id (nullable for tool_update/model_install jobs).
- Artifact has status: ready or stale; reconciliation sets stale for missing or mismatched files.
- VoiceArtifact has artifact_id referencing its registered Artifact (hash lives there).
- The error envelope has an optional `details` object for current revision, affected IDs and similar data.
- The sidecar reports its port and readiness to Rust with one `FRAMEFLOW_READY` stdout line, and exits when its stdin closes.
- An ID belonging to another project returns 404 NOT_FOUND. Jobs without a project (tool_update, model_install) are visible under any project.
- POST /media-access is called by Rust, which grants the per-file asset scope; the UI builds the URL with convertFileSrc.
- WebSocket: after a valid first message the server sends `authenticated`; close codes 4401 (bad token), 4403 (origin), 4408 (auth timeout), 4409 (protocol error).
- Request correlation ID equals diagnostic_id.
- Job.queue_position (monotonic) defines FIFO order, including after retry. One worker runs one job at a time for every job kind in phase 1.
- SpendLimit has unit_price per provider. With no cap configured, provider calls are refused with SPEND_LIMIT_UNSET. A refusal before any row is created (cap reached, price unknown, limit unset) inserts no ProviderRequest; not_sent applies only to an existing prepared/sent row that never transmitted. Transitions: prepared → sent → succeeded/failed/outcome_unknown, prepared → not_sent, sent → not_sent (before the first request byte).
- Duplicate sources: unique per project on (platform, platform_source_id) and on source_hash; a duplicate returns 409 DUPLICATE_SOURCE with the existing ID in details.
- Batch status: created → running when started; running → completed when every source is completed or failed with at least one completed, failed when all failed, needs_review when any source is waiting for review; cancelled by explicit cancel.
- Project.schema_version is the application DB schema version at project creation.
- Task 3 builds the API skeleton (auth, health, capabilities, events, media access, projects, routing pattern). Feature routes are implemented by the milestone that owns the feature.
- The EditorDraft command logic behind PUT /sources/{source_id}/editor and its command-level tests belong to the editor milestone; Task 2 tests transaction atomicity only.
- Repository structure additionally includes engine/frameflow/services/, engine/frameflow/tools/, engine/frameflow/media/separation/ and apps/desktop/src/features/presets/.

### Job handler contract (owned by M2, used by M2–M5)

`engine/frameflow/jobs/handlers.py`, built in M2's first task so later milestones can depend on it:

```python
class CancelToken:
    def is_cancelled(self) -> bool: ...
    def raise_if_cancelled(self) -> None: ...          # raises JobCancelled

@dataclass(frozen=True)
class HandlerOutcome:
    state: Literal["completed", "waiting_review", "failed"]
    error_code: ErrorCode | None = None
    output_artifact_id: str | None = None
    error_detail: str | None = None   # safe, redacted diagnostic summary (M2)

class JobContext(Protocol):
    db: Database
    job: Job
    attempt: JobAttempt
    project_root: Path          # absolute; None-free for project jobs
    app_data_dir: Path          # app data, also used as project_root for global jobs (R4)
    work_dir: Path              # absolute attempt directory, created by the worker
    cancel: CancelToken
    def progress(self, fraction: float, message: str) -> None: ...   # throttled JobEvent, ≤1/s
    def run_subprocess(self, argv: list[str], *, timeout_s: float | None = None,
                       env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]: ...
        # argv only, shell=False; registers the child so cancel kills its process tree

JobHandler = Callable[[JobContext], HandlerOutcome]
def register_handler(kind: JobKind, handler: JobHandler) -> None: ...
def get_handler(kind: JobKind) -> JobHandler: ...
```

- A handler does the work, promotes its result itself (attempt fence + content-hash checks, in one transaction, no file I/O inside it) and returns a HandlerOutcome. It never changes Job.state; the worker does.
- Exceptions: JobCancelled → cancelled; FrameFlowError → failed with its code; any other exception → failed/INTERNAL_ERROR.
- M2 also provides the test helper `tests/engine/jobs_fakes.py::FakeJobContext` (real temp Database and work_dir, recording progress, real subprocess with cancel support) used by M2–M4 handler tests.
- M5 implements the worker: pick by queue_position, start_attempt, create work_dir, call the handler, apply the outcome, enqueue next_job_id, cancellation, startup recovery, cleanup.

### API route ownership

- M2: /presets*, POST /presets/{preset_id}/assets, POST /projects/{project_id}/batches, GET /batches/{batch_id}, GET /projects/{project_id}/sources (new: paged list for the library), GET /sources/{source_id} (new), POST /projects/{project_id}/assets, GET /artifacts/{artifact_id}/download, /settings/source-credentials*, /tools*.
- M3: PUT /sources/{source_id}/extraction-config, POST /sources/{source_id}/extract, POST /sources/{source_id}/separate, POST /sources/{source_id}/extractions/{extraction_id}/activate, GET /models, POST /models/{model_id}/install.
- M4: POST /sources/{source_id}/translate, POST /sources/{source_id}/voice, GET/PUT /settings/providers, PUT/DELETE /settings/providers/{provider_id}/credential (spend limits and unit prices live in the providers settings payload).
- M5: POST /sources/{source_id}/render, POST /sources/{source_id}/preview-render, POST /batches/{batch_id}/start, POST /batches/{batch_id}/render-ready, GET /jobs/{job_id}, POST /jobs/{job_id}/cancel, POST /jobs/{job_id}/retry.
- M7: GET/PUT /sources/{source_id}/editor (including EditorDraft command logic), GET /sources/{source_id}/preview.
- M6 and M8 add no backend routes. Several milestones may add routes to the same router module; ownership is per route.

## Cross-milestone reconciliation (after M2–M8 were written in parallel)

Rule: the milestone that owns a route or defines a function is authoritative for its name, signature and payload; consumers adapt. When ownership is unclear, the earliest milestone in execution order (M1, M2, M3, M4, M5, M6, M7, M8) wins. Every milestone plan must match these decisions.

- R1 FFmpeg tools: `frameflow/media/tools.py` (`FfmpegTools`, `resolve_ffmpeg_tools`) is defined by M2 and used by M3, M5 and M8. M8 adds `verify_ffmpeg_integrity` and `RuntimeInfo`/`detect_runtime` in `frameflow/runtime.py` on top of it, without a second FfmpegTools or resolver.
- R2 Baseline yt-dlp: M2's `SidecarSettings.bundled_tools_dir` (`FRAMEFLOW_BUNDLED_TOOLS_DIR`) and `YTDLP_ASSET_NAMES`; M8 sets that variable and has no `bundled_ytdlp_path`. Models: M3 adds `SidecarSettings.models_dir` (`FRAMEFLOW_MODELS_DIR`, default `<app-data>/models`); M8 consumes it.
- R3 Job inputs: one mechanism, `jobs.input_json` with `db/repositories/job_inputs.py` (`set_job_input` upserts, `get_job_input`), defined by M3. M4 uses it instead of a `localization_job_inputs` table. M5 uses it instead of a `render_jobs` table: render/preview_render jobs store `{"snapshot_id", "purpose"}`; a chain preview job writes its snapshot_id when it runs. M7 finds a render job's snapshot through this input, never through input_snapshot_hash.
- R4 JobContext.project_root is always a Path; for project-less jobs (tool_update, model_install, project-less cleanup) it is the app-data directory. JobContext also exposes `app_data_dir: Path`. work_dir = project_root / attempt.work_path. M2's Protocol and FakeJobContext follow this.
- R5 Handler registration: each milestone registers its handlers from its own STARTUP_HOOKS entry (M2 `register_source_handlers_hook`, M3 `install_media_services`, M4 `install_localization`, M5 `install_render_handlers`). The CLI runs the same STARTUP_HOOKS sequence as the sidecar; no `registry_all` module.
- R6 Batch import: the CLI calls M2's `create_batch_from_inputs`.
- R7 Review state: M2's `compute_source_review` is the only derivation of ready/needs_attention/failed and attention reasons; M5's render-ready uses it and has no `source_review_state`. M5 owns the shared transactional `refresh_batch_status(tx, batch_id)` operation for counters, status and revision; the worker calls it on job outcomes and M7 calls it on editor review changes. M3 and M4 feed reasons through extraction warnings and segment review_status.
- R8 Voice tracks are owned by M4: the `source_voice_tracks` table with `record_voice_track`, `mark_voice_track_stale` and `get_voice_track` (moved from M7), and `voice_track_config_hash` (moved from M5). M4 promotes an assembled voice_track artifact with that producer_config_hash and calls `record_voice_track` in the same transaction. M5 and M7 import these; M7's editor save calls `mark_voice_track_stale`.
- R9 Translation context: M4's `CONTEXT_WINDOW_N` and `compute_context_stale_ids(before, after, *, n)` are canonical; M7 imports them and defines no `TRANSLATION_CONTEXT_RADIUS`.
- R10 Secrets: M2's `frameflow/security/keystore.py` (`KeyStore`, `KeyringKeyStore`, `MemoryKeyStore`, fixture `keystore`, `AppContext.keystore`) is the only keychain wrapper. M4 stores provider keys through it (username `provider:{provider_id}`) and defines no `SecretStore`.
- R11 Render interfaces: M5's `serialize_ass(segments, style, *, play_res: tuple[int, int], ...)` is canonical. M7 uses M5's actual exported names for the serializer, geometry, bundled fonts and snapshot segments; M5 exports every name M7 needs.
- R12 Error codes: each ErrorCode is defined once, by the earliest milestone that needs it, and reused with the same HTTP status: MEDIA_PROBE_FAILED (M2), FFMPEG_UNAVAILABLE (M3, 503), SOURCE_NOT_READY (M3), PROVIDER_* (M4).
- R13 Migrations in execution order: 0004 M2 sources, 0005 M3 extraction_jobs (jobs.input_json, extractions.job_id), 0006 M4 localization (including source_voice_tracks). M5, M7 and M8 add no migration unless they need one, which then takes the next free number.
- R14 Process trees: M2's `kill_process_tree` is the only implementation. M8's shutdown handling calls it. On Windows, child processes are not started with CREATE_BREAKAWAY_FROM_JOB.
- R15 Preset asset preview: M2 adds `GET /presets/{preset_id}/assets/{asset_id}/content` (image bytes, API-token auth) for the preset editor; M6 uses it.
- R16 Payloads: M6 and M7 use the owners' schemas exactly (M2 `BatchView`/`BatchSourceItem`, `SourcePage`/`SourceSummaryModel`/`SourceDetail`, tools and credential schemas; M3 `ModelState` and extraction schemas; M4 `ProviderSettingsResponse`/`ProviderSettingsView`/`ProviderSettingsPut`; M5 job, render and batch routes). Where M6 needs data an owner lacks, the owner adds it: M2's `SourceSummaryModel` gains `current_job: Job | None` (latest non-terminal job) and `latest_render: {job_id, state, revision, snapshot_id} | None`.
- R17 Accepted local decisions: synchronous yt-dlp rollback; "keep the old set" cancels the waiting extract job and leaves the active set unchanged; the proxy job is always chained and completes without an artifact when not needed; M7's `POST /sources/{source_id}/preview/ass` route; an equal-revision GET may complete an event-derived entry once in the UI.
- R18 Startup recovery runs only under the worker lock: M2's `frameflow/jobs/handlers.py` defines `RECOVERY_HOOKS: list[Callable[[AppContext], None]]`. M2 registers `mark_interrupted_downloads` and M3 registers `fail_interrupted_extractions` there, not in STARTUP_HOOKS. M5's `acquire_worker_and_recover_hook` runs RECOVERY_HOOKS after acquiring the worker lock and before its own job/attempt/ProviderRequest recovery, so a second process (for example the CLI beside the sidecar) never marks live work as interrupted.

### Decisions after the cross-plan Codex review (R19–R30)

- R19 RenderSpec revision: render and preview-render snapshots check only the expected editor_revision (compare-and-swap). There is no `RenderSpec.revision == editor_revision` rule; RenderSpec.revision records the editor_revision of the save that last wrote it. Background result attachment and extraction activation therefore never block rendering.
- R20 Paid-request safety, end to end:
  - ProviderRequest gains `acknowledged_at` (nullable; M1 adds the column to its schema).
  - Immediately before transmission, M4 checks for any earlier ProviderRequest with the same request_hash (any job or attempt) in sent or outcome_unknown without acknowledged_at. If one exists, nothing is sent and the job ends waiting_review/PROVIDER_OUTCOME_UNKNOWN.
  - Retry eligibility (M1 `retry_job`) looks at unresolved ProviderRequests (sent or outcome_unknown, not acknowledged) across all attempts of the job, not at Job.error_code. If any exist, acknowledge_possible_charge=true is required, and it sets acknowledged_at on them in the same transaction. This also covers cancelled jobs.
  - Everything between receiving a provider response and committing its result is exception-safe: any error or cancellation in that interval leaves the request outcome_unknown and an active job waiting_review/PROVIDER_OUTCOME_UNKNOWN; if the database cannot persist that classification immediately, the durable sent row remains unresolved and blocks resend until recovery classifies it. If the user already cancelled the job, it stays cancelled; the unresolved request still guards retry and cross-job resends.
  - M5 never retries a job automatically (for example after DATABASE_BUSY) while it has an unresolved ProviderRequest.
- R21 Idempotent retry after promotion: a handler first checks whether its result was already promoted for this job's frozen input (an extraction already complete with its segments, a translation already attached, artifacts already registered under the same producer_config_hash). If so, it returns the same outcome without promoting again. Retries never write into an already-promoted set or reuse a registered artifact path; new attempts use attempt- or hash-qualified paths.
- R22 Credential scrub runs only under the worker lock: M2 moves the tmp/credentials scrub from STARTUP_HOOKS to RECOVERY_HOOKS.
- R23 Batch refresh: M5 exposes `refresh_batch_status(tx, batch_id)` from `frameflow.jobs.batch_status` (counters, status, revision, derived from M2's compute_source_review). M7's editor save calls it in its transaction whenever review state may change (including approval, deleting flagged cues or changing the active set); the worker calls it after every job outcome. State and counts refresh in the same commit, not merely a revision bump.
- R24 JobEvent gains `source_video_id` (nullable; M1 adds it to JobEventDraft and JobEvent; job transitions fill it from the job). M7 filters editor events by it.
- R25 Schema-version tests compare against the SCHEMA_VERSION constant (the current head), never a literal. Tests of a historical version migrate to an explicit target version.
- R26 Attempt state when a handler returns waiting_review is owned by M5's apply_result: PROVIDER_OUTCOME_UNKNOWN → outcome_unknown; SPEND_CAP_REACHED, SPEND_PRICE_UNKNOWN, SPEND_LIMIT_UNSET → failed; every other code (TTS_OVERFLOW, EXTRACTION_NO_CONTENT, EXTRACTION_REPLACEMENT_PENDING, …) → completed. M4 and other test helpers use the same mapping.
- R27 Retry clears active_attempt_id in the same transaction as the move to queued, for failed, cancelled and waiting_review jobs alike (M1).
- R28 CSP (M1): img-src allows `blob:` and the asset protocol; media-src allows the asset protocol and, only if Task 0 selects the stream fallback, the loopback sidecar origin.
- R29 Editor events: M6 exports an `EditorEventSource` adapter `{ subscribe(cb: (e: JobEvent) => void): () => void }` built on its sync store and passes it to M7's EditorPage when it replaces the editor route placeholder.
- R30 Verified review repairs:
  - Sticky `Segment.user_edited_at` prevents automatic flags erasing edit provenance; M3 adds/backfills it in 0005, M7 writes it and M4 preserves it.
  - Handler retry reuse is keyed by immutable frozen job input and durable promotion records (M3 extraction, M4 localization target/chunk results, M5 render outputs); successful earlier work is not promoted twice.
  - M5 exports `default_worker_factory(ctx)` constructing `JobWorker(ctx.db, app_data_dir=ctx.settings.app_data_dir, clock=ctx.clock)`; the CLI calls `(worker_factory or default_worker_factory)(ctx)`.
  - M2's selected absolute media stream indices propagate to transcodes and M3 timestamp normalization uses the selected video start as source-time zero.
  - Source/proxy replacements use `sources/<source-id>/generations/<attempt-id>/`; render replacements use snapshot/attempt directories. Manifests/artifact IDs, rather than fixed path strings, are authoritative.
  - M3 model installs prepare immutable model generations outside the transaction and activate a generation only through a fenced `model_activations` DB pointer (migration 0005), so crashes/cancellation cannot replace the usable active generation. `ModelRegistry` consumes `db: Database`; retain generations referenced by frozen job inputs.
  - Deferred extraction/separation inputs freeze once under the original scheduling-envelope fence; `Job`/`JobAttempt.input_snapshot_hash` stays immutable. Pinned artifact/model identities and the resolved semantic hash are stored durably and used for artifact cache identity.
  - M4 migration 0006 adds `localization_runs` and `localization_promotions` as execution checkpoints for resolved targets/chunks and committed results; `jobs.input_json` remains the only enqueue request mechanism (R3).
  - Translation retries use the frozen nonsecret provider configuration/profile and validate semantic dependencies in the ledger's pre-send transaction; a changed provider/model/options/context stops before transmission. The worker publishes its cancellation token after claim, rechecks the durable job/attempt, and checks the token before handler invocation so cancellation during the handoff is not lost.

## Milestone plans

Step-level plans: M1 `2026-12-11-phase-1-m1-foundation.md` (Tasks 1–3), M2 `…-m2-sources.md` (Task 4), M3 `…-m3-extraction.md` (Task 5), M4 `…-m4-localization.md` (Task 6), M5 `…-m5-render-jobs-cli.md` (Tasks 7, 8, 8A), M6 `…-m6-app-shell.md` (Task 9), M7 `…-m7-editor.md` (Tasks 10–11), M8 `…-m8-packaging-acceptance.md` (Tasks 12–13). All files are in `docs/superpowers/plans/` with the prefix `2026-12-11-phase-1-`.

## Detailed implementation tasks

Estimates are rough agent working sessions (one session ≈ one focused implement-test-review cycle), for planning only. They exclude waiting for the user's Windows runs, listening reviews, API keys and source access.

### Task 0: Feasibility gate (estimate: 4–6 sessions plus user checks)

Files: docs/superpowers/plans/2026-12-11-phase-1-feasibility.md and docs/phase-1-feasibility-results.md.

- [ ] Run the feasibility plan before installing production dependencies.
- [ ] Test one Bilibili URL, one Douyin URL (with and without imported cookies), one burned-in subtitle clip and one spoken-only clip.
- [ ] Benchmark the candidate backends listed in Technology decisions for OCR, ASR and source separation, and shortlist the Vietnamese TTS providers; select one of each with recorded evidence.
- [ ] Measure OCR, ASR, separation, translation, TTS and FFmpeg separately on Mac. Repeat media, encoder, ASR and separation probes on Windows.
- [ ] Measure the TTS overflow rate before and after each fitting strategy (length budget, gap borrow, shortening).
- [ ] Verify asset-protocol Range playback and seeking in both WebViews, or select the sidecar stream fallback.
- [ ] Choose the packaging mechanism (PyInstaller or python-build-standalone + uv) from clean-target evidence.
- [ ] Record provider cost, model download size, latency, memory and quality observations.
- [ ] Do not proceed with a failed provider/backend silently. Update the design and this plan with the selected substitute.
- [ ] Apply the measurable gates in the feasibility document; mark missing reference text, credentials, budget or Windows access blocked/unverified; never call an unrun gate passed.

### Task 1: Repository bootstrap (estimate: 1 session)

Files: pyproject.toml, package.json, rust-toolchain.toml, apps/desktop, engine/frameflow, tests, .gitignore, Makefile.

- [ ] Initialize the Git repository if it does not exist yet.
- [ ] Pin Python, Node, Rust and package manager versions.
- [ ] Define Python extras: base, ocr, asr, separation, providers and dev.
- [ ] Define frontend scripts: dev, typecheck, test, lint and build.
- [ ] Define engine scripts: test, lint, format, doctor and migrations.
- [ ] Add CI-like local commands that do not download model weights implicitly.
- [ ] Create tiny synthetic fixtures only; do not commit real videos, cookies or model files.
- [ ] Verify the bootstrap test suite fails only for explicitly unimplemented feature tests.

### Task 2: Domain, migrations and repositories (estimate: 2 sessions)

Files: engine/frameflow/domain, engine/frameflow/db, tests/engine/test_domain.py and test_db.py.

- [ ] Implement Pydantic models with strict types and millisecond validators.
- [ ] Implement SQL migrations for the single application database with foreign keys enabled, WAL mode and busy timeout.
- [ ] Implement repository methods for projects, presets, batches, sources, ExtractionConfig/Extraction, segments, specs, snapshots, artifacts, Job/JobAttempt, ProviderRequest, SpendLimit, SourceCredential and ToolInstall.
- [ ] Implement the editor_revision compare-and-swap transaction helper shared by EditorDraft save, extraction activation and job-result attachment.
- [ ] Implement the attempt-fence check (active attempt, allowed job state, matching input hash) as one repository function used by every promotion.
- [ ] Test timestamps serialize with Z, media times are integer milliseconds, nullable cleanup/tool source, no-content extraction without artifact, immutable snapshot content, unique (job_id, attempt_number), preset frozen into the batch (editing or deleting the preset after import changes nothing) and preset image assets copied into a second project with remapped IDs.
- [ ] Test transaction rollback, duplicate source identity, missing artifact reconciliation, revision conflict on save after a job attached a result, late result from a cancelled attempt rejected, and atomic EditorDraft saves with one invalid command.
- [ ] Test migration on a fresh database and on a database containing one older schema version.

### Task 3: Sidecar API and Tauri lifecycle (estimate: 2–3 sessions)

Files: engine/frameflow/api, security/session.py, apps/desktop/src-tauri/src/sidecar.rs, apps/desktop/src-tauri/src/media_scope.rs, tests/engine/test_api.py and Rust tests.

- [ ] Implement API-token middleware and loopback-only binding.
- [ ] Implement health/capabilities before feature routes so UI can show setup failures.
- [ ] Implement structured error handling and request correlation IDs.
- [ ] Implement WebSocket first-message authentication and post-commit event publication with job_revision.
- [ ] Implement POST /media-access with per-file asset-scope grants from Rust; implement the media-only ticket stream only if Task 0 selected the fallback.
- [ ] Add preset, batch, extraction config/start/activation, separation, editor GET/PUT, voice, render, settings/keyring, source-credential, tool, model, asset import, PreviewManifest and preview-render routes exactly as specified above.
- [ ] Implement Rust launch, readiness polling, stderr capture, graceful termination and forced kill timeout.
- [ ] Test sidecar crash, port collision, invalid token/origin, cross-project artifact access, asset scope limited to one file, symlink escape, media ticket unable to call JSON API (fallback only), and app close.

### Task 4: Source adapters, credentials, tooling and batch intake (estimate: 2–3 sessions)

Files: engine/frameflow/media/sources, engine/frameflow/tools, tests/engine/test_sources.py and test_tools.py.

- [ ] Define SourceAdapter interface and normalized SourceMetadata/DownloadedSource records.
- [ ] Implement local-file adapter first and use it for downstream deterministic tests; it does not substitute for Bilibili/Douyin live acceptance.
- [ ] Implement the managed yt-dlp executable: first-launch baseline copy, tool_update job with checksum verification and smoke test, atomic switch and rollback.
- [ ] Implement SourceCredential import (cookies.txt validation, encryption with a keychain-held key, temporary decrypted file per invocation, deletion on exit/cancel) and status tracking.
- [ ] Implement Bilibili and Douyin adapters behind feature flags with safe yt-dlp invocation and the error classification in "Source tooling and credentials".
- [ ] Store platform IDs, source hashes, duration, orientation-correct dimensions, thumbnail and sanitized source reference. Add proxy generation job when playback probes fail, with source-time H.264/AAC faststart output and registered artifact hashes.
- [ ] Make batch import independent per input: one failure produces one failed row and does not abort the batch. Apply the batch preset to each source at import.
- [ ] Add cancellation checks between inspect, download and post-download probe.
- [ ] Test duplicate URLs, duplicate IDs, duplicate file hashes, malformed references, auth-required vs extractor-failed classification, cookie values absent from logs, orphaned decrypted cookie file removed at startup, failed update keeps old yt-dlp, rollback, and partial batch completion.

### Task 5: Media probe, separation and extraction (estimate: 3 sessions)

Files: engine/frameflow/media/extraction, engine/frameflow/media/separation and tests/engine/test_extraction.py, test_separation.py.

- [ ] Implement ffprobe JSON parsing for streams, duration, dimensions, frame rate, audio and subtitle tracks.
- [ ] Implement embedded text subtitle extraction; identify image subtitles as unsupported without OCR.
- [ ] Implement the separate job with the backend selected in Task 0: produce vocals and background artifacts at source sample rate and duration, with progress and cancellation. If the source already has a separate music track, register it as the background artifact and skip separation.
- [ ] Implement OCR region selection and normalized coordinate validation.
- [ ] Sample frames at configurable FPS, preprocess grayscale/scale/contrast, call the selected OCR backend and preserve confidence.
- [ ] Merge equal normalized OCR text only across adjacent samples within ExtractionConfig.ocr_merge_gap_ms (default 750); an explicit blank always breaks the segment.
- [ ] Implement audio extraction to a deterministic mono 16 kHz WAV. When a vocals artifact exists, ASR may use it as input; record which input was used.
- [ ] Implement the selected ASR backend with model selection, CPU fallback, CUDA detection, progress and cancellation; require cue-level timestamps.
- [ ] Normalize ASR segments to the Segment contract and retain model/language metadata.
- [ ] Implement hybrid: run ASR timing and OCR in the selected region sequentially; associate overlapping OCR intervals with each ASR segment by greatest temporal overlap (ties use earlier OCR interval). Preserve both candidate texts/confidences in extraction artifact. ASR text remains canonical; discrepancies generate needs_review suggestions without silently replacing or duplicating speech. No-audio hybrid returns unsupported with a suggestion to use OCR.
- [ ] Re-extraction writes a new set and asks whether to activate it when user edits exist; never overwrites edits. Test hybrid mismatch, OCR blank gap, no-audio hybrid, manual fallback, and extraction replacement rejection.
- [ ] Provide explicit no-content, low-confidence and unsupported outcomes.
- [ ] Test embedded, burned-in, speech-only, silent, corrupted, rotated and Unicode-path fixtures, plus separation duration equality and cancellation.

### Task 6: Translation and TTS (estimate: 3 sessions)

Files: engine/frameflow/providers, engine/frameflow/media/localization and tests/engine/test_localization.py.

- [ ] Define Translator and TTSProvider protocols and typed provider errors.
- [ ] Implement one translation adapter selected by settings; send segment IDs, adjacent context (N=2 each side), glossary and per-segment length budget; require structured output.
- [ ] Validate response IDs exactly; reject missing, duplicate, unexpected or reordered IDs.
- [ ] Cache translation by the hash of the complete semantic request (segment text, exact context, glossary, length budget, provider/model, target language, prompt revision). Mark neighbors context_stale on source-text changes as specified.
- [ ] Define Vietnamese voice settings and persist selected voice/provider/model without secrets.
- [ ] Implement ProviderRequest persistence (prepared → sent → succeeded/failed/outcome_unknown), SpendLimit checks before sending, and explicit acknowledged retry for outcome_unknown. Reuse the same idempotency key only where supported.
- [ ] Generate one audio file per segment and a source-time assembled voice-track artifact/manifest. Results pass the attempt fence and content_hash check before attaching.
- [ ] Use separate cache keys: raw TTS audio by translated text, voice, provider/model and provider configuration; fitted-audio/voice-track artifacts by raw-audio hash, slot start/end, borrowed gap end and fitting configuration. Timing edits must reuse raw TTS and regenerate only fitting/assembly.
- [ ] Implement the four-step fitting order (pad, bounded speed-up, gap borrow, one shortened re-translation) with overflow needs_review as the final outcome.
- [ ] Never silently drop text or overlap adjacent segments. Do not claim exactly-once billing.
- [ ] Test timeout before/after send, response received then crash before commit (outcome_unknown, no automatic resend), acknowledged retry, spend cap reached, unknown price refused, not_sent releasing its reservation while a post-send failed request keeps it, DNS/connect/TLS failure becoming not_sent while a failure after the first request byte becomes outcome_unknown, prepared requests converted to not_sent on startup, re-translate endpoint creating a new job, context_stale after delete/split/merge, rate limit, malformed response, partial success, edited-segment stale-result rejection, late result from a cancelled attempt, context_stale marking, gap borrow never overlapping the next voice, and shortened-text needs_review.

### Task 7: Render plan and FFmpeg (estimate: 3 sessions)

Files: engine/frameflow/media/render and tests/engine/test_render.py.

- [ ] Define RenderSpec revision rules and invalidate only dependent artifacts: subtitle style changes do not invalidate ASR/translation/TTS; translated text invalidates TTS and render; source replacement invalidates everything.
- [ ] Atomically create RenderSnapshot with copied segment texts/timing/content hashes and pinned voice/font/image/separation hashes before enqueue. Mutating current editor state must not alter queued or running output.
- [ ] Serialize ASS for burn-in and export both Vietnamese SRT and VTT beside each MP4, using output-time timestamps divided by global speed. The same ASS file feeds JASSUB preview.
- [ ] Validate coordinate spaces and both blur/solid mask modes. Import image assets by validated content into immutable storage; reject external paths and missing image/font dependencies.
- [ ] Compile the specified orientation/mask/crop/mirror/scale/subtitle/watermark/speed order; apply setpts and mixed-audio atempo consistently. Test a labelled grid clip combining crop+mirror+mask+watermark+speed=2, including text that must stay readable.
- [ ] Mix audio according to music mode (original, background_only, background_plus_vocals) and voice track with explicit durations and volume values.
- [ ] Select NVENC, VideoToolbox or libx264 from a successful probe; capture FFmpeg stderr safely.
- [ ] Execute with argv arrays, temporary output and atomic rename only after ffprobe validates the result.
- [ ] Ensure cancellation terminates the FFmpeg process and removes only its temporary output.
- [ ] Test Unicode paths, quotes in subtitle text, missing voice segments, no original audio, missing separation artifacts for a separated music mode, long subtitle lines and output overwrite protection.
- [ ] Queue a render, edit a segment/style/voice, then start it: verify snapshot output and exported SRT/VTT still use the original revision. Test stale dependency rejection, deleted watermark image and snapshot-pinned cleanup protection.

### Task 8: Queue, chains, recovery and artifact retention (estimate: 2 sessions)

Files: engine/frameflow/jobs and tests/engine/test_jobs.py.

- [ ] Implement one FIFO worker over the application database, immutable attempt directories, cancellation token and post-commit event publication.
- [ ] Persist a job transition after every completed stage and before launching the next stage.
- [ ] Implement preset auto-run chains through next_job_id, stopping per source on waiting_review/failed, and the batch review states.
- [ ] Classify errors into retryable, needs-user-action and terminal.
- [ ] Recover local interrupted attempts as SIDECAR_INTERRUPTED; recover sent provider requests into outcome_unknown/waiting_review without resending.
- [ ] Reuse artifacts whose input/configuration hashes match; mark stale artifacts on changed inputs.
- [ ] Add cleanup policy with active editor/extraction/snapshot reference checks; cleanup/model-install/tool-update jobs permit null source_video_id and cannot delete retained snapshot dependencies.
- [ ] Test restart at every stage, failure after translation, failure during render, attempt number monotonicity, cancel then retry with a late old result, chain stop on needs_review, FIFO order across two projects, provider outcome_unknown, retry and pinned cleanup.

### Task 8A: Headless pipeline CLI (vertical slice, estimate: 1 session)

Files: engine/frameflow/cli.py and tests/engine/test_cli.py.

- [ ] Add `frameflow run --project <dir> --preset <name> <url-or-file>...` that drives the same service layer and job chain as the API, then optionally bulk-renders ready sources.
- [ ] Print per-source status and output paths; exit non-zero if any source failed.
- [ ] Run a local MP4 end to end on Mac through the CLI before starting UI tasks. This slice is the base that the phase-2 VPS worker reuses.

### Task 9: React application shell, library and batch review (estimate: 2–3 sessions)

Files: apps/desktop/src/app, features/projects, features/sources, features/presets, features/jobs, features/settings and src/lib.

- [ ] Implement sidecar startup states: starting, ready, unavailable, incompatible and shutting down.
- [ ] Implement project creation/open/recent projects and root-folder selection.
- [ ] Implement preset list/editor, including region selection on a sample frame, watermark/mask placement, voice, glossary, fitting options and auto_run_until.
- [ ] Implement URL/file batch intake with preset selection, per-row validation and removal before start.
- [ ] Implement the batch review list (ready, needs_attention with reasons, failed) with open-in-editor and "render all ready".
- [ ] Implement source cards with thumbnail, platform, duration, extraction status and output status.
- [ ] Refetch job and batch on terminal/review events; test that the last job completing after the initial GET updates batch readiness.
- [ ] Add extraction setup screen with mode, region selection on orientation-correct source frame, sample FPS, installed ASR/OCR model and replacement-review action. Start only a saved config revision.
- [ ] Add settings for nonsecret provider/model/voice selection, spend caps, key presence/write/delete, source-cookie import/status, yt-dlp version/update/rollback, explicit model install/progress, and outcome_unknown retry with the possible-charge acknowledgement.
- [ ] Implement the reconnect protocol (buffer, GET, revision-ordered apply, 15-second polling supplement).
- [ ] Implement retry/cancel/open-folder actions with confirmation only for destructive cleanup.
- [ ] Test app reload while a job is running, project reopen after sidecar restart, and an older GET response arriving after a newer event (must be discarded).

### Task 10: Editor model and persistence (estimate: 2 sessions)

Files: apps/desktop/src/features/editor/model.ts, project-persistence.ts, history.ts and UI tests.

- [ ] Define EditorDraft schema_version=1 with active extraction ID, expected editor_revision, editable segment copies/commands and RenderSpec. Load/save through /editor; retain unsaved draft locally on conflict.
- [ ] Implement immutable update functions for segment text/timing, style, masks, watermarks, transform and audio mix.
- [ ] Implement draft-only undo/redo, bounded history and coalescing for drag/typing; reset history after atomic save, preserving returned durable ID mappings.
- [ ] Implement atomic save with optimistic revision; show reload-or-copy-draft conflict resolution without losing unsaved text. Dirty draft must save successfully before render/TTS commands.
- [ ] Implement invalidation markers so the UI tells the user when translation (including context_stale), TTS or render output is stale.
- [ ] Test round-trip serialization, invalid values, undo/redo, revision conflict after a background translation attached, and schema migration.

### Task 11: Preview and editor controls (estimate: 3 sessions)

Files: VideoCanvas.tsx, SubtitleLayer.tsx (JASSUB), SubtitleTimeline.tsx, SubtitleInspector.tsx, OverlayInspector.tsx, AudioInspector.tsx, EditorPage.tsx.

- [ ] Fetch PreviewManifest, then media access URLs; implement proxy fallback and actual WebView playback/seek on Mac/Windows. Use both source/output coordinate spaces and fixed geometry transform order.
- [ ] Render subtitles with JASSUB from the generated ASS and pinned fonts; overlays with canvas/CSS.
- [ ] Synchronize source-time video and assembled voice audio on seek, pause, buffering and speed changes, with 80-ms drift resync.
- [ ] Implement subtitle list/timeline with virtualized rows for large segment counts.
- [ ] Implement text edit, start/end time edit, split, merge, line break, style controls, per-segment audio preview and "re-translate with new context".
- [ ] Implement draggable masks with blur/solid mode and fill controls, imported watermark image/text layers, visible bounds and clamping.
- [ ] Implement crop/aspect presets, mirror, speed, music mode and original/voice volume controls.
- [ ] Show approximation status for preview typography and filters, with snapshot-based preview-render for verification.
- [ ] Test keyboard navigation, focus order, drag clamping, atomic split/merge/save, conflict draft preservation, playback-rate change, A/V resync and combined transform preview/export alignment.

### Task 12: Packaging and diagnostics (estimate: 2–3 sessions plus user Windows runs)

Files: packaging/, packaging/ffmpeg, Tauri bundle config, diagnostics UI and release checklist.

- [ ] Build the Python runtime separately for Mac ARM64 and Windows x64 with the mechanism chosen in Task 0; pin packages by hash.
- [ ] Bundle pinned FFmpeg builds with license notices and verify executable hashes; ship the baseline yt-dlp executable for first-launch copy.
- [ ] Keep model weights in a user-controlled model directory with visible setup/download progress.
- [ ] Display doctor capabilities, selected backends, yt-dlp version and actionable missing-dependency errors.
- [ ] Install on actual Mac and Windows without global Python/FFmpeg.
- [ ] Verify app close kills sidecar and child FFmpeg/yt-dlp; verify filesystem permissions and project path migration.
- [ ] Verify Windows CUDA/NVENC and Mac CPU/VideoToolbox fallback with real probes.
- [ ] Document code-signing/notarization as release work if the app is distributed beyond personal machines.

### Task 13: Acceptance and measured batch (estimate: 1–2 sessions plus user review)

Files: docs/phase-1-release-checklist.md, docs/phase-1-acceptance-report.md and docs/phase-1-operations.md.

- [ ] Run local MP4 end to end on Mac: import → extract → translate → TTS → edit → render.
- [ ] Run one Bilibili and one Douyin source end to end where access is available, including cookie import and one yt-dlp update/rollback.
- [ ] Run OCR mode and ASR mode separately; verify timestamps and manual subtitle quality.
- [ ] Apply blur, watermark, Vietnamese subtitle, 9:16 crop, background-only music mode and audio mix; inspect output visually and by listening.
- [ ] Run a sequential batch of 10 videos of approximately 5 minutes with one preset through the auto-run chain; record wall time, peak RAM, disk growth, needs_attention count and reasons, failures and manual quality.
- [ ] Restart the app during download, separation, extraction, TTS and render; verify recovery without source corruption.
- [ ] Verify dedupe, cache reuse, output manifest, retention cleanup, spend cap and provider-key/cookie redaction.
- [ ] Verify segment create/patch/split/merge/delete through editor saves, hybrid mismatch review, outcome_unknown acknowledged retry, reconnect ordering, snapshot stability under concurrent edits, solid masking, immutable watermark assets, output-time SRT/VTT and seek on both WebViews.
- [ ] Mark every acceptance item observed, partially verified, blocked or unverified.

## Execution order and commits

Run Task 0 first. Then Tasks 1–3. Task 4 and Task 5 can proceed once the domain contract exists. Task 6 depends on extraction. Task 7 and Task 8 depend on localization and domain artifacts. Task 8A runs after Task 8 and before UI work. Tasks 9–11 depend on the API/job/editor contracts. Task 12 depends on all runtime paths. Task 13 is last. Total rough estimate: about 35–45 agent sessions, excluding external waits.

Use one focused commit per task. Do not combine provider changes with UI changes. If a feasibility result changes a library or backend, update the design and this plan before proceeding.

## Definition of done

On both an M1 Pro Mac and the RTX 2060 Windows machine, the packaged app can import a batch of accessible Bilibili/Douyin URLs or local MP4s with one preset, run them automatically to review, produce timestamped Chinese segments through embedded subtitles/OCR/ASR, translate them to Vietnamese, generate Vietnamese voice, let the user edit segments and overlays, render a valid 9:16 MP4 with Vietnamese subtitle/voice/blur/watermark, recover from a stage failure, and leave a manifest describing inputs, configuration and output hashes.

## Known limits

The plan cannot guarantee Bilibili/Douyin availability, OCR accuracy, translation quality, TTS quality or GPU performance before the real feasibility samples run. Those are observed acceptance results, not assumptions. Full phase-2 VPS/web behavior remains in docs/phase-2-backlog.md.
