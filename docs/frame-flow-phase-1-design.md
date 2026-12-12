# FrameFlow — Phase 1 design

**Status:** Revised after independent plan review; technical choices agreed, runtime feasibility not yet demonstrated.

**Implementation contract:** docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md is the canonical schema/API/task contract. The feasibility plan supplies measurable gates. This design summarizes the same decisions; no document claims completed runtime verification.

## Intent

FrameFlow is a private desktop application for macOS and Windows. It imports batches of Bilibili/Douyin URLs or local video files, extracts speech or burned-in subtitles, translates the content to Vietnamese, creates Vietnamese voice audio, lets the user edit subtitles and visual overlays, and renders publishable videos locally.

Phase 1 optimizes for one user (with occasional family use), local storage, the MacBook Pro M1 Pro and a Windows 11 machine with an RTX 2060. It does not require a VPS, public accounts, multi-tenant hosting, or n8n.

## Goals

- Import one or many URLs and local files, apply a saved preset (frozen into the batch at import) to the whole batch, and let each video run automatically up to review; open the editor only for videos that need attention.
- Download and retain source files locally.
- Support two extraction paths: OCR for burned-in subtitles and ASR for spoken dialogue without a subtitle track.
- Translate subtitle segments to Vietnamese while preserving timestamps and source text.
- Generate Vietnamese voice audio per segment through a replaceable TTS provider.
- Edit subtitle text/timing, subtitle style, watermark, blur masks, crop, mirror and audio mix in an in-app editor.
- Render a final MP4 locally with FFmpeg.
- Keep resumable job state and intermediate artifacts so failures do not repeat completed paid steps.
- Run from one codebase on macOS ARM64 and Windows x64.

## Non-goals for phase 1

- VPS processing, web administration, public SaaS accounts, or multi-user tenancy.
- Always-on monitoring while both computers are off.
- Full CapCut-style non-linear editing, arbitrary keyframes, effects marketplace, or mobile/iPad app.
- Automatic publishing to Facebook/TikTok as a prerequisite for the editing pipeline. Publishing is a phase-2 integration.
- Bypassing platform access controls or handling content without the user's responsibility for usage rights.

## Chosen approach

### Desktop shell

Use **Tauri 2 + Rust** for the native shell. It owns the window, file dialogs, app lifecycle, sidecar startup, secure local IPC and platform packaging. Tauri is preferred over Electron because the application does not need a bundled Chromium runtime and should remain small.

### UI

Use **React + TypeScript + Vite**. The editor is a desktop-oriented React interface with a video preview, subtitle segment list/timeline and overlay controls. `zustand` holds transient editor state; server state is loaded from the local API and persisted by commands.

### Local engine

Use **Python 3.12** as a packaged sidecar service. Tauri starts it on a loopback-only random port and passes an authentication token. The service exposes a small local HTTP API and a WebSocket progress stream. It owns SQLite, the local job queue, media adapters, AI provider calls and FFmpeg invocation.

Python is a deliberate ecosystem choice: OCR, ASR and source-separation libraries, audio/video tooling and AI SDKs are already available. The interpreter is bundled with the app (PyInstaller or python-build-standalone + uv, chosen by feasibility); the user does not install Python.

### Persistence and files

- One application-wide SQLite database for presets, projects, source metadata, subtitle segments, render specs, jobs and artifacts; a project is a folder of media plus a database row.
- A per-project directory for source, proxy, audio, subtitle and output files.
- The database stores relative paths and SHA-256 hashes, never large binary blobs.
- Intermediate artifacts remain while referenced by an active project, extraction or queued/running/retained render snapshot. Cleanup checks references and never removes pinned artifacts merely because a later step succeeded.

### Media engine

- Invoke a pinned FFmpeg build as a subprocess. Do not encode after every UI change; the editor only updates a project specification and one final render applies all filters.
- Use NVENC on Windows when available; use VideoToolbox on Apple Silicon when available; fall back to libx264/libvpx CPU encoders.
- Keep filter construction in a typed render-plan module so user text cannot become shell syntax.

## End-to-end phase-1 flow

```text
URL/file batch
  → source adapter and local download
  → inspect media and choose extraction path
  → ASR or OCR
  → timestamped source segments
  → Vietnamese translation
  → Vietnamese TTS segments
  → editor project JSON
  → local preview with overlays
  → one FFmpeg render
  → output MP4 + SRT/VTT + run manifest
```

### Source adapters

