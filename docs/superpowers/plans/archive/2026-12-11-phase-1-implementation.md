# FrameFlow Phase 1 Implementation Plan (superseded)

> Superseded by `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md`, which contains the complete contracts, schemas, invalidation rules, editor behavior, packaging checks and acceptance steps.

> For agentic workers: use the subagent-driven or executing-plans skill to implement this plan task by task. Steps use checkbox syntax for tracking.

Goal: Build the private FrameFlow desktop application for macOS and Windows. It imports Bilibili/Douyin URLs or local files, extracts Chinese dialogue or burned-in subtitles, translates to Vietnamese, generates Vietnamese voice, edits subtitle/blur/watermark settings, and renders a local MP4.

Architecture: Tauri 2/Rust owns the native shell and starts a loopback-only Python sidecar. React/TypeScript is the editor. The Python 3.12 sidecar owns FastAPI, SQLite, the local queue, media adapters, provider calls and FFmpeg. The editor saves a project specification; one final render applies all media filters.

Tech stack: Tauri 2, Rust, React, TypeScript, Vite, Python 3.12, FastAPI, Uvicorn, Pydantic, SQLite, OpenCV, PaddleOCR, faster-whisper, configurable translation/TTS adapters, pinned FFmpeg, PyInstaller, pytest, Vitest and React Testing Library.

Spec: docs/frame-flow-phase-1-design.md

## Global Constraints

- Phase 1 is local-only: no VPS, public web admin, Redis, n8n or remote-worker protocol.
- macOS ARM64 and Windows x64 use one source tree.
- MacBook Pro M1 Pro/16 GB is the baseline; Windows RTX 2060 is optional acceleration.
- Source/output media remains on the selected computer; SQLite stores metadata and relative paths only.
- Process one render job at a time until memory and thermal measurements justify concurrency.
- Do not bypass CAPTCHA or access controls. Report unsupported or login-required source states.
- Store provider credentials in the OS keychain; redact secrets from logs.
- Pass user text to subprocesses as arguments or validated filter data, never shell code.

## Review Focus

- Restarting during any stage must recover a job without repeating completed paid calls.
- Duplicate platform IDs or file hashes must converge on one source artifact.
- OCR and ASR must preserve timestamps, Unicode and explicit confidence/warnings.
- Translation/TTS responses with missing, duplicate or reordered segment IDs must fail validation.
- Blur/watermark coordinates must be clamped; Unicode paths and cancelled renders must be safe.
- A packaged app must start without a globally installed Python/FFmpeg and kill the sidecar on exit.

## Repository map

    apps/desktop/                 Tauri shell and React UI
      src/                        React routes, editor state and components
      src-tauri/                  Rust commands and sidecar lifecycle
    engine/frameflow/             Python local service and media pipeline
      api/                        FastAPI routes and WebSocket events
      db/                         SQLite connection, migrations and repositories
      domain/                     Pydantic models and state transitions
      media/                      source, extraction, localization and render
      providers/                  translation and TTS adapters
      jobs/                       queue, retry, recovery and cancellation
      security/                   keyring and redacted logging
    tests/                        Python and frontend tests
    fixtures/media/               tiny synthetic fixtures only
    packaging/                    PyInstaller and FFmpeg manifests

## Task 1: Bootstrap and diagnostics

Files: pyproject.toml, package.json, apps/desktop, engine/frameflow, tests, .gitignore and Makefile or task runner.

Interfaces:

- make test-engine, make test-ui, make lint and make doctor are stable commands.
- frameflow doctor --json returns Python, Node, FFmpeg, ffprobe, encoder and writable-project diagnostics.

- [ ] Create the directory map and dependency groups for base engine, OCR, ASR, providers and development.
- [ ] Add pytest/Vitest smoke tests and run them before feature code.
- [ ] Ignore virtual environments, node_modules, model caches, credentials, work files and generated media.
- [ ] Implement doctor using argv arrays and shell=False; report each encoder as usable, failed or unavailable.
- [ ] Test the doctor on the Mac and record Windows-only checks as pending.
- [ ] Commit: feat: add FrameFlow bootstrap diagnostics.

## Task 2: Domain model, SQLite and migrations

Files: engine/frameflow/domain/models.py, states.py, db/connection.py, db/migrations/001_initial.sql, db/repositories.py and tests/engine/test_domain.py.

Interfaces:

- Project(id, name, root_path, created_at)
- SourceVideo(id, project_id, platform, source_ref, source_hash, path, duration_ms)
- Segment(id, source_video_id, start_ms, end_ms, source_text, translated_text, confidence)
- RenderSpec(source_video_id, subtitle_style, masks, watermarks, audio, output)
- Job(id, source_video_id, state, step, attempts, error_code)
- transition(job, event) -> Job

- [ ] Write tests for legal/illegal transitions, duplicate source identity, Unicode paths and transaction rollback.
- [ ] Implement migrations and parameterized repositories.
- [ ] Add indexes for project/source hash, platform/source reference and state/updated time.
- [ ] Persist relative paths, hashes, provider request IDs and artifact metadata; never binary media in SQLite.
- [ ] Run migration and focused tests.
- [ ] Commit: feat: add local domain and persistence.

## Task 3: Loopback API and Tauri sidecar lifecycle

Files: engine/frameflow/api/app.py, routes/projects.py, routes/jobs.py, events.py, security/session.py, apps/desktop/src-tauri/src/sidecar.rs, tests/engine/test_api.py and Rust sidecar tests.

Interfaces:

- GET /health returns status, version, FFmpeg and capabilities.
- POST /projects creates a project.
- POST /projects/{id}/sources imports source references.
- POST /jobs/{id}/start and /jobs/{id}/cancel control jobs.
- GET /jobs/{id} returns durable job state.
- WebSocket /events emits job ID, state, step, progress, message and artifact IDs.
- spawn_sidecar() returns base URL, auth token and child handle.

- [ ] Test token rejection, health, project creation, job status and event ordering.
- [ ] Implement random per-launch token, loopback binding, structured errors and graceful shutdown.
- [ ] Implement Tauri readiness timeout and child termination on app exit.
- [ ] Test with a fake sidecar and a real local FastAPI process.
- [ ] Commit: feat: add authenticated local sidecar API.

## Task 4: Batch sources and extraction

Files: engine/frameflow/media/sources/base.py, bilibili.py, douyin.py, local_file.py, source_service.py, probe.py, embedded_subtitles.py, ocr.py, asr.py, extraction_service.py and tests/engine/test_sources.py/test_extraction.py.

Interfaces:

- SourceAdapter.can_handle(ref) -> bool
- SourceAdapter.inspect(ref, credentials) -> SourceMetadata
- SourceAdapter.download(metadata, target_dir) -> DownloadedSource
- import_batch(project_id, refs) -> list[SourceResult]
- probe_media(path) -> MediaInfo
- extract_embedded(path) -> ExtractionResult
- extract_burned_in(path, region, sample_fps=2.0) -> ExtractionResult
- transcribe_speech(path, model) -> ExtractionResult
- select_extraction_path(media, requested) -> ExtractionMode

- [ ] Test local import, malformed URL, duplicates, invalid OCR region, no-audio/no-subtitle and one-failure-does-not-stop-batch.
- [ ] Implement Bilibili/Douyin adapters behind one interface. Use yt-dlp only where supported and retain safe error codes.
- [ ] Implement ffprobe stream inspection; image subtitle streams must return explicit unsupported/OCR outcomes.
- [ ] Implement OpenCV sampling plus PaddleOCR and merge identical text only across adjacent frames without a gap.
- [ ] Implement faster-whisper with CPU fallback and CUDA capability reporting.
- [ ] Run one user-selected Bilibili URL, Douyin URL, burned-in clip and spoken-only clip; record actual access, latency, memory and timestamp quality.
- [ ] Commit: feat: add source and extraction pipeline.

## Task 5: Vietnamese localization providers

Files: engine/frameflow/providers/translation.py, tts.py, provider_errors.py, media/localization.py and tests/engine/test_localization.py.

Interfaces:

- Translator.translate(segments, target="vi") -> list[TranslatedSegment]
- TTSProvider.synthesize(segment, voice) -> AudioArtifact
- validate_segment_response(source_ids, response_ids) -> None
- fit_voice(audio, slot_ms) -> TimingFit

- [ ] Test missing/duplicate/reordered IDs, provider retry behavior and overflow warnings.
- [ ] Implement provider-neutral contracts and one configured translation provider plus one official Vietnamese TTS provider after credentials and spend limits are supplied.
- [ ] Store keys in the OS keychain; cache translation/TTS by input hash, provider, model, voice and configuration version.
- [ ] Generate one audio artifact per segment and an assembled voice track.
- [ ] Allow limited speed fitting and silence padding; never silently truncate overflow.
- [ ] Manually listen to a representative result and record speech quality separately from automated tests.
- [ ] Commit: feat: add Vietnamese localization providers.

