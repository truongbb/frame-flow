# FrameFlow Phase 1 Feasibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Verify downloads, subtitle extraction, Vietnamese dubbing, final render and desktop packaging before building the production editor.

**Architecture:** Build a disposable command-line feasibility harness around the selected Python engine libraries, with a minimal Tauri shell only for packaging checks. The desktop pipeline remains local and independent on each computer. Successful experiments inform production modules; the harness is not the production job service.

**Tech Stack:** Python 3.12, FFmpeg/ffprobe, the standalone yt-dlp executable, OpenCV; candidate OCR backends RapidOCR and PaddleOCR; candidate ASR backends faster-whisper, SenseVoice/Paraformer (FunASR) and mlx-whisper on Mac; candidate separation backends Demucs (htdemucs) and audio-separator; one structured-output LLM translation API; Vietnamese TTS candidates Azure, Google Cloud, FPT.AI, Viettel AI and ElevenLabs; Tauri 2/React/TypeScript and JASSUB for the packaging/preview probe.

**Spec:** `docs/frame-flow-phase-1-design.md` (agreed language/platform choices; remaining behavior is proposed until reviewed).

## Global Constraints

- A private desktop application for macOS and Windows.
- Run from one codebase on macOS ARM64 and Windows x64.
- Source and output files remain on the selected computer.
- Phase 1 processes one render job at a time by default.
- The user's Mac is M1 Pro/16 GB; the Windows machine has an RTX 2060.
- No VPS, Redis, n8n or remote desktop-worker coordination in this milestone.
- Store scratch artifacts under `work/`, excluded from Git. Never commit cookies, credentials, full downloaded media or model weights.
- Paid API experiments require a provider choice, credentials and an agreed spend cap. Do not infer these from a subscription or another project's settings.
- Document source/URL access failures; do not bypass CAPTCHA or access controls.

## Review Focus

- Unicode paths and subtitle text containing quotes, colons and backslashes must not break FFmpeg commands or invoke shell syntax: verify in Task 1 and Task 4.
- A present encoder name does not prove working acceleration: encode and decode a short sample in Task 1.
- Missing audio, missing subtitles and unreadable OCR must produce explicit outcomes: test in Task 3.
- Missing/reordered translation segment IDs and TTS overflow must not silently corrupt the timeline: validate in Task 4.
- App launch on a clean target must not require a globally installed Python/FFmpeg: verify on both operating systems in Task 5.

## Measurable gate thresholds

These are proposed engineering acceptance defaults for the experiments, not performance claims. Record a justified change in the results ledger before using a different threshold. A failed gate blocks the affected feature/backend, not unrelated deterministic local work.