Define a common `SourceAdapter` interface. Start with Bilibili and Douyin URL handling, plus local-file import. Each adapter returns a normalized source record (platform, source ID, title, duration, local path, thumbnail, source hash). Public URLs and user-supplied login/session data are handled within the platform's terms; adapter failures are visible, classified (auth-required, extractor-failed, unavailable, rate-limited) and resumable.

yt-dlp runs as the official standalone executable kept in the application-data directory, so it can be updated (checksum-verified, with rollback) without releasing a new app. Users import per-platform cookies.txt files; they are stored encrypted with a key held in the OS keychain and passed to yt-dlp through a temporary file per call.

### Subtitle/audio extraction

1. `ffprobe` checks for embedded subtitle streams and extracts them when present.
2. For burned-in subtitles, the user selects an OCR region; OpenCV samples frames and the OCR backend chosen by feasibility (RapidOCR or PaddleOCR) recognizes Chinese text. Consecutive identical text is merged into one timestamped segment.
3. For spoken dialogue without a subtitle track, FFmpeg extracts mono 16 kHz audio (or uses the separated vocals) and the ASR backend chosen by feasibility (faster-whisper, SenseVoice/Paraformer or mlx-whisper) produces timestamped Mandarin segments. CUDA is used on Windows when supported; the Mac uses whatever the chosen backend supports there, with CPU fallback.
4. Optional source separation (Demucs or audio-separator, selected by feasibility) splits vocals from background audio so the Vietnamese voice can replace the Chinese speech while keeping music. Separation quality is not guaranteed; leakage is reviewed by listening.
5. Hybrid mode keeps ASR timing and canonical text and aligns OCR candidates by temporal overlap. Disagreements require review; no silent substitution. No-audio hybrid offers OCR mode.
6. Extraction config is revisioned; results explicitly record complete, no_content, unsupported or failed. Replacement extraction never overwrites edited segments without activation review.

### Translation and TTS

- `Translator` and `TTSProvider` are explicit interfaces so provider changes do not change the editor or renderer.
- The first provider is configured by environment/desktop settings; its key is stored in the OS keychain, never SQLite plaintext.
- Translation requests contain a batch of segments plus adjacent context, a per-preset glossary and a per-segment length budget, and must return the same segment IDs, Vietnamese text and no extra prose. The translation cache key covers the exact context and glossary; editing a source sentence marks neighbouring translations context-stale for optional re-translation.
- TTS is generated per segment so a failed or edited sentence can be regenerated without repeating the whole video.
- Cache raw provider audio separately from fitted slot audio: timing edits reuse raw TTS and rebuild only fitting/voice-track artifacts.
- A timing fitter handles silence, small speed adjustments and overflow warnings. It never silently drops words.
- Fit raw TTS into source-time slots in order: silence padding, speed-up up to a configurable maximum (default 1.2), borrowing silence before the next segment without overlapping its voice, then one shortened re-translation marked for review. Remaining overflow blocks render pending correction or explicit per-segment voice disable.
- Provider requests are recorded as prepared/sent/succeeded/failed/outcome_unknown. A request whose outcome is unknown after sending is never resent automatically; the user retries explicitly, acknowledging a possible extra charge. A per-provider daily spend cap stops requests before they are sent.

### Editor

The editor operates on a project JSON rather than mutating source media. Phase-1 editing includes:

- subtitle text, start/end time and line breaks;
- font, size, color, outline, background and position;
- user-defined blur/mask rectangles for burned-in source subtitles;
- text/image watermark position and opacity;
- crop/aspect preset (including 9:16), mirror and speed;
- original audio volume, generated voice volume and optional background-music retention;
- per-segment voice preview and regeneration.

Segment create/patch/split/merge/delete happen inside one atomic editor save, checked against a single per-source editor revision. Background job results are attached only if they come from the active attempt and their input still matches, and attaching them bumps the revision, so a stale editor save gets a conflict instead of overwriting them. EditorDraft supports unsaved undo/redo; render saves the draft first. Immutable RenderSnapshot pins source, segments/text/timing/revisions, voice, RenderSpec, fonts and image assets on enqueue. Later edits never change queued output.

Preview plays media through the Tauri asset protocol with a per-file scope (a ticketed sidecar stream is the fallback if feasibility shows seeking problems), renders subtitles with JASSUB from the same ASS file the renderer burns in, draws other overlays on canvas, and plays a generated source-time voice track synchronized to video. Preview remains an approximation; an FFmpeg preview render checks fidelity. Image watermarks are imported as immutable project assets.