## Task 6: Render-plan compiler and job runner

Files: engine/frameflow/media/render_spec.py, ffmpeg_plan.py, renderer.py, subtitle_serialization.py, jobs/runner.py, recovery.py, cancellation.py, artifacts.py and tests/engine/test_render.py/test_jobs.py.

Interfaces:

- compile_render_plan(spec, media, capabilities) -> RenderPlan
- render(plan, output_path, cancel) -> RenderResult
- write_srt(segments) -> str; write_ass(segments, style) -> str
- enqueue_source_job(source_id) -> Job
- run_job(job_id) -> None
- recover_abandoned_jobs(now) -> list[str]
- cleanup_artifacts(project_id, policy) -> CleanupReport

- [ ] Test escaped Unicode subtitle text, off-frame overlays, filter generation, cancellation cleanup, restart at every state and artifact reuse.
- [ ] Implement one final FFmpeg invocation for crop/aspect, blur, subtitles, watermark, audio mix and selected encoder.
- [ ] Select NVENC, VideoToolbox or libx264 only after a successful capability probe.
- [ ] Implement one-worker FIFO execution, durable transitions after each step, idempotent inputs and safe temporary directories.
- [ ] Inject a failure after translation and verify resume starts at TTS.
- [ ] Render synthetic and real short clips; verify duration, streams, subtitle appearance and audio with ffprobe plus visual/listening inspection.
- [ ] Commit: feat: add resumable render pipeline.

## Task 7: Desktop library and editor

Files: apps/desktop/src/app, features/projects, features/sources, features/jobs, features/editor/model.ts, EditorPage.tsx, VideoCanvas.tsx, SubtitleTimeline.tsx, SubtitleInspector.tsx, OverlayInspector.tsx, AudioInspector.tsx, src/lib/api.ts, events.ts and project-persistence.ts.

Interfaces:

- api.createProject, api.importBatch, api.startJob, api.cancelJob and api.getJob.
- useJobEvents(jobId) returns ordered events and reconnects after sidecar restart.
- EditorProject mirrors RenderSpec and stores all times in milliseconds.
- updateSegment, addMask, updateWatermark, setAudioMix and saveProject are pure state actions before persistence.
- previewAt(time_ms) -> PreviewState.

- [ ] Write UI tests for batch input, duplicate/error rows, progress reconnect, segment edits, split/merge, line breaks, rectangle clamping, undo/redo and project reload.
- [ ] Implement sidecar startup screen, project library, file picker, URL batch input, thumbnails and per-video progress.
- [ ] Implement HTML video plus canvas overlays; do not put full video data in React state.
- [ ] Implement subtitle text/timing/style, blur masks, text/image watermark, crop 9:16, mirror, audio sliders and per-segment TTS regeneration.
- [ ] Mark timing overflow as needs-review and show the user the exact segment.
- [ ] Compare preview to FFmpeg output on a fixture and document differences.
- [ ] Commit: feat: add FrameFlow desktop editor.

## Task 8: Packaging, acceptance and release

Files: packaging/pyinstaller/frameflow.spec, packaging/ffmpeg/manifest.json, Tauri bundle configuration, docs/phase-1-release-checklist.md and docs/phase-1-acceptance-report.md.

- [ ] Bundle the Python sidecar and pinned FFmpeg separately for Mac ARM64 and Windows x64; do not cross-compile target binaries.
- [ ] Add explicit model setup/download progress and offline/error states; never download weights invisibly during a render.
- [ ] Install and run on actual Mac and Windows machines without global Python/FFmpeg.
- [ ] Verify sidecar lifecycle, file permissions, cancellation, clean uninstall, Windows CUDA/NVENC and Mac CPU/VideoToolbox fallback.
- [ ] Run a measured 10-video by 5-minute sequential batch and record wall time, peak memory, disk growth, failures and manual quality results.
- [ ] Verify source immutability, dedupe, recovery, output manifest and retention cleanup.
- [ ] Mark each feature observed, partially verified, blocked or unverified. Do not treat process exit zero as speech or visual quality proof.
- [ ] Commit: docs: record FrameFlow phase one acceptance.

## Dependencies and execution order

Run the feasibility plan first. Tasks 1–3 establish the local contract. Task 4 can start after Task 2. Task 5 depends on extraction contracts. Task 6 joins Tasks 4–5. Task 7 depends on Tasks 3 and 6. Task 8 is last. If the feasibility spike invalidates PaddleOCR, faster-whisper, a provider or an encoder, update the design before continuing.