| Gate | Fixture and pass criteria | Evidence required |
|---|---|---|
| Source intake | One real accessible Bilibili and one Douyin example download and decode, each attempted without and with imported cookies; duplicate URL/platform ID creates no second source file. Errors are classified as auth-required, extractor-failed, unavailable or rate-limited. A yt-dlp update with checksum check and a rollback both succeed. Login-required/blocked is a failure for that source gate, not a passed local-import substitute. | Tool version, access conditions with/without cookies, error classes and ffprobe report. |
| OCR | Three representative Chinese burned-in clips, at least 50 manually labelled cues total; normalized character error rate at most 10 percent, at least 90 percent cue recall, and at least 90 percent matched boundaries within 500 ms. | Model ID/version, region, FPS, labels and aligned errors. |
| ASR | Three spoken Chinese clips, at least 50 labelled cues total; character error rate at most 20 percent, at least 90 percent cue recall and at least 90 percent boundaries within 500 ms. | Reference transcript/timings, model/precision and sampled mismatches. |
| Hybrid | Contradicting ASR/OCR candidates are retained, needs_review is emitted, and no duplicate voice segments are created; no-audio hybrid returns unsupported. | Deterministic mismatch and no-audio assertions. |
| Separation | Two clips with speech over music: background stem has no clearly intelligible Chinese speech by listener review on both; stems match source duration within one audio frame; on the five-minute fixture, runtime is recorded on M1 and RTX 2060. Leakage or lost sound effects are recorded, not hidden. | Backend/model, runtime, memory and listening record. |
| Translation | Ten fixture batches preserve every ID; no automatic resend after a timeout whose outcome is unknown. Vietnamese review: at least 27 of 30 cues acceptable, with no polarity, number or name error. | Provider/model/prompt revision and review record. |
| TTS/timing | At least 30 cues produce decodable audio or explicit failures; fitting never overlaps the next voice or truncates. Record the overflow rate at speed 1.2 alone, then after adding the length budget, gap borrow and one shortened re-translation; target: at most 10 percent of cues still need review after all steps. Shortened re-translations keep meaning in at least 9 of 10 sampled cases. At least 27 of 30 cues are intelligible/natural by listener review. At least two TTS providers compared on the same 30 cues. | Voice/model IDs, durations, per-strategy overflow rates, fitted manifest and listening record. |
| Final render | Labelled-grid plus five-minute fixture with Vietnamese subtitle, blur/solid mask, watermark, 9:16, mixed voice and speed 0.5/1/2 all decode. Duration error is at most max(100 ms, two frames); source is unchanged; SRT/VTT use output time. | ffprobe, hashes and visual/listening results. |
| Resource | Warm ASR at most 2x source duration, OCR at most 3x, render at most 2x at recorded resolution/preset; peak process-tree memory at most 8 GiB on Mac and 60 percent installed RAM on Windows; CUDA memory at most 80 percent VRAM; at least 20 GiB free disk. | Model/precision, source properties, RSS/VRAM/disk and elapsed times. |
| Provider cost/recovery | Provider/voice and spend cap configured before live calls; usage/price recorded or marked unavailable. Crash after sent enters outcome_unknown and nothing is resent without an acknowledged retry; a request over the spend cap or for a provider without a configured price is not sent; a post-send provider error keeps its cost reservation. | Redacted request-ledger and live usage evidence. |
| Packaging | Actual Mac ARM64 and Windows x64 launch without global Python/FFmpeg, play/seek a proxy plus voice through the Tauri asset protocol with a per-file scope (or, if that fails, the sidecar ticket stream), show a JASSUB subtitle frame, render a short clip and stop child process tree. Compare PyInstaller with python-build-standalone + uv on size, build reliability and clean-target launch. | Build logs, clean-target launch, transport decision, FFmpeg probe and model/driver requirements. |

Production release additionally requires all ten sequential approximately five-minute outputs to pass. Transient failures may be recovered through the specified path but must remain visible in the results ledger. A process exit code alone never passes a quality gate.

## Fixture and backend decision record

- Store fixture IDs, hashes, duration/resolution/FPS, extraction mode, reference provenance, environment and backend versions in the results ledger; do not commit full third-party video.
- Select model IDs, precision, weight size/hash, package versions, CUDA/driver requirements and provider/model/voice before production dependency pinning. Faster-whisper on M1 is CPU unless a separate tested backend is selected.
- The packaging probe must exercise the production media-ticket Range/HEAD transport and one seek plus generated-voice synchronization; raw file playback is insufficient.
- The full implementation plan governs hybrid matching, geometry, timestamps, timing fitting, artifacts, provider ambiguity and SRT/VTT output.

## Files and responsibilities

All paths below are proposed new files. No implementation exists yet.

- `pyproject.toml`: Python 3.12 experiment dependencies, split into OCR/ASR/API extras where needed.
- `.gitignore`: excludes environments, model weights, credentials and generated media.
- `experiments/contracts.py`: small shared experiment data models.
- `experiments/doctor.py`: runtime, media-tool and hardware probes.
- `experiments/sources.py`: Bilibili/Douyin download experiments, local import and batch report.
- `experiments/extract.py`: embedded-track, OCR and ASR experiments across candidate backends.
- `experiments/separate.py`: vocals/background separation experiments.
- `experiments/localize.py`: translation/TTS validation, timing and final-render experiment.
- `experiments/package_probe/`: minimal Tauri app and packaged Python process; no editor.
- `tests/experiments/`: focused assertions for deterministic media/validation boundaries.
- `work/feasibility/`: generated synthetic clips, downloaded source, artifacts and run results; untracked.
- `docs/phase-1-feasibility-results.md`: evidence ledger with runtime/quality/packaging conclusions.