Masks/crop use the orientation-correct source frame; watermarks use the output frame. Filter order is orientation, blur/solid masks, crop, mirror, scale/pad, Vietnamese subtitles, watermark and global speed. Generated text stays readable, not mirrored. Editor times stay source-time; exported SRT/VTT and video times divide by speed (0.5–2.0). Audio tempo changes once with video.

### Jobs and recovery

SQLite stores created/queued/running/waiting_review/completed/failed/cancelled job states, separate stage checkpoints and numbered JobAttempt directories. A preset batch chains download, optional separation, extraction, translation, TTS and preview render per source, stopping at review; final render needs user approval or an explicit bulk render of ready videos. Interrupted local steps resume validated artifacts; interrupted sent provider calls require reconciliation. Completed jobs remain terminal; edits create new jobs.

Media times/durations use integer source-time milliseconds; lifecycle timestamps use UTC ISO-8601 with Z. Database state is authoritative; progress events are notifications. After reconnecting, the UI refetches state and applies updates only in increasing revision order.

## Technical libraries

| Area | Phase-1 choice |
|---|---|
| Native shell | Tauri 2, Rust, `tauri-plugin-shell`, dialog and filesystem plugins |
| UI | React, TypeScript, Vite, Zustand, React Router, CSS modules or Tailwind |
| Local API | FastAPI, Uvicorn, Pydantic |
| Database | Python `sqlite3` with SQL migrations; SQLAlchemy only if the model outgrows direct access |
| Queue | SQLite-backed local queue plus `asyncio`; no Redis in phase 1 |
| Download | Standalone `yt-dlp` executable, updatable outside the app bundle, with isolated Bilibili/Douyin adapters, cookie import and classified errors |
| Media inspection | `ffprobe` |
| OCR | OpenCV + one backend chosen by feasibility: RapidOCR (ONNX Runtime) or PaddleOCR |
| ASR | One backend chosen by feasibility: faster-whisper, SenseVoice/Paraformer (FunASR) or mlx-whisper on Mac; must give cue-level timestamps |
| Source separation | Demucs (htdemucs) or audio-separator, chosen by feasibility; optional per preset |
| Translation | One structured-output LLM provider adapter; batch segments with context, glossary and length budget |
| TTS | One Vietnamese TTS provider chosen by feasibility (Azure, Google Cloud, FPT.AI, Viettel AI or ElevenLabs); segment-level audio files |
| Subtitle preview | JASSUB (libass in WASM) on the same ASS file as the render |
| Render | Pinned FFmpeg subprocess, NVENC/VideoToolbox/libx264 selection |
| Secrets | macOS Keychain / Windows Credential Manager through a keyring library |
| Packaging | PyInstaller sidecar or python-build-standalone + uv (chosen by feasibility), Tauri bundling, signed installers when distribution begins |
| Tests | pytest for engine, Vitest/React Testing Library for UI, fixture videos and golden subtitle/render manifests |

## Resource policy

The MacBook M1 Pro (16 GB) is the compatibility baseline. Windows RTX 2060 is the preferred local acceleration machine. Phase 1 processes one render job at a time by default; concurrency is configurable only after measuring memory and thermals. Source and output files remain on the selected computer.

## Risks and explicit unknowns

- Bilibili/Douyin access, login flow, anti-bot controls and allowed automation can change; each adapter needs a real end-to-end spike before broad UI work.
- OCR quality depends on subtitle font, motion, background and region selection. A manual correction path is required.
- TTS duration may exceed the original segment; timing fitting needs quality review.
- GPU acceleration differs by FFmpeg build and driver. Startup diagnostics must show the selected encoder and model backend.
- Video reuse must be legally reviewed by the user; processing does not grant distribution rights.

## Definition of done for phase 1

Given a supported Bilibili/Douyin URL or local MP4, the user can produce a Vietnamese-subtitled and Vietnamese-voiced 9:16 MP4 with source-subtitle masking and watermark, edit the segment text/timing before rendering, resume after a failed step, and find the output and manifest in the project folder on both Mac and Windows.

Every retained output also includes output-time Vietnamese SRT and VTT. Acceptance covers hybrid disagreement, snapshot stability under edits, provider ambiguity, ticketed seek/voice playback and combined geometry/speed rendering. Feasibility thresholds are in the feasibility plan; unlabeled quality samples and missing Windows access remain unverified.