## Task 1: Hardware and media baseline

**Files:** Create `pyproject.toml`, `.gitignore`, `experiments/contracts.py`, `experiments/doctor.py`, `tests/experiments/test_doctor.py`.

**Interfaces:**
- Produce `ToolReport(platform: str, ffmpeg_version: str | None, ffprobe_version: str | None, encoder_results: dict[str, str])`.
- Produce `probe_tools(workspace: Path) -> ToolReport`; report each encoder as usable/failed/unavailable, not merely listed.
- Shared `Segment(id: str, start_ms: int, end_ms: int, source_text: str, translated_text: str | None)` validates nonnegative start and strictly later end; `ExtractionResult(status: str, segments: list[Segment], warnings: list[str])` records explicit no-content results.

- [ ] Write assertions for invalid segment intervals and for a missing-tool report that does not crash.
- [ ] Run `python -m pytest tests/experiments/test_doctor.py -q`; confirm failure before implementation.
- [ ] Implement the contracts and probe. Run subprocesses with argv arrays and `shell=False`; report versions and errors without credentials.
- [ ] Generate a short synthetic MP4 in a directory containing spaces and Vietnamese characters; actually test VideoToolbox/NVENC when available and libx264 fallback, then decode output with ffprobe/FFmpeg.
- [ ] Run the tests again; save measurements for Mac and Windows separately. Mark unavailable Windows access as unverified, not passed.
- [ ] Once a repository exists, commit source/config/tests only: `feat: add media feasibility diagnostics`.

## Task 2: Real source intake and batch behavior

**Files:** Create `experiments/sources.py`, `tests/experiments/test_sources.py`; update the results ledger.

**Interfaces:** Consume workspace paths and tool report. Produce `SourceResult(input_ref: str, platform: str, source_id: str | None, local_path: Path | None, status: str, error_code: str | None)` and `download_batch(refs: list[str], workspace: Path) -> list[SourceResult]`.

- [ ] Write assertions that a supplied local file is not modified and that one failed input does not suppress the remaining batch results; use controlled fixtures for deterministic failure.
- [ ] Run `python -m pytest tests/experiments/test_sources.py -q`; confirm failure before implementation.
- [ ] Implement local import and source probes that call the standalone yt-dlp executable through argv, using its returned stable source identity for duplicate reporting. Keep source-specific failures separate and classify them as auth-required, extractor-failed, unavailable or rate-limited.
- [ ] Pass user-imported cookies.txt through a temporary owner-only file in a private credentials directory, deleted after each call; kill the probe mid-download and confirm the next start deletes the leftover file; confirm cookie values never appear in logs.
- [ ] Download a newer yt-dlp release from the official GitHub releases, verify its published SHA-256, smoke-test `--version`, switch to it, then roll back; record both outcomes.
- [ ] Run a live small batch containing one Bilibili URL, one Douyin URL and a duplicate, using user-selected accessible examples. Record versions, access/login requirements, elapsed time and ffprobe output. A failure is a documented adapter gap, not a reason to report success with local import alone.
- [ ] Test a roughly five-minute example where available. Do not claim 100-URL reliability from this experiment.
- [ ] Run the focused tests and commit `feat: add source intake feasibility harness` after passing.

## Task 3: Embedded subtitles, OCR and ASR

**Files:** Create `experiments/extract.py`, `tests/experiments/test_extract.py`; update the results ledger.

**Interfaces:** Consume local media and `Segment`/`ExtractionResult`. Produce `extract_subtitles(path: Path, mode: str, region: tuple[float, float, float, float] | None, workspace: Path) -> ExtractionResult`. Modes are `embedded`, `ocr`, `asr`, hybrid; normalized region values refer to the orientation-correct source display frame, before crop/mirror.

- [ ] Write assertions for consecutive OCR-frame deduplication without merging across a text-free gap, an invalid region, and an explicit no-audio/no-subtitle outcome.
- [ ] Run `python -m pytest tests/experiments/test_extract.py -q`; confirm failure before implementation.
- [ ] Implement embedded text-track extraction, OpenCV/PaddleOCR region sampling, and faster-whisper ASR, retaining source text, timing and confidence metadata where exposed. Image subtitle streams require an explicit unsupported/OCR outcome rather than pretending they are text.
- [ ] Compare three short sample types: embedded text, burned-in Chinese subtitle, spoken Chinese without subtitles. Inspect transcript and timestamp quality manually; record model IDs, precision, memory and elapsed time.
- [ ] Run the same fixtures through every OCR candidate (RapidOCR, PaddleOCR) and ASR candidate (faster-whisper, SenseVoice/Paraformer, mlx-whisper on Mac). ASR candidates must output cue-level timestamps; record any extra VAD/alignment step they need. Select one OCR and one ASR backend from the gate results and packaging notes.
- [ ] Add labelled references for quantitative quality gates; missing references mean unverified quality. Test hybrid temporal matching, disagreement review, blank OCR intervals and no-audio unsupported outcomes.
- [ ] On Mac, benchmark faster-whisper CPU first. Evaluate whisper.cpp/MLX only if measured latency is unsuitable; do not assume CTranslate2 provides Metal acceleration. On Windows, test CUDA compatibility and record the actual runtime/driver prerequisites.
- [ ] Run tests and commit `feat: validate subtitle extraction paths` after passing.

## Task 3A: Source separation

**Files:** Create `experiments/separate.py`, `tests/experiments/test_separate.py`; update the results ledger.

**Interfaces:** Produce `separate(path: Path, backend: str, workspace: Path) -> dict` returning vocals/background paths, durations and backend metadata.

- [ ] Write assertions that stems match source duration and that a source without audio returns an explicit unsupported outcome.
- [ ] Run `python -m pytest tests/experiments/test_separate.py -q`; confirm failure before implementation.
- [ ] Implement Demucs (htdemucs) and audio-separator runs on two speech-over-music clips and the five-minute fixture.
- [ ] Measure runtime and memory on M1 (CPU and MPS where supported) and RTX 2060 (CUDA); listen to the background stems and record leakage and lost sound effects.
- [ ] Select one backend or record that separation is optional-only for phase 1; commit `feat: validate source separation` after passing.

## Task 4: Vietnamese translation, voice timing and final render

**Files:** Create `experiments/localize.py`, `tests/experiments/test_localize.py`; update the results ledger.

**Interfaces:** Consume `list[Segment]` and a user-configured provider. Produce `validate_translation(source: list[Segment], response: list[dict]) -> list[Segment]`, `fit_voice(audio_path: Path, segment: Segment, workspace: Path) -> dict`, and `render_sample(source_path: Path, segments: list[Segment], voice_paths: dict[str, Path], workspace: Path) -> Path`.

- [ ] Write assertions that duplicate/missing segment IDs fail validation, Vietnamese punctuation survives subtitle serialization, and audio beyond 1.2 times its slot produces an overflow warning instead of truncation. The 1.2 threshold is a proposed experiment value, not an agreed product limit.
- [ ] Run `python -m pytest tests/experiments/test_localize.py -q`; confirm failure before implementation.
- [ ] Implement one translation adapter and one official Vietnamese TTS adapter after provider/key/budget selection; pass credentials through OS keyring or the local process environment, never source control or logs. Fake adapters validate deterministic logic only; they do not establish speech quality.
- [ ] Compare at least two Vietnamese TTS providers on the same 30 cues before selecting one.
- [ ] Produce segment-level audio and an assembled track. Apply the fitting order from the full plan: pad short segments, speed up to 1.2, borrow silence before the next segment without overlapping its voice, then one shortened re-translation. Record the overflow rate after each step; retain and flag remaining overflow rather than dropping words or overlapping speech silently.
- [ ] Send translation requests with adjacent context, a glossary and a per-segment length budget; confirm the cache key changes when context or glossary changes.
- [ ] Simulate provider response loss and death after response-before-commit; verify outcome_unknown and that nothing is resent without an acknowledged retry. Verify a request over the spend cap is not sent.
- [ ] Render a real short sample with Vietnamese ASS subtitles, a fixed blur rectangle, a watermark and background-only music mode from the selected separation backend, then a roughly five-minute sample. Include a deterministic crop-to-9:16 preset. Keep the source unchanged and output to a new file. Test quoted/Unicode paths without shell interpolation.
- [ ] Measure wall time, output duration, audio alignment and observed API usage. Listen to the result and inspect Vietnamese font rendering, blur placement and watermark; do not mark these checks passed from an exit code alone.
- [ ] Test combined crop/mirror/mask/speed against labelled video and output-time SRT/VTT from an immutable snapshot.
- [ ] Run focused tests and commit `feat: validate Vietnamese localization and render` after passing.

## Task 5: Packaging probe and feasibility decision

**Files:** Create `experiments/package_probe/`; finish `docs/phase-1-feasibility-results.md`.

**Interfaces:** The minimal Tauri shell starts the packaged Python probe and displays its report. Implement only authenticated health, per-file Tauri asset-protocol access for proxy/voice seeking, and a JASSUB subtitle overlay. Implement the sidecar ticket Range/HEAD stream only if the asset protocol fails the seek test. The full project/editor/job API remains a production milestone.

- [ ] Bundle a small Python/FFmpeg probe twice on Mac ARM64 and Windows x64: once with PyInstaller, once with python-build-standalone plus a uv-managed, hash-pinned environment. Do not assume cross-compiling Python bundles from the other OS works. Record size, build reliability and clean-target launch, then choose one.
- [ ] On each actual target, launch without relying on a global Python/FFmpeg installation; play/seek a local proxy with audio through the asset protocol in WKWebView and WebView2, show a JASSUB-rendered subtitle and compare it with the FFmpeg burn-in frame, run the bundled short render and confirm that closing the probe stops its child process.
- [ ] Record the selected OCR, ASR and separation backends' compatibility with Python 3.12 and each target architecture before committing to a release bundle. If incompatible, document the smallest runtime/backend adjustment for design review; ONNX is not an automatic drop-in replacement.
- [ ] Record reproducible dependency/build versions, artifact sizes, model-download requirements, licenses/notices and CUDA prerequisites. Identify unsigned-build warnings separately from runtime failures.
- [ ] Finish the results ledger: observed evidence, failed checks, unverified target coverage and decisions for downloads, extraction, providers, encoding and packaging.
- [ ] Complete every measurable gate with actual results, selected dependency/model/provider versions and separate Mac/Windows coverage; failed or unrun gates cannot be passed.
- [ ] Commit `docs: record phase 1 feasibility evidence` once results accurately reflect observed coverage.

## Milestones after this plan

The detailed production tasks (Tasks 1–13, including Task 8A, the headless pipeline CLI) live in `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md`. In summary: desktop foundation with one application database; source tooling (managed yt-dlp, cookies); presets and auto-run chains to review; separation, extraction and localization with the backends selected here; render; a headless CLI vertical slice; then UI, editor, packaging and the measured 10-by-5-minute batch.

Phase 2 stays in `docs/phase-2-backlog.md`; this milestone does not implement server processing, Telegram or publishing.

## Self-review

This plan covers feasibility only; the roadmap above keeps the remaining phase-1 requirements visible without inventing production interfaces before the experiments. Shared types and extraction outcomes are defined in Task 1. The five review-focus conditions are assigned to concrete tasks. Access to Windows, representative videos and API provider credentials are external prerequisites; their absence must remain explicit in the evidence ledger. No performance, price or speech-quality result is assumed in advance.
