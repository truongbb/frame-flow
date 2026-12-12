# FrameFlow Phase 1 — M3 Media Probe, Separation and Extraction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn a downloaded source into timestamped Chinese segments (embedded text subtitles, OCR of burned-in subtitles, ASR of speech, or hybrid OCR+ASR) and optional vocals/background stems, with explicit `complete` / `no_content` / `unsupported` / `failed` outcomes, a re-extraction activation review that never overwrites edits, and an explicit model registry with a `model_install` job.

**Architecture:** Pure, testable cores (ffprobe parsing, cue normalization, OCR sample merging, ASR cue validation, hybrid matching) sit under `engine/frameflow/media/`. ML engines plug in behind three small protocols (`OcrBackend`, `AsrBackend`, `SeparationBackend`) loaded only from locally installed model directories; tests use deterministic fakes. Three job handlers (`extract`, `separate`, `model_install`) follow M2's Job handler contract: they do the work outside any write transaction, then promote in one transaction behind `check_attempt_fence`; a fenced result is kept only as a cache artifact. FFmpeg/ffprobe are subprocesses with argv arrays; OCR frames are decoded by FFmpeg (autorotate on), so OCR regions always live in the orientation-correct display frame.

**Tech Stack:** Python 3.12, FFmpeg/ffprobe, OpenCV (`opencv-python-headless`) + NumPy, httpx (model download), Pydantic v2, FastAPI, pytest. Backends selected by Task 0 (`docs/phase-1-feasibility-results.md`): one OCR (RapidOCR or PaddleOCR), one ASR (faster-whisper, SenseVoice/Paraformer via FunASR, or mlx-whisper), one separation (Demucs htdemucs or audio-separator). Default candidates named where an adapter must be written before Task 0 closes: RapidOCR, faster-whisper, Demucs htdemucs.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` (canonical contract — "Domain model and database contract", "Project filesystem contract", "Job state machine", "Preset auto-run chain", "API contract", "Contract amendments", "Job handler contract", "API route ownership", "Cross-milestone reconciliation" R1–R4, R7, R12, R13, R17, Task 5). M2 (`2026-12-11-phase-1-m2-sources.md`) owns `media/tools.py` (`FfmpegTools`, `resolve_ffmpeg_tools`), `media/probe.py` (`MediaProbe`, `parse_ffprobe_json`, `probe_media`), `jobs/handlers.py`, `jobs/subprocess_runner.py`, `tests/engine/jobs_fakes.py::FakeJobContext` and the `ffmpeg_tools` / `synthetic_media` fixtures and `requires_ffmpeg` marker; M3 consumes them and extends `media/probe.py` additively. Shared names come verbatim from `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` → "Shared interfaces for later milestones". Background: `docs/frame-flow-phase-1-design.md`; backend selection and gates: `docs/superpowers/plans/2026-12-11-phase-1-feasibility.md`.

**Milestone mapping:** full-plan Task 5 → M3 Tasks 1–10.

## Global Constraints

- Media positions and durations are integer milliseconds in source time. Lifecycle timestamps are UTC ISO-8601 strings ending in Z (M1 format `YYYY-MM-DDTHH:MM:SS.fffZ`).
- Mask/crop coordinates are normalized to the orientation-correct source display frame before crop/mirror; OCR always sees the untransformed source. Rectangles are (x, y, width, height), top-left origin, finite, positive area, inside the frame.
- All media paths are relative to a project root and normalized before filesystem access (`normalize_rel_path` / `resolve_project_path` / `resolve_existing_project_file`).
- Every artifact has a SHA-256 hash, producer step, producer configuration hash and creation time.
- A retry never overwrites an existing artifact; it creates a new attempt and promotes the successful artifact. Attempt outputs live under `P/work/<job-id>/attempt-<attempt-number>/` (`extraction.json`, `separation/vocals.wav`, `separation/background.wav`).
- Attempt fence: a result is promoted only if its JobAttempt is still the job's active attempt, the job is `running`, and its input hash still matches. Any other result is kept only as a cache artifact.
- Source files are immutable.
- ExtractionConfig: `sample_fps` default 2.0, valid range 0.5–5.0; `ocr_merge_gap_ms` default 750; an observed blank frame always breaks a segment; `region` required for `ocr` and `hybrid`.
- Segments: `0 <= start_ms < end_ms <= source duration`, no overlap in the single dialogue track.
- Re-extraction builds a new segment set and stops at `waiting_review` if existing edits exist; it never silently overwrites edited text. Old sets and voice artifacts remain available to pinned render snapshots.
- Hybrid keeps ASR timing and canonical text; OCR candidates are associated by greatest temporal overlap (ties use the earlier OCR interval); disagreements require review; no silent substitution or duplicate speech; no-audio hybrid returns `unsupported` with a suggestion to use OCR.
- The selected ASR backend must produce usable cue-level timestamps, not only accurate text.
- No implicit model installation on extraction; models install only through an explicit `model_install` job.
- No filesystem copy/hash, network call or subprocess inside a write transaction (M1 rule).
- Subprocesses use argv arrays with `shell=False`, through `JobContext.run_subprocess` inside handlers.
- Local check commands never download model weights; pytest blocks non-loopback network.

## Review Focus

1. **A re-extraction finishing while the user has edits** (or a chained re-run) must not replace the active set: the job stops in `waiting_review` with `EXTRACTION_REPLACEMENT_PENDING`, the old set stays active and the editor revision is unchanged. Pinned by `test_reextraction_with_user_edits_waits_for_review_and_keeps_active_set` (Task 8).
2. **A late result from a cancelled/superseded extract attempt** must not insert active segments, change `active_extraction_id` or overwrite the shared Extraction row; it is registered as a cache artifact only. Pinned by `test_late_extraction_result_from_cancelled_attempt_is_not_activated` (Task 8).
3. **A missing, partially downloaded or checksum-mismatched model**: extraction must fail with `MODEL_NOT_INSTALLED` without downloading anything, and a failed install must leave no half-installed model that later reads as installed. Pinned by `test_extract_with_uninstalled_model_fails_without_download` (Task 8) and `test_install_checksum_mismatch_leaves_no_installed_model` (Task 3).
4. **Rotated phone video**: the OCR region the user drew on the upright frame must crop the same pixels FFmpeg displays, not the coded (sideways) frame. Pinned by `test_ocr_region_on_rotated_source_uses_display_frame` (Task 6).
5. **Separation stems that drift from the source length** (backend resamples to 44.1 kHz or pads a chunk) must be normalized to the source sample rate and exact sample count, and a truncated stem must fail instead of being silently padded. Pinned by `test_separation_stems_match_source_sample_rate_and_count` and `test_truncated_stem_fails_separation_output_invalid` (Task 9).

---

## File Structure

Paths relative to `/Users/buibatruong/Documents/Projects/frame-flow`.

**New engine modules (`engine/frameflow/`)**
- `media/tools.py` (M2-owned; M3 adds only `require_ffmpeg`) and `media/probe.py` (M2-owned; M3 adds stream fields, `SubtitleStreamInfo`, `find_music_track`, `select_dialogue_stream`).
- `media/audio.py` — `RunFn`, WAV extraction/normalization helpers shared by ASR and separation.
- `media/models/__init__.py`, `media/models/catalog.py` (`ModelFile`, `ModelSpec`, `MODEL_CATALOG`), `media/models/registry.py` (`ModelRegistry`), `media/models/install.py` (`Downloader`, `HttpsDownloader`, `install_model`), `media/models/handler.py` (`ModelInstallHandler`).
- `media/extraction/__init__.py`
- `media/extraction/backends/__init__.py` — `OcrBackend`, `AsrBackend`, result types, `BackendRegistry`, `backend_availability`.
- `media/extraction/backends/<selected_ocr>.py`, `<selected_asr>.py` — the one Task-0-selected adapter per area (default candidates `rapidocr.py`, `faster_whisper.py`).
- `media/extraction/cues.py` — `Cue`, text normalization, `build_segments`, thresholds.
- `media/extraction/document.py` — `ExtractionDocument` (the `extraction.json` artifact).
- `media/extraction/modes.py` — `ModeEnv`, `ModeOutcome`.
- `media/extraction/embedded.py`, `ocr.py`, `asr.py`, `hybrid.py` — one mode each.
- `media/extraction/inputs.py` — ExtractJobInput and resolved-input envelope (created Task 5).
- `media/extraction/service.py` — enqueue/chain helpers, activation, interrupted recovery.
- `media/extraction/handler.py` — `ExtractHandler`.
- `media/separation/__init__.py`, `media/separation/backends.py` (`SeparationBackend`, adapter for the selected backend), `media/separation/service.py`, `media/separation/handler.py` (`SeparateHandler`).
- `media/setup.py` — `install_media_services(ctx)` startup hook.
- `db/repositories/job_inputs.py` — `set_job_input`, `get_job_input`.
- `db/migrations/0005_extraction_jobs.sql` (R13).

**Modified M1/M2 files (additive only)**
- `errors.py` (new codes/subclasses), `config.py` (`SidecarSettings.models_dir`), `media/tools.py`, `media/probe.py`, `domain/extraction.py` (`Extraction.job_id`), `db/repositories/extractions.py`, `db/repositories/segments.py`, `db/migrate.py` (`SCHEMA_VERSION`), `api/capabilities.py` (`ModelState` fields, `set_models_provider`), `api/routes/system.py` (live `models`), `api/routes/sources.py` (M3 routes plus the M2-owned `GET /sources/{source_id}` handler, two extra assignments), `api/schemas/sources.py` (M2's `SourceDetail`, two fields), `api/routes/tools.py`, `api/app.py` (append to `STARTUP_HOOKS`), `pyproject.toml` (extras).

**Tests (`tests/engine/`)**
- `media_fixtures.py` — `make_clip`, `plain_run` (uses M2's `ffmpeg_tools` fixture and `requires_ffmpeg` marker).
- `extraction_fixtures.py` — `FAKE_CATALOG`, `fake_registry` (ModelRegistry(..., db=app_db)), `make_install_ctx` (creates/enqueues/starts a fake model-install job), `install_fake_model` (uses a real fake install Job/Attempt and fenced activation), `FakeDownloader`, `FakeOcrBackend`, `FakeAsrBackend`, `FakeSeparationBackend`, `fake_backends`, `TripwireCancel`, `make_handler_ctx`, `apply_outcome_as_worker`, `downloaded_source`, `downloaded_source_without_config`, `source_with_edits_and_waiting_replacement`, `source_with_waiting_no_content`.
- `test_media_probe_ext.py` (M2 owns `test_media_probe.py`), `test_extraction_repo.py`, `test_models.py`, `test_api_models.py`, `test_extraction_backends.py`, `test_extraction_embedded.py`, `test_extraction_ocr.py`, `test_extraction_asr.py`, `test_extract_handler.py`, `test_separation.py`, `test_api_extraction.py`.

---

## Additions to shared contract

These are additive; no M1 name or signature changes.

**ErrorCode additions** (`frameflow/errors.py`, each with a `FrameFlowError` subclass of the same CamelCase name):

| Code | HTTP | Use |
|---|---|---|
| `MODEL_NOT_INSTALLED` | 409 | extract/separate with a model not installed; `details={"model_id", "status"}` |
| `MODEL_DOWNLOAD_FAILED` | 502, retryable | model_install network/size/scheme failure |
| `MODEL_CHECKSUM_MISMATCH` | 502 | downloaded file hash ≠ catalog |
| `BACKEND_UNAVAILABLE` | 503 | backend library missing or failed to initialise |
| `FFMPEG_UNAVAILABLE` | 503 | ffmpeg/ffprobe not found (owned by M3 per R12; M5/M8 reuse) |
| `NO_AUDIO_STREAM` | 422 | ASR/hybrid `unsupported`; separation under `required` |
| `IMAGE_SUBTITLES_UNSUPPORTED` | 422 | embedded mode with only image subtitle streams (`unsupported`) |
| `ASR_TIMESTAMPS_INVALID` | 500 | backend violates the cue-timestamp contract |
| `EXTRACTION_NO_CONTENT` | — | job error code when an extract job ends `waiting_review` with `no_content` |
| `EXTRACTION_REPLACEMENT_PENDING` | — | job error code: new set awaits activation review |
| `EDITS_WOULD_BE_REPLACED` | 409 | activation without `replace_edited`; `details={"edited_segment_ids"}` |
| `SOURCE_NOT_READY` | 409 | source not `downloaded` / no `source_path` (owned by M3 per R12) |
| `SOURCE_HASH_MISMATCH` | 409 | extract request `source_hash` ≠ current source hash |
| `SEPARATION_OUTPUT_INVALID` | 500 | stem missing or shorter than 90 % of the source audio |
| `JOB_CANCELLED` | — | `Extraction.error_code` after its attempt was cancelled |

`MEDIA_PROBE_FAILED` (422, `MediaProbeFailed`) is M2's and is reused unchanged for corrupt media (R12). If M5 already defines `JOB_CANCELLED`, the earlier milestone's definition wins and the other reuses it.

**Settings (R2):** `SidecarSettings.models_dir: Path | None = None`; `__post_init__` sets it to `app_data_dir / "models"` when `None`, so consumers always read a `Path`; `from_env` reads `FRAMEFLOW_MODELS_DIR` (must be absolute, else `CONFIG_INVALID`). Model weights are stored only under `settings.models_dir` (M8 consumes it).

**Database (migration `0005_extraction_jobs.sql`, `SCHEMA_VERSION = 5`, R13):**
```sql
ALTER TABLE jobs ADD COLUMN input_json TEXT NULL CHECK (input_json IS NULL OR json_valid(input_json));
ALTER TABLE extractions ADD COLUMN job_id TEXT NULL REFERENCES jobs(id);
ALTER TABLE segments ADD COLUMN user_edited_at TEXT NULL;
UPDATE segments SET user_edited_at=updated_at WHERE review_status IN ('edited','approved') OR deleted_at IS NOT NULL;
CREATE TABLE model_activations (
    model_id TEXT PRIMARY KEY, version TEXT NOT NULL, generation_rel_path TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL, installed_at TEXT NOT NULL,
    activated_by_attempt_id TEXT NOT NULL REFERENCES job_attempts(id)
);
CREATE INDEX extractions_job_id ON extractions(job_id);
```
Jobs had no place for their frozen request; `input_json` holds it (read/written only through `job_inputs.py`, the `Job` model is unchanged). Per R3 this is the single job-input mechanism for every milestone (M4 localization inputs, M5 `{"snapshot_id", "purpose"}` for render/preview_render, M7 lookups). `extractions.job_id` links an Extraction to the job that produces it so activation can resolve that job's review.

**Model fields:** `Extraction.job_id: UUIDStr | None = None`; `Segment.user_edited_at: UtcTimestamp | None = None` (row mappers read the new columns). `user_edited_at` is sticky edit provenance, not a review status: M7 sets it on manual creation, text/timing/voice edits and tombstones; status overrides and M4 automated translation/TTS updates never clear it. Backfill protects pre-migration edited/approved/deleted rows. Approval itself remains protected by the query below.

**Repository additions:**
```python
# db/repositories/job_inputs.py
def set_job_input(tx: Transaction, job_id: str, value: Mapping[str, object]) -> None   # upsert: replaces any existing input; NotFound for unknown job
def get_job_input(conn: sqlite3.Connection, job_id: str) -> dict[str, object] | None
# db/repositories/extractions.py
def get_extraction_by_job(conn, job_id: str) -> Extraction | None
def list_extractions(conn, source_video_id: str) -> list[Extraction]          # newest first
def set_extraction_running(tx, extraction_id: str, *, model_name: str | None, model_version: str | None) -> Extraction
def fail_extraction(tx, extraction_id: str, *, error_code: str, only_if_running: bool = False) -> Extraction | None
def mark_interrupted_extractions(tx) -> list[str]                              # running -> failed/SIDECAR_INTERRUPTED
def get_pending_extraction(conn, source_video_id: str) -> Extraction | None
    # newest (created_at, id) extraction of the source with status IN ('complete','no_content'), id IS NOT the source's
    # active_extraction_id, job_id NOT NULL, and its job in state 'waiting_review' with error_code IN
    # ('EXTRACTION_REPLACEMENT_PENDING','EXTRACTION_NO_CONTENT'); one SELECT joining source_videos and jobs
# db/repositories/segments.py
def list_user_edited_segment_ids(conn, extraction_id: str) -> list[str]
    # segments with user_edited_at NOT NULL OR deleted_at NOT NULL OR review_status IN ('edited','approved'), by ordinal; status needs_review cannot erase manual provenance
```

**API capabilities:** `ModelState` (declared but unspecified in M1 `api/capabilities.py`) gets the fields below; `CapabilityProbes.set_models_provider(provider: Callable[[], list[ModelState]]) -> None`; `GET /capabilities` returns `provider()` live (not cached) when set, else `[]`.
```python
class ModelState(ApiModel):
    model_id: str; area: Literal["ocr", "asr", "separation"]; backend: str; version: str
    size_bytes: int; license: str; default: bool
    status: Literal["installed", "not_installed", "corrupt"]
    installed_at: UtcTimestamp | None; install_job_id: UUIDStr | None
```

**pyproject:** (`httpx` is already a base dependency from M2) extras `ocr = ["opencv-python-headless==<pin>", "numpy==<pin>", "<selected OCR package>==<pin>"]`, `asr = ["<selected ASR package>==<pin>"]`, `separation = ["<selected separation package>==<pin>"]` (pins from the Task 0 ledger); `dev` additionally gets `opencv-python-headless` and `numpy` so `make check` runs the OCR preprocessing tests.

**Source detail (M6 needs it):** M2's `SourceDetail` (`api/schemas/sources.py`, M2 Task 12) has no extension hook, so M3 adds two fields to it, both defaulting to `None` so every M2 construction and test stays valid:
```python
class SourceDetail(SourceSummaryModel):          # M2: jobs: list[Job]; M3 appends:
    extraction_config: ExtractionConfig | None = None    # current saved config (revision -> expected_revision for PUT)
    pending_extraction: Extraction | None = None         # get_pending_extraction(): what the UI may activate
```
M3 fills them in M2's `GET /sources/{source_id}` handler from `build_extraction_view(conn, source)` (Task 10), inside the handler's existing read connection. M2 needs no change; `SourceSummaryModel`/`SourcePage` (list endpoint) are untouched. M6 reads both fields from the regenerated `schema.d.ts` (R16).

**Startup hooks:** `media.setup.install_media_services` appended to `STARTUP_HOOKS` (before M5's `acquire_worker_and_recover_hook`). **Recovery hooks (R18):** `media.extraction.service.fail_interrupted_extractions(ctx: AppContext) -> None` registered in M2's `RECOVERY_HOOKS` by `install_media_services`.

---

## Task 1: Probe extensions, ffmpeg requirement and WAV helpers

Depends on M2 Task 3 (`media/tools.py`, `media/probe.py`, fixtures `ffmpeg_tools`, `synthetic_media`, marker `requires_ffmpeg`). M3 extends M2's dataclasses additively (new fields with defaults, new class) and never re-creates them (R1).

**Files:**
- Modify: `engine/frameflow/errors.py` (all codes in "Additions"; done once here), `engine/frameflow/media/tools.py` (add `require_ffmpeg`), `engine/frameflow/media/probe.py` (additive fields and functions)
- Create: `engine/frameflow/media/audio.py`, `tests/engine/media_fixtures.py`
- Test: `tests/engine/test_media_probe_ext.py`

**Interfaces:**
- Consumes (M2, verbatim): `FfmpegTools(ffmpeg: Path | None, ffprobe: Path | None)`, `resolve_ffmpeg_tools(settings: SidecarSettings) -> FfmpegTools`, `MediaProbe(format_names, duration_ms, video, audio, subtitle_stream_count)` with `display_width`/`display_height`, `VideoStreamInfo(index, codec_name, pix_fmt, width, height, rotation, frame_rate)`, `AudioStreamInfo(index, codec_name, sample_rate, channels)`, `parse_ffprobe_json(data) -> MediaProbe`, `probe_media(ffprobe: Path, path: Path, run) -> MediaProbe`, `MediaProbeFailed`; `run_cancellable_subprocess`, `CancelToken`.
- Produces:
```python
# media/tools.py (addition)
def require_ffmpeg(tools: FfmpegTools) -> tuple[Path, Path]          # (ffmpeg, ffprobe); FfmpegUnavailable (503) if either is None
# media/probe.py (additions; fields appended with defaults so M2's constructors keep working)
@dataclass(frozen=True)
class AudioStreamInfo:   # M2 fields, then:
    audio_index: int = 0; duration_ms: int | None = None; source_start_ms: int = 0; language: str | None = None
    title: str | None = None; is_default: bool = False
@dataclass(frozen=True)
class SubtitleStreamInfo: index: int; subtitle_index: int; codec_name: str; language: str | None; title: str | None
                          kind: Literal["text", "image", "unknown"]
@dataclass(frozen=True)
class MediaProbe:        # M2 fields, then:
    subtitle_streams: tuple[SubtitleStreamInfo, ...] = ()
def find_music_track(probe: MediaProbe) -> AudioStreamInfo | None
def select_dialogue_stream(probe: MediaProbe, *, exclude_audio_index: int | None = None) -> AudioStreamInfo | None
# media/audio.py
RunFn = Callable[..., subprocess.CompletedProcess[bytes]]            # ctx.run_subprocess in handlers
@dataclass(frozen=True)
class WavInfo: sample_rate: int; channels: int; frames: int
def wav_info(path: Path) -> WavInfo                                     # stdlib wave
def extract_wav(ffmpeg: Path, run: RunFn, src: Path, dest: Path, *, audio_index: int, sample_rate: int | None,
                channels: int | None, source_start_ms: int = 0, source_duration_ms: int | None = None) -> Path
    # source-aligned pcm_s16le: positive offsets padded; negative pre-roll trimmed, then exactly source_duration_ms when supplied
def normalize_wav(ffmpeg: Path, run: RunFn, src: Path, dest: Path, *, sample_rate: int, frames: int) -> WavInfo
```
- Tests also produce (`tests/engine/media_fixtures.py`): `plain_run(argv, **kw)` (wraps `run_cancellable_subprocess` with a fresh `CancelToken`) and `make_clip(tools: FfmpegTools, path, *, duration_s=2.0, width=320, height=180, audio: Literal["tone", "silence"] | None = "tone", rotate: int | None = None, srt: str | None = None, music_track: bool = False, sample_rate: int = 48000) -> Path` (lavfi `testsrc2`/`sine`/`anullsrc`; `srt` muxed as `mov_text`; `rotate` via input option `-display_rotation`, skipping when FFmpeg < 6.0; `music_track` adds a second audio stream titled `BGM`). FFmpeg-backed tests carry `@pytest.mark.requires_ffmpeg` and use M2's `ffmpeg_tools` fixture.

Decisions (tests do not determine them):
- The additive parse populates `audio_index` (ordinal among audio streams), stream `duration` → ms, `source_start_ms = round((stream.start_time - selected_video.start_time) * 1000)` (signed, fallback video/format start 0), `tags.language`, `tags.title` (else `tags.handler_name`), `disposition.default`, and `subtitle_streams`. M2's rules for duration, rotation and the video stream are unchanged.
- Subtitle kind: text = `subrip, ass, ssa, mov_text, webvtt, text`; image = `hdmv_pgs_subtitle, dvd_subtitle, dvb_subtitle, xsub`; else unknown (treated as unsupported).
- `find_music_track`: only when ≥ 2 audio streams; first stream whose `title` matches `(?i)music|bgm|instrumental|accompaniment|伴奏|背景音乐|配乐`. `select_dialogue_stream`: the default-disposition audio stream, else the first, skipping `exclude_audio_index`.
- `extract_wav` builds one audio filter string before the output path: positive offset -> `asetpts=PTS-STARTPTS,adelay=<offset ms>:all=1`; negative pre-roll -> `atrim=start=<abs(offset)/1000>,asetpts=PTS-STARTPTS`; zero -> `asetpts=PTS-STARTPTS`. If source_duration_ms is supplied, sample_rate is required and filters append `aresample=<sample_rate>,apad,atrim=end_sample=<round(source_duration_ms*sample_rate/1000)>`. Exact argv: `[ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", str(src), "-map", f"0:a:{audio_index}", "-vn", "-sn", "-map_metadata", "-1", "-af", filters, *(["-ar", str(sample_rate)] if sample_rate else []), *(["-ac", str(channels)] if channels else []), "-c:a", "pcm_s16le", "-y", str(dest)]`. Audio frame zero now equals displayed video source zero, so ASR cue times need no extra shift. A vocals stem produced by this separation contract is already source aligned (offset 0). `normalize_wav` uses `-af aresample=<sr>,apad,atrim=end_sample=<frames>` then checks `wav_info(dest).frames == frames`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_media_probe_ext.py
FFPROBE_TRACKS = {
  "streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "pix_fmt": "yuv420p",
     "avg_frame_rate": "30000/1001", "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]},
    {"index": 1, "codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2,
     "duration": "10.010000", "disposition": {"default": 1}, "tags": {"language": "chi"}},
    {"index": 2, "codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2,
     "disposition": {"default": 0}, "tags": {"title": "BGM"}},
    {"index": 3, "codec_type": "subtitle", "codec_name": "mov_text", "tags": {"language": "chi"}},
    {"index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"}],
  "format": {"duration": "10.010000", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"}}

def test_parse_ffprobe_adds_audio_stream_details():
    a = parse_ffprobe_json(FFPROBE_TRACKS).audio
    assert [(s.audio_index, s.duration_ms, s.language, s.title, s.is_default) for s in a] == \
           [(0, 10010, "chi", None, True), (1, None, None, "BGM", False)]

def test_parse_ffprobe_classifies_subtitle_streams():
    p = parse_ffprobe_json(FFPROBE_TRACKS)
    assert [(s.subtitle_index, s.codec_name, s.kind) for s in p.subtitle_streams] == \
           [(0, "mov_text", "text"), (1, "hdmv_pgs_subtitle", "image")]
    assert p.subtitle_stream_count == 2 and (p.display_width, p.display_height) == (1080, 1920)

def test_find_music_track_requires_second_titled_audio_stream():
    p = parse_ffprobe_json(FFPROBE_TRACKS)
    assert find_music_track(p).audio_index == 1
    assert select_dialogue_stream(p, exclude_audio_index=1).audio_index == 0
    single = parse_ffprobe_json({**FFPROBE_TRACKS, "streams": FFPROBE_TRACKS["streams"][:2]})
    assert find_music_track(single) is None

@pytest.mark.requires_ffmpeg
def test_probe_real_clip_in_unicode_quoted_path(ffmpeg_tools, project_root):
    clip = make_clip(ffmpeg_tools, project_root / "sources" / "bản gốc 'x'.mp4", duration_s=2.0)
    p = probe_media(ffmpeg_tools.ffprobe, clip, run=plain_run)
    assert abs(p.duration_ms - 2000) <= 50 and len(p.audio) == 1 and p.audio[0].sample_rate == 48000
    assert (p.display_width, p.display_height) == (320, 180)

@pytest.mark.requires_ffmpeg
def test_probe_rotated_clip_swaps_display_dimensions(ffmpeg_tools, tmp_path):
    p = probe_media(ffmpeg_tools.ffprobe, make_clip(ffmpeg_tools, tmp_path / "r.mp4", rotate=90), run=plain_run)
    assert (p.video.rotation, p.display_width, p.display_height) == (90, 180, 320)

def test_require_ffmpeg_raises_ffmpeg_unavailable():
    with pytest.raises(FfmpegUnavailable) as e: require_ffmpeg(FfmpegTools(ffmpeg=None, ffprobe=Path("/x/ffprobe")))
    assert e.value.code == ErrorCode.FFMPEG_UNAVAILABLE and e.value.status_code == 503

@pytest.mark.requires_ffmpeg
def test_normalize_wav_sets_exact_rate_and_frames(ffmpeg_tools, tmp_path):
    src = extract_wav(ffmpeg_tools.ffmpeg, plain_run, make_clip(ffmpeg_tools, tmp_path / "a.mp4", duration_s=1.0),
                      tmp_path / "a.wav", audio_index=0, sample_rate=44100, channels=2)
    info = normalize_wav(ffmpeg_tools.ffmpeg, plain_run, src, tmp_path / "n.wav", sample_rate=48000, frames=48123)
    assert info == WavInfo(sample_rate=48000, channels=2, frames=48123)
```

(Corrupt-file probing is M2's `test_probe_media_on_corrupt_file_raises`; M3 does not duplicate it.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_media_probe_ext.py -v`
Expected: FAIL — `ImportError: cannot import name 'find_music_track'` / `'require_ffmpeg'`, `ModuleNotFoundError: frameflow.media.audio`.

- [ ] **Step 3: Implement** the `errors.py` additions, `require_ffmpeg`, the probe additions, `media/audio.py` and `tests/engine/media_fixtures.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_media_probe_ext.py tests/engine/test_media_probe.py -v`
Expected: all passed (FFmpeg-backed tests SKIPPED only without FFmpeg; the rotated test SKIPPED on FFmpeg < 6.0); M2's probe tests still pass.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/errors.py engine/frameflow/media tests/engine/media_fixtures.py tests/engine/test_media_probe_ext.py
git commit -m "feat(media): extend ffprobe parsing with audio/subtitle details and add WAV helpers"
```

---

## Task 2: Job inputs, extraction links and edited-segment query

**Files:**
- Create: `engine/frameflow/db/migrations/0005_extraction_jobs.sql`, `engine/frameflow/db/repositories/job_inputs.py`
- Modify: `db/migrate.py` (`SCHEMA_VERSION = 5`; M2's `0004` precedes it), `domain/extraction.py` (`job_id`), `db/rows.py`, `db/repositories/extractions.py`, `db/repositories/segments.py`
- Test: `tests/engine/test_extraction_repo.py`

**Interfaces:**
- Consumes: `Transaction`, `insert_extraction`, `insert_segments`, `tombstone_segments`, `update_segment`, M1 fixtures `make_job`, `make_source_video`, `source_with_active_set`.
- Produces: the repository additions in "Additions to shared contract".

- [ ] **Step 1: Write the failing tests**

```python
def test_job_input_round_trip_and_upsert(app_db, make_job):
    job = make_job()
    with app_db.transaction() as tx: set_job_input(tx, job.id, {"model_id": "m", "n": 1})
    assert get_job_input(app_db.connection(), job.id) == {"model_id": "m", "n": 1}
    with app_db.transaction() as tx: set_job_input(tx, job.id, {"snapshot_id": "s"})     # upsert replaces
    assert get_job_input(app_db.connection(), job.id) == {"snapshot_id": "s"}
    assert get_job_input(app_db.connection(), make_job().id) is None
    with pytest.raises(NotFound), app_db.transaction() as tx: set_job_input(tx, new_id(), {})

def test_extraction_job_link_round_trip(app_db, make_source_video, make_job): ...
    # insert_extraction(Extraction(..., job_id=J, status="queued")) -> get_extraction_by_job(conn, J).id == ext.id

def test_set_running_and_mark_interrupted(app_db, ...): ...
    # running row -> mark_interrupted_extractions == [id], status failed, error_code "SIDECAR_INTERRUPTED"; complete row untouched

def test_fail_extraction_only_if_running(app_db, ...): ...   # complete row + only_if_running=True -> None, unchanged

def test_get_pending_extraction_selects_newest_waiting_review(app_db, source_with_active_set, make_job):
    # None when the source has only its active extraction
    # complete extraction whose job is waiting_review/EXTRACTION_REPLACEMENT_PENDING -> returned
    # a newer no_content extraction with job waiting_review/EXTRACTION_NO_CONTENT -> the newer one is returned
    # unsupported extraction with job waiting_review/IMAGE_SUBTITLES_UNSUPPORTED -> never returned
    # job moved to cancelled or completed -> None; extraction equal to active_extraction_id -> never returned

def test_list_user_edited_segment_ids(app_db, source_with_active_set):
    src, seg = source_with_active_set
    conn = app_db.connection()
    assert list_user_edited_segment_ids(conn, src.active_extraction_id) == []
    # untouched automatic needs_review -> []; edited/approved/tombstoned -> protected.
    # manually edited then TTS_OVERFLOW changes review_status=needs_review -> still [seg.id]; sticky provenance survives.
    # M7 manual text edit with explicit review_status=untouched is still protected.

def test_historical_v5_migration_uses_explicit_target(tmp_path):
    db = Database(tmp_path/"v5.db"); assert migrate(db,target=5) == 5
    assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 5

def test_migration_adds_columns_and_bumps_schema_version(app_db):
    conn = app_db.connection()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert "input_json" in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert "job_id" in {r[1] for r in conn.execute("PRAGMA table_info(extractions)")}
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extraction_repo.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.db.repositories.job_inputs`.

- [ ] **Step 3: Implement** the migration, model field and repository functions. Update every M1/M2 test that hard-codes a schema version (`test_api_system.py`, `test_sidecar_process.py`) to compare with `SCHEMA_VERSION` instead.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extraction_repo.py tests/engine/test_db_migrations.py tests/engine/test_api_system.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db engine/frameflow/domain/extraction.py tests/engine
git commit -m "feat(db): add job inputs, extraction job links and edited-segment query"
```

---

## Task 3: Model registry, explicit install job and model routes

**Files:**
- Create: `media/models/__init__.py`, `catalog.py`, `registry.py`, `install.py`, `handler.py`
- Modify: `api/capabilities.py`, `api/routes/system.py`, `api/routes/tools.py`
- Modify: `engine/frameflow/config.py` (`SidecarSettings.models_dir`, `FRAMEFLOW_MODELS_DIR`)
- Create: `tests/engine/extraction_fixtures.py` (model parts: `FAKE_CATALOG`, `fake_registry` (ModelRegistry(..., db=app_db)), `make_install_ctx` (creates/enqueues/starts a fake model-install job), `install_fake_model` (uses a real fake install Job/Attempt and fenced activation), `FakeDownloader`, `TripwireCancel`, `make_handler_ctx`)
- Test: `tests/engine/test_models.py`, `tests/engine/test_api_models.py`

**Interfaces:**
- Consumes: M2 `CancelToken`, `JobCancelled`, `HandlerOutcome`, `JobContext`, `tests/engine/jobs_fakes.py::FakeJobContext.start(db, job_id, *, app_data_dir)` (R4: `project_root` is the app-data dir for project-less jobs, `app_data_dir` exposed); M1 `create_job`, `enqueue_job`, `list_jobs`, `ContextDep`, `ERROR_RESPONSES`.
- Produces:
```python
# catalog.py
@dataclass(frozen=True)
class ModelFile: rel_path: str; url: str; sha256: str; size_bytes: int
@dataclass(frozen=True)
class ModelSpec: model_id: str; area: Literal["ocr", "asr", "separation"]; backend: str; version: str
                 files: tuple[ModelFile, ...]; license: str; default: bool
    @property
    def size_bytes(self) -> int: ...
MODEL_CATALOG: tuple[ModelSpec, ...]          # filled from the Task 0 ledger: exact URLs, sizes, SHA-256, licenses
# registry.py
class ModelRegistry:
    def __init__(self, models_dir: Path, catalog: Sequence[ModelSpec], *, db: Database) -> None: ...
    models_dir: Path; db: Database
    def get_spec(self, model_id: str) -> ModelSpec                          # NotFound
    def default_model_id(self, area: str) -> str | None
    def state(self, model_id: str) -> ModelState                            # install_job_id=None
    def list_states(self) -> list[ModelState]
    def require_installed(self, model_id: str) -> Path                       # ModelNotInstalled; returns immutable active generation dir
    def pin(self, model_id: str) -> PinnedModel                             # validates immutable generation; hashes outside write tx
    def require_pinned(self, model: PinnedModel) -> Path                     # validates exact pinned generation, not current catalog/pointer
class PinnedModel(DomainModel):
    model_id: str; backend: str; version: str; generation_rel_path: RelPath
    manifest_sha256: Sha256Hex; weight_hashes: dict[str, Sha256Hex]
# install.py
class Downloader(Protocol):
    def fetch(self, url: str, dest: Path, *, expected_size: int, cancel: CancelToken,
              progress: Callable[[int], None]) -> None: ...
class HttpsDownloader:
    def __init__(self, client: httpx.Client | None = None) -> None: ...
@dataclass(frozen=True)
class PreparedModelInstall:
    model_id: str; version: str; generation_rel_path: str; manifest_sha256: str; installed_at: str
def prepare_model_install(registry: ModelRegistry, model_id: str, *, downloader: Downloader, staging_dir: Path,
                          cancel: CancelToken, progress: Callable[[float], None]) -> PreparedModelInstall
def activate_model_install(tx: Transaction, prepared: PreparedModelInstall, *, job_id: str,
                           attempt_id: str, input_snapshot_hash: str) -> None
    # SQL-only: check_attempt_fence, then upsert model_activations; no filesystem I/O
def install_model(registry: ModelRegistry, model_id: str, *, ctx: JobContext, downloader: Downloader,
                  staging_dir: Path, cancel: CancelToken, progress: Callable[[float], None]) -> ModelState
# handler.py
class ModelInstallHandler:            # JobHandler for JobKind.model_install
    def __init__(self, registry: ModelRegistry, downloader: Downloader) -> None: ...
    def __call__(self, ctx: JobContext) -> HandlerOutcome: ...
def enqueue_model_install(tx: Transaction, model_id: str) -> Job             # returns existing queued/running install job if any
# api/routes/tools.py
def get_model_registry(ctx: ContextDep) -> ModelRegistry                     # FastAPI dependency (overridable in tests)
class ModelsResponse(ApiModel): models: list[ModelState]
class ModelInstallResponse(ApiModel): model_id: str; status: Literal["installed", "installing"]; job_id: UUIDStr | None
# GET /models -> 200 ModelsResponse
# POST /models/{model_id}/install -> 200 (already installed, job_id None) | 202 (job queued or already queued) | 404
```

Decisions:
- Layout: immutable `<models_dir>/<model_id>/generations/<uuid>/<rel_path…>` and `.installed.json` `{model_id, version, files:[{rel_path, sha256, size_bytes}], installed_at}`. The SQL `model_activations` row is the sole active-generation pointer. `state()` reads it, then checks the referenced manifest/files outside a write transaction: no pointer → not_installed; incompatible version/missing file/wrong size → corrupt; else installed. `require_pinned` reads the pinned generation even if a newer catalog/installation is active.
- `prepare_model_install`: download into same-volume `staging_dir/<model_id>/`, verify sizes/SHA-256 and write+fsync manifest last; cancellation check before moving into a **new, never-reused** generation directory. No existing generation is renamed/deleted. Progress = bytes done/spec.size_bytes. Return PreparedModelInstall with precomputed manifest hash.
- `install_model` wrapper: first reuse an already-active generation whose activation row identifies this attempt/job and expected manifest (crash after activation is idempotent); prepare outside any DB transaction; `cancel.raise_if_cancelled()`; in `ctx.db.transaction()` call activate_model_install with ctx job/attempt/hash; that helper checks the attempt fence immediately before the SQL pointer upsert. Cancellation accepted before commit clears the active attempt first and blocks activation; after commit the install was already promoted. It returns registry.state after commit. A rejected fence leaves only an inactive generation, never changes the pointer.
- Crash recovery: before pointer commit the previous pointer/generation remains usable; after commit the new complete generation is usable. A crash never creates a missing live directory. Recovery under the worker lock may remove abandoned `.staging` directories, but immutable generations remain while any model pin may reference them; no eager deletion. Test injected crashes after generation preparation, before pointer commit and after commit. No model filesystem I/O occurs inside a write transaction.
- `HttpsDownloader`: only `https://` URLs (redirects followed only to `https://`); 30 s connect/read timeouts; 1 MiB chunks; `cancel.raise_if_cancelled()` per chunk; more bytes than `expected_size` or a non-2xx status → `ModelDownloadFailed`; network errors → `ModelDownloadFailed` (retryable). It is the only network code in M3 and is never called outside the `model_install` handler.
- `ModelInstallHandler` reads `{"model_id"}` from `get_job_input` and returns `HandlerOutcome("completed")`. Per R4 its `ctx.project_root == ctx.app_data_dir` and `ctx.work_dir = ctx.app_data_dir / attempt.work_path`; it writes no weights there; only the standard job metadata may live there. It stages under `registry.models_dir / ".staging" / <job_id> / attempt-<n>` because the immutable-generation preparation rename must stay on the volume of `settings.models_dir` (which `FRAMEFLOW_MODELS_DIR` may place outside app-data); model files are never written anywhere but `settings.models_dir`. Job `output_artifact_id` stays `None` (Artifacts require a project).
- `enqueue_model_install`: `create_job(kind=model_install, project_id=None, source_video_id=None, input_snapshot_hash=sha256_json({"model_id", "version"}))`, `set_job_input`, `enqueue_job`; returns an existing `queued`/`running` model_install job with the same input instead of creating another.
- Routes need no `X-FrameFlow-Project` header. `ModelState.install_job_id` is filled by the route from that active job.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_models.py
def test_settings_models_dir_default_and_env(app_data_dir, monkeypatch, tmp_path):
    assert SidecarSettings(app_data_dir=app_data_dir, api_token="t" * 43, allowed_origins=()).models_dir == app_data_dir / "models"
    monkeypatch.setenv("FRAMEFLOW_MODELS_DIR", str(tmp_path / "m")); # plus the required FRAMEFLOW_* env
    assert SidecarSettings.from_env().models_dir == tmp_path / "m"      # relative value -> ConfigInvalid

def test_list_states_reports_not_installed_installed_and_corrupt(fake_registry):
    install_fake_model(fake_registry, "fake-asr-1")
    install_fake_model(fake_registry, "fake-ocr-1"); (fake_registry.require_installed("fake-ocr-1") / "model.onnx").unlink()
    states = {s.model_id: s.status for s in fake_registry.list_states()}
    assert states == {"fake-asr-1": "installed", "fake-ocr-1": "corrupt", "fake-sep-1": "not_installed"}

def test_install_downloads_verifies_and_writes_manifest_last(fake_registry, tmp_path):
    seen = []
    # make_install_ctx creates/enqueues/starts a project-less model_install job using the same app_db as registry.db.
    state = install_model(fake_registry, "fake-asr-1", ctx=make_install_ctx(fake_registry.db, "fake-asr-1"), downloader=FakeDownloader.for_catalog(FAKE_CATALOG),
                          staging_dir=tmp_path / "stg", cancel=CancelToken(), progress=seen.append)
    assert state.status == "installed" and seen[-1] == 1.0
    assert (fake_registry.require_installed("fake-asr-1") / ".installed.json").is_file()
    assert not (tmp_path / "stg" / "fake-asr-1").exists()

def test_install_checksum_mismatch_leaves_no_installed_model(fake_registry, tmp_path):
    dl = FakeDownloader.for_catalog(FAKE_CATALOG, corrupt={"fake-asr-1"})
    with pytest.raises(ModelChecksumMismatch):
        install_model(fake_registry, "fake-asr-1", ctx=make_install_ctx(fake_registry.db, "fake-asr-1"), downloader=dl, staging_dir=tmp_path / "stg",
                      cancel=CancelToken(), progress=lambda f: None)
    assert fake_registry.state("fake-asr-1").status == "not_installed"
    assert sorted(p.name for p in fake_registry.models_dir.iterdir() if not p.name.startswith(".")) == []
    assert not (tmp_path / "stg" / "fake-asr-1").exists()

def test_cancel_after_checksum_before_activation_cannot_change_model_pointer(...): ...
    # clear active attempt at barrier -> AttemptFenceRejected, old pointer and old files unchanged
def test_model_install_crash_before_or_after_activation_never_removes_usable_generation(...): ...
    # injected crash at preparation/commit boundaries; fresh registry resolves old or new complete generation
def test_install_cancel_keeps_previous_install(fake_registry, tmp_path): ...   # installed v1, cancelled reinstall -> still installed, same manifest
def test_reinstall_over_corrupt_install_replaces_it(fake_registry, tmp_path): ...
def test_require_installed_reports_status(fake_registry):
    with pytest.raises(ModelNotInstalled) as e: fake_registry.require_installed("fake-asr-1")
    assert e.value.details == {"model_id": "fake-asr-1", "status": "not_installed"}
def test_https_downloader_rejects_http_redirect_and_oversize(tmp_path): ...  # httpx.MockTransport; http:// URL, redirect to http://, body > expected_size -> ModelDownloadFailed
def test_model_install_handler_completes_project_less_job(app_db, fake_registry, tmp_path):
    with app_db.transaction() as tx: job = enqueue_model_install(tx, "fake-sep-1")
    ctx = make_handler_ctx(app_db, job)                     # FakeJobContext.start(...); project-less
    assert ctx.project_root == ctx.app_data_dir
    out = ModelInstallHandler(fake_registry, FakeDownloader.for_catalog(FAKE_CATALOG))(ctx)
    assert out == HandlerOutcome(state="completed") and fake_registry.state("fake-sep-1").status == "installed"
def test_enqueue_model_install_is_idempotent_while_active(app_db): ...
```

```python
# tests/engine/test_api_models.py  (app.dependency_overrides[get_model_registry] = lambda: fake_registry)
def test_get_models_lists_catalog_with_status_and_default(api_client, fake_registry): ...
def test_install_unknown_model_404(api_client, fake_registry): ...               # code NOT_FOUND
def test_install_creates_project_less_job_and_is_idempotent(api_client, app_db, fake_registry):
    r1 = api_client.post("/models/fake-asr-1/install"); r2 = api_client.post("/models/fake-asr-1/install")
    assert r1.status_code == r2.status_code == 202 and r1.json()["job_id"] == r2.json()["job_id"]
    job = get_job(app_db.connection(), r1.json()["job_id"])
    assert (job.kind, job.project_id, job.source_video_id, job.state) == ("model_install", None, None, "queued")
def test_install_already_installed_returns_200_without_job(api_client, fake_registry): ...
def test_get_models_shows_install_job_id_while_queued(api_client, fake_registry): ...
def test_capabilities_lists_live_model_states(app_context, sidecar_settings, fake_registry): ...
    # app_context.probes.set_models_provider(fake_registry.list_states) before create_app; install after start -> next GET shows "installed"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_models.py tests/engine/test_api_models.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.models`.

- [ ] **Step 3: Implement** the modules, `ModelState` fields, `set_models_provider`, live `models` in `/capabilities`, and the two routes in `api/routes/tools.py` (M2 owns the `/tools*` routes in the same module; add only these two functions). `make_handler_ctx(db, job, *, cancel=None) -> FakeJobContext` enqueues a `created` job, then calls M2's `FakeJobContext.start(db, job.id, app_data_dir=<app_data_dir fixture>)` (which runs `start_attempt` and, per R4, sets `project_root` to the project root or, for project-less jobs, the app-data dir, plus `app_data_dir`), and replaces `ctx.cancel` when `cancel` is given. `TripwireCancel(after: int)` subclasses `CancelToken`, reports cancelled from the `after`-th `is_cancelled()` call on, and overrides `raise_if_cancelled` to raise `JobCancelled` accordingly.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_models.py tests/engine/test_api_models.py tests/engine/test_api_system.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/models engine/frameflow/api tests/engine/extraction_fixtures.py tests/engine/test_models.py tests/engine/test_api_models.py
git commit -m "feat(models): add model registry, verified install job and model routes"
```

---

## Task 4: Backend interfaces, loader and availability probes

**Files:**
- Create: `media/extraction/backends/__init__.py`, `media/extraction/backends/<selected_ocr>.py`, `media/extraction/backends/<selected_asr>.py`, `media/separation/__init__.py`, `media/separation/backends.py`
- Modify: `tests/engine/extraction_fixtures.py` (`FakeOcrBackend`, `FakeAsrBackend`, `FakeSeparationBackend`, `fake_backends`)
- Test: `tests/engine/test_extraction_backends.py`

**Interfaces:**
- Consumes: `ModelRegistry`, `ModelSpec`, `CancelToken`, M1 `BackendAvailability`.
- Produces:
```python
# media/extraction/backends/__init__.py
DevicePreference = Literal["auto", "cpu", "cuda", "mps"]
@dataclass(frozen=True)
class UsedModel: area: str; backend: str; model_id: str; version: str; device: str
@dataclass(frozen=True)
class OcrResult: text: str; confidence: float | None          # lines joined top-to-bottom with "\n"; "" = no text
class OcrBackend(Protocol):
    used: UsedModel
    def recognize(self, image: "np.ndarray") -> OcrResult: ...  # 2-D uint8 grayscale
@dataclass(frozen=True)
class AsrCue: start_ms: int; end_ms: int; text: str; confidence: float | None   # confidence normalized to 0..1
class AsrBackend(Protocol):
    used: UsedModel
    def transcribe(self, wav_16k_mono: Path, *, language: str, cancel: CancelToken,
                   progress: Callable[[float], None]) -> list[AsrCue]: ...
# media/separation/backends.py
@dataclass(frozen=True)
class SeparatedStems: vocals: Path; background: Path
class SeparationBackend(Protocol):
    used: UsedModel
    def separate(self, wav: Path, out_dir: Path, *, cancel: CancelToken,
                 progress: Callable[[float], None]) -> SeparatedStems: ...
# loader (media/extraction/backends/__init__.py)
BackendFactory = Callable[[ModelSpec, Path, DevicePreference], object]
class BackendRegistry:
    def register(self, area: Literal["ocr", "asr", "separation"], backend_id: str, factory: BackendFactory,
                 *, import_name: str) -> None: ...
    def load_ocr(self, spec: ModelSpec, model_dir: Path) -> OcrBackend: ...
    def load_asr(self, spec: ModelSpec, model_dir: Path, *, device: DevicePreference = "auto") -> tuple[AsrBackend, list[str]]
    def load_separation(self, spec: ModelSpec, model_dir: Path, *, device: DevicePreference = "auto") -> SeparationBackend
    def availability(self, area: str, models: ModelRegistry) -> BackendAvailability
def default_backend_registry() -> BackendRegistry       # registers only the Task-0-selected adapter per area
LANGUAGE = "zh"
```

Decisions:
- Unknown `(area, backend)` or a factory raising `ImportError`/initialisation error → `BackendUnavailable`. `load_asr` with `"auto"`/`"cuda"`: if the CUDA load raises, retry once on CPU and return the warning `"cuda_fallback_cpu"`.
- `availability`: library import spec missing → `unavailable` / `"not installed"`; importable but no installed model of that area → `unavailable` / `"model not installed"`; importable with an installed model → `unverified` (health never claims `available` for a model it has not loaded).
- Adapters receive only an absolute local `model_dir`; they set `HF_HUB_OFFLINE=1` and pass explicit file paths so no library can fetch weights. Default-candidate specifics: RapidOCR — explicit det/rec/cls model paths, lines sorted by box top y, confidence = mean line score; faster-whisper — `WhisperModel(str(model_dir), device=…, compute_type="float16" on cuda else "int8")`, `vad_filter=True`, confidence = `exp(avg_logprob)` clipped to 0..1, cancel checked per yielded segment; Demucs — `htdemucs`, `two_stems="vocals"`, chunked so `cancel` is checked between chunks. A different Task 0 selection replaces the adapter file only; the protocols do not change.
- Fakes: `FakeOcrBackend(results: Sequence[OcrResult])` returns results in call order and records each image shape; `FakeAsrBackend(cues: list[AsrCue])` records the input WAV path and checks `cancel` once; `FakeSeparationBackend(*, sample_rate=44100, extra_frames=0, truncate_to=None)` writes stems derived from the input; `fake_backends()` returns a `BackendRegistry` with backend ids `fake-ocr`, `fake-asr`, `fake-sep` matching `FAKE_CATALOG`.

- [ ] **Step 1: Write the failing tests**

```python
def test_registry_loads_backend_named_by_spec(fake_registry): ...           # load_ocr(spec fake-ocr-1) -> FakeOcrBackend, used.model_id
def test_unknown_backend_raises_backend_unavailable(): ...                 # code BACKEND_UNAVAILABLE
def test_availability_missing_library_is_unavailable(monkeypatch, fake_registry): ...   # find_spec -> None
def test_availability_without_installed_model_is_unavailable(fake_registry): ...       # detail "model not installed"
def test_availability_with_installed_model_is_unverified(fake_registry): ...
def test_asr_cuda_failure_falls_back_to_cpu_with_warning(fake_registry):
    reg = BackendRegistry(); calls = []
    def factory(spec, path, device):
        calls.append(device)
        if device != "cpu": raise RuntimeError("CUDA driver missing")
        return FakeAsrBackend([])
    reg.register("asr", "fake-asr", factory, import_name="json")
    _, warnings = reg.load_asr(fake_registry.get_spec("fake-asr-1"), Path("/m"), device="auto")
    assert calls == ["auto", "cpu"] and warnings == ["cuda_fallback_cpu"]

@pytest.mark.skipif(not os.environ.get("FRAMEFLOW_TEST_MODELS_DIR"), reason="opt-in: real installed models")
def test_selected_adapters_load_from_local_dir_only(): ...   # loads each MODEL_CATALOG default from that dir with sockets blocked
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extraction_backends.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** the protocols, `BackendRegistry`, the selected adapters (imports inside the factory so a missing extra never breaks import of `frameflow`) and the fakes.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extraction_backends.py -v`
Expected: all passed; the opt-in test SKIPPED unless `FRAMEFLOW_TEST_MODELS_DIR` is set.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/extraction/backends engine/frameflow/media/separation tests/engine/extraction_fixtures.py tests/engine/test_extraction_backends.py
git commit -m "feat(extraction): add OCR/ASR/separation backend protocols and loader"
```

---

## Task 5: Cues, segment building, extraction document and embedded subtitles

**Files:**
- Create: `media/extraction/cues.py`, `media/extraction/document.py`, `media/extraction/modes.py`, `media/extraction/embedded.py`
- Test: `tests/engine/test_extraction_embedded.py`

**Interfaces:**
- Consumes: `Segment`, `segment_content_hash`, `validate_active_segments`, `new_id`, `MediaProbe`, M2 `FfmpegTools`, `RunFn`.
- Produces:
```python
# cues.py
LOW_CONFIDENCE_THRESHOLD = 0.6
@dataclass(frozen=True)
class Cue: start_ms: int; end_ms: int; text: str; confidence: float | None = None; flags: tuple[str, ...] = ()
def normalize_for_compare(text: str) -> str            # NFKC, all whitespace removed
def clean_text(text: str) -> str                       # strip, collapse runs of blank lines, keep single "\n"
def clip_cues(cues: Sequence[Cue], duration_ms: int | None) -> list[Cue]
def build_segments(cues: Sequence[Cue], *, extraction_id: str, source_video_id: str, duration_ms: int | None,
                   now_iso: str) -> list[Segment]
def confidence_summary(cues: Sequence[Cue]) -> dict[str, object]
    # {"segment_count", "mean", "min", "low_confidence_count", "threshold": 0.6}; mean/min None when no confidences
# modes.py
@dataclass(frozen=True)
class ModeEnv: ffmpeg: Path; run: RunFn; source_path: Path; probe: MediaProbe; work_dir: Path
               input: "ExtractJobInput"; cancel: CancelToken; progress: Callable[[float, str], None]
               ocr: OcrBackend | None; asr: AsrBackend | None; asr_input_path: Path | None; asr_input: Literal["source", "vocals"] | None
@dataclass(frozen=True)
class HybridCandidate: asr_text: str; ocr_text: str | None; ocr_confidence: float | None; ocr_start_ms: int | None
                       ocr_end_ms: int | None; agrees: bool | None
@dataclass(frozen=True)
class ModeOutcome: status: Literal["complete", "no_content", "unsupported"]; cues: tuple[Cue, ...]
                   error_code: ErrorCode | None = None; warnings: tuple[str, ...] = ()
                   models: tuple[UsedModel, ...] = (); asr_input: str | None = None
                   candidates: tuple[HybridCandidate, ...] | None = None; unmatched_ocr: tuple[Cue, ...] = ()
# inputs.py — created in Task 5 before modes/tests need a runtime constructor
class ExtractJobInput(DomainModel):
    extraction_id: UUIDStr; source_video_id: UUIDStr; source_hash: Sha256Hex; config_revision: int
    mode: ExtractionModeField; region: NormalizedRect | None; sample_fps: float; ocr_merge_gap_ms: int
    asr_model_id: str | None; ocr_model_id: str | None
    source_artifact: PinnedArtifact
    asr_input_artifact: PinnedArtifact | None; asr_input_kind: Literal["source","vocals"] | None
    asr_audio_index: int | None; asr_source_start_ms: int = 0
    models: dict[str, PinnedModel]                 # keys asr/ocr when used; exact immutable generation + hashes
class ResolvedExtractInput(DomainModel):
    schema_version: Literal[1] = 1; resolved_input: ExtractJobInput; resolved_input_hash: Sha256Hex
    # validator: resolved_input_hash == sha256_json(resolved_input); no hash self-reference
# document.py
class ExtractionDocument(DomainModel):   # schema_version 1; written as work_dir/extraction.json
    schema_version: Literal[1]; extraction_id: UUIDStr; source_video_id: UUIDStr; source_hash: Sha256Hex
    mode: ExtractionModeField; config: dict[str, object]; models: list[dict[str, str]]; asr_input: str | None
    segments: list[dict[str, object]]   # {segment_id, ordinal, start_ms, end_ms, text, confidence, flags, candidate}
    unmatched_ocr: list[dict[str, object]]; warnings: list[str]; confidence_summary: dict[str, object]
def write_extraction_document(doc: ExtractionDocument, path: Path) -> str      # temp + fsync + rename; returns sha256
# embedded.py
def parse_srt(text: str) -> list[Cue]
def merge_overlapping_cues(cues: Sequence[Cue]) -> tuple[list[Cue], bool]      # (cues, merged_any)
def choose_subtitle_stream(probe: MediaProbe) -> SubtitleStreamInfo | None     # text streams only
def run_embedded(env: ModeEnv) -> ModeOutcome
```

Decisions:
- `build_segments`: `clip_cues` first (end clipped to duration; cues starting at/after duration dropped), then ordinals from 0, new IDs, `user_edited_at=None`, `translated_text=None`, `translation_status="pending"`, `voice_enabled=True`, `source_confidence=cue.confidence`; `review_status="needs_review"` when `cue.flags` is non-empty or `confidence < LOW_CONFIDENCE_THRESHOLD`, else `"untouched"`; `low_confidence` is appended to that cue's flags in the document; finally `validate_active_segments(segments, duration_ms)`.
- `parse_srt`: UTF-8 with or without BOM, CRLF, `HH:MM:SS,mmm`; strips `<…>` tags and `{\…}` override blocks; empty cues dropped; `confidence=None` (text from the file is exact).
- `run_embedded`: no subtitle streams → `no_content`, warning `"no_subtitle_stream"`; only image/unknown streams → `unsupported`, `IMAGE_SUBTITLES_UNSUPPORTED`, warning `"use_ocr_mode"`; otherwise prefer language in `{chi, zho, zh, cmn, chs, cht, yue}`, else the first text stream (warning `"multiple_subtitle_streams"` when > 1 text stream); FFmpeg `-map 0:s:<subtitle_index> -c:s srt <work_dir>/embedded.srt`; overlapping cues merged into their union with texts joined by `"\n"` (warning `"merged_overlapping_cues"`); zero cues after cleaning → `no_content`.

- [ ] **Step 1: Write the failing tests**

```python
def test_normalize_for_compare():
    assert normalize_for_compare(" 你好，\n 世界 ") == "你好,世界"

def test_build_segments_assigns_ordinals_hashes_and_review_flags():
    segs = build_segments([Cue(0, 1000, "你好", 0.9), Cue(1000, 2000, "世界", 0.4), Cue(2000, 2500, "嗯", None, ("hybrid_disagreement",))],
                          extraction_id=E, source_video_id=S, duration_ms=5000, now_iso=T)
    assert [s.ordinal for s in segs] == [0, 1, 2]
    assert [s.review_status for s in segs] == ["untouched", "needs_review", "needs_review"]
    assert all(s.translation_status == "pending" and s.voice_enabled and s.translated_text is None for s in segs)
    assert segs[0].content_hash == segment_content_hash("你好", None, 0, 1000, True)

def test_build_segments_clips_to_duration_and_drops_late_cues():
    segs = build_segments([Cue(0, 1000, "a"), Cue(4500, 6000, "b"), Cue(5000, 5500, "c")], extraction_id=E,
                          source_video_id=S, duration_ms=5000, now_iso=T)
    assert [(s.start_ms, s.end_ms) for s in segs] == [(0, 1000), (4500, 5000)]

def test_parse_srt_handles_bom_crlf_tags_and_multiline():
    srt = "﻿1\r\n00:00:01,000 --> 00:00:02,500\r\n<i>你好</i>\r\n{\\an8}世界\r\n\r\n"
    assert parse_srt(srt) == [Cue(1000, 2500, "你好\n世界")]

def test_merge_overlapping_cues_joins_text_in_start_order():
    cues, merged = merge_overlapping_cues([Cue(0, 2000, "甲"), Cue(1500, 3000, "乙"), Cue(3000, 4000, "丙")])
    assert merged and cues == [Cue(0, 3000, "甲\n乙"), Cue(3000, 4000, "丙")]

def test_choose_subtitle_stream_prefers_chinese_text(): ...
def test_embedded_image_only_subtitles_unsupported(tmp_path): ...       # ModeEnv with parsed probe (pgs only) -> unsupported, IMAGE_SUBTITLES_UNSUPPORTED, ("use_ocr_mode",)
def test_embedded_without_subtitle_stream_is_no_content(tmp_path): ...  # -> no_content, ("no_subtitle_stream",)

def test_embedded_text_track_extracted_end_to_end(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "e.mp4", duration_s=4.0,
                     srt="1\n00:00:00,500 --> 00:00:01,500\n你好\n\n2\n00:00:02,000 --> 00:00:03,000\n再见\n")
    out = run_embedded(mode_env(ffmpeg_tools, clip, tmp_path))
    assert out.status == "complete" and [(c.start_ms, c.end_ms, c.text) for c in out.cues] == [(500, 1500, "你好"), (2000, 3000, "再见")]

def test_extraction_document_written_atomically_and_hashed(tmp_path): ...  # returned sha == sha256_file; no *.tmp left
```

(`mode_env(tools: FfmpegTools, clip, work_dir, **overrides) -> ModeEnv` is a small helper in `extraction_fixtures.py` that probes the clip with `probe_media(tools.ffprobe, clip, run=plain_run)` and builds an `ExtractJobInput` with defaults. Every FFmpeg-backed test in Tasks 5–10 carries `@pytest.mark.requires_ffmpeg` and uses M2's `ffmpeg_tools` fixture.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extraction_embedded.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `inputs.py`, `cues.py`, `modes.py`, `document.py`, `embedded.py`. `inputs.py` is implemented now; modes.py and extraction_fixtures.py import ExtractJobInput from it at runtime. Fixture defaults include synthetic pinned source/model identities (no registry/network access); Task 8 adds service/handler integration, not the DTO constructor.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extraction_embedded.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/extraction tests/engine/extraction_fixtures.py tests/engine/test_extraction_embedded.py
git commit -m "feat(extraction): add cue normalization, segment building and embedded subtitles"
```

---

## Task 6: OCR region sampling and merging

**Files:**
- Create: `media/extraction/ocr.py`
- Test: `tests/engine/test_extraction_ocr.py`

**Interfaces:**
- Consumes: `NormalizedRect`, `ModeEnv`, `ModeOutcome`, `Cue`, `OcrBackend`, `OcrResult`.
- Produces:
```python
OCR_MIN_SAMPLE_CONFIDENCE = 0.5
OCR_MIN_HEIGHT_PX = 64
@dataclass(frozen=True)
class PixelRect: x: int; y: int; width: int; height: int
@dataclass(frozen=True)
class OcrSample: t_ms: int; kind: Literal["text", "blank", "unreadable"]; text: str; confidence: float | None
def region_to_pixels(region: NormalizedRect, frame_width: int, frame_height: int) -> PixelRect
def sample_time_ms(index: int, fps: float) -> int                       # round(index * 1000 / fps)
def classify_ocr_result(t_ms: int, result: OcrResult) -> OcrSample
def preprocess_frame(image: "np.ndarray") -> "np.ndarray"
def merge_ocr_samples(samples: Sequence[OcrSample], *, fps: float, merge_gap_ms: int,
                      duration_ms: int | None) -> list[Cue]
def run_ocr(env: ModeEnv) -> ModeOutcome
```

Decisions:
- `region_to_pixels`: left/top = `floor(x·W)`, `floor(y·H)`; right/bottom = `ceil((x+w)·W)`, `ceil((y+h)·H)`; intersect with the frame; width/height ≥ 1. W/H are M2's `probe.display_width` / `probe.display_height`.
- Frame decoding: FFmpeg with default autorotate, so the crop applies to the display frame: `[ffmpeg, -hide_banner, -nostdin, -v, error, -i, src, -map, f"0:{env.probe.video.index}", -an, -sn, -vf, f"fps={fps}:round=near,crop={w}:{h}:{x}:{y}", -start_number, 0, <work_dir>/ocr_frames/%06d.png]` via `env.run` (cancellable child process). Frame file n has timestamp `sample_time_ms(n, fps)`; frames at or past `duration_ms` are ignored.
- `preprocess_frame`: BGR → gray; upscale with `INTER_CUBIC` so height ≥ `OCR_MIN_HEIGHT_PX` (aspect kept); CLAHE `clipLimit=2.0, tileGridSize=(8, 8)`.
- `classify_ocr_result`: `normalize_for_compare(text) == ""` → `blank`; `confidence is not None and confidence < OCR_MIN_SAMPLE_CONFIDENCE` → `unreadable`; else `text` (text kept via `clean_text`).
- Merge algorithm (comparison uses `normalize_for_compare`; segment text is the first sample's cleaned text):

```
interval(i) = [t_i, t_{i+1}) where t_{i+1} = sample_time_ms(i+1, fps)
cur = None
for s in samples:
    blank      -> close(cur); cur = None
    unreadable -> skip (neither extends nor breaks)
    text       -> if cur and norm(s.text) == norm(cur.text) and s.t_ms - cur.end_ms <= merge_gap_ms:
                      cur.end_ms = next_t(s); cur.confidences.append(s.confidence)
                  else: close(cur); cur = Cue(start=s.t_ms, end=next_t(s), text=s.text)
close(cur)
close: end_ms = min(end_ms, duration_ms); drop if start_ms >= end_ms; confidence = mean of non-None confidences
```
- `run_ocr`: `cancel.raise_if_cancelled()` before each frame; `progress` per frame (fraction of frames); zero cues → `no_content` (warning `"no_text_found"`); `models=(ocr.used,)`. No video stream → `unsupported` with `MEDIA_PROBE_FAILED`.

- [ ] **Step 1: Write the failing tests**

```python
def test_region_to_pixels_rounds_outward_and_intersects():
    assert region_to_pixels(NormalizedRect(x=0.1, y=0.8, width=0.8, height=0.2), 1920, 1080) == PixelRect(192, 864, 1536, 216)
    assert region_to_pixels(NormalizedRect(x=0.333, y=0.5, width=0.334, height=0.5), 100, 100) == PixelRect(33, 50, 34, 50)

def test_sample_time_ms():
    assert [sample_time_ms(i, 3.0) for i in range(4)] == [0, 333, 667, 1000]

def S(t, text, conf=0.9):
    kind = "blank" if text == "" else ("unreadable" if text == "?" else "text")
    return OcrSample(t, kind, text, None if kind == "blank" else conf)

def test_merge_equal_text_across_adjacent_samples():
    cues = merge_ocr_samples([S(0, "你好", .9), S(500, "你好 ", .8), S(1000, "再见", .9)], fps=2.0, merge_gap_ms=750, duration_ms=10_000)
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 1000, "你好"), (1000, 1500, "再见")]
    assert cues[0].confidence == pytest.approx(0.85)

def test_blank_sample_always_breaks_segment():
    cues = merge_ocr_samples([S(0, "你好"), S(500, ""), S(1000, "你好")], fps=2.0, merge_gap_ms=750, duration_ms=10_000)
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 500), (1000, 1500)]

def test_unreadable_samples_bridged_within_merge_gap():
    cues = merge_ocr_samples([S(0, "你好"), S(500, "?", .2), S(1000, "你好")], fps=2.0, merge_gap_ms=750, duration_ms=10_000)
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 1500)]

def test_unreadable_run_longer_than_gap_splits():
    cues = merge_ocr_samples([S(0, "你好"), S(500, "?", .2), S(1000, "?", .2), S(1500, "你好")], fps=2.0, merge_gap_ms=750, duration_ms=10_000)
    assert [(c.start_ms, c.end_ms) for c in cues] == [(0, 500), (1500, 2000)]

def test_last_segment_clipped_to_duration(): ...      # S(4800,"x") fps 2, duration 5000 -> (4800, 5000)
def test_ocr_maps_selected_video_when_attached_cover_is_first(mode_env, synthetic_media): ...
    # Container has attached_pic at absolute index 0 and moving real video at index 1.
    # Probe selects index 1; assert -map 0:1, real-video display crop dimensions and changing decoded OCR frames.
    # Use requires_ffmpeg fixture plus FakeOcrBackend; no model download.

def test_preprocess_frame_gray_upscaled_contrast(): ...  # (20, 200, 3) low-contrast -> ndim 2, height 64, width 640, std grows

def test_ocr_mode_samples_region_of_real_clip(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "o.mp4", duration_s=2.0, width=320, height=180)
    fake = FakeOcrBackend([OcrResult("你好", .9)] * 2 + [OcrResult("", None)] + [OcrResult("再见", .9)])
    out = run_ocr(mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2.0, ocr=fake,
                           region=NormalizedRect(x=0.0, y=0.8, width=1.0, height=0.2)))
    assert len(fake.shapes) == 4 and fake.shapes[0] == (64, 320 * 64 // 36)   # 320x36 crop upscaled to height 64
    assert [(c.start_ms, c.end_ms, c.text) for c in out.cues] == [(0, 1000, "你好"), (1500, 2000, "再见")]

def test_ocr_region_on_rotated_source_uses_display_frame(ffmpeg_tools, tmp_path):
    clip = make_clip(ffmpeg_tools, tmp_path / "r.mp4", duration_s=1.0, width=320, height=180, rotate=90)  # display 180x320
    fake = FakeOcrBackend([OcrResult("", None)] * 2)
    run_ocr(mode_env(ffmpeg_tools, clip, tmp_path, mode="ocr", sample_fps=2.0, ocr=fake,
                     region=NormalizedRect(x=0.0, y=0.8, width=1.0, height=0.2)))
    assert fake.raw_shapes[0] == (64, 180)       # crop 180x64 of the upright frame, not 320x36

def test_ocr_cancel_stops_between_frames(ffmpeg_tools, tmp_path): ...   # TripwireCancel(after=2) -> JobCancelled; fake called < frame count
```

(`FakeOcrBackend.raw_shapes` records the shape before `preprocess_frame`; `shapes` after. `run_ocr` passes both through a recording hook only used by the fake: the handler calls `backend.recognize(preprocess_frame(raw))`, and the fake's `observe_raw(raw)` is invoked when present.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extraction_ocr.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `ocr.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extraction_ocr.py -v`
Expected: all passed (rotated test SKIPPED on FFmpeg < 6.0).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/extraction/ocr.py tests/engine/test_extraction_ocr.py tests/engine/extraction_fixtures.py
git commit -m "feat(extraction): add OCR region sampling, preprocessing and sample merging"
```

---

## Task 7: ASR mode and hybrid matching

**Files:**
- Create: `media/extraction/asr.py`, `media/extraction/hybrid.py`
- Test: `tests/engine/test_extraction_asr.py`

**Interfaces:**
- Consumes: `extract_wav`, `select_dialogue_stream`, `AsrBackend`, `AsrCue`, `run_ocr`, `ModeEnv`, `Cue`, `HybridCandidate`.
- Produces:
```python
ASR_SAMPLE_RATE = 16000
MAX_CUE_MS = 30_000
HYBRID_AGREEMENT_RATIO = 0.8
def validate_asr_cues(cues: Sequence[AsrCue], *, duration_ms: int | None) -> tuple[list[Cue], list[str]]
def prepare_asr_audio(env: ModeEnv) -> Path | None          # None when the source has no audio stream
def run_asr(env: ModeEnv) -> ModeOutcome
@dataclass(frozen=True)
class HybridMatch: cues: tuple[Cue, ...]; candidates: tuple[HybridCandidate, ...]; unmatched_ocr: tuple[Cue, ...]
def text_similarity(a: str, b: str) -> float                 # difflib ratio over normalize_for_compare
def match_hybrid(asr: Sequence[Cue], ocr: Sequence[Cue]) -> HybridMatch
def run_hybrid(env: ModeEnv) -> ModeOutcome
```

Decisions:
- `prepare_asr_audio`: when inp.asr_input_kind is vocals, convert the pinned env.asr_input_path with audio_index=0 and offset=0; else use the frozen original-source artifact, inp.asr_audio_index and inp.asr_source_start_ms (selected once during resolution, never re-select current streams) — both to `<work_dir>/asr_input.wav` mono 16 kHz `pcm_s16le` via `extract_wav`, passing the pinned dialogue stream source_start_ms and source duration; vocals stems use offset 0 because separation already aligned them. `ModeOutcome.asr_input` = `"vocals"` or `"source"`.
- `validate_asr_cues`: sort by start; any cue with negative start or `end_ms <= start_ms` → `AsrTimestampsInvalid` (contract violation, job fails); clip to duration; empty text after `clean_text` → dropped; overlap with the previous cue → start moved to the previous end, dropped if it becomes empty (warning `"dropped_overlapping_cue"`); cue longer than `MAX_CUE_MS` → flag `"long_cue"`.
- `run_asr`: no audio stream → `unsupported`, `NO_AUDIO_STREAM`; zero valid cues (e.g. silence) → `no_content`, warning `"no_speech_found"`; `models=(asr.used,)`; ASR load warnings (e.g. `"cuda_fallback_cpu"`) are passed in by the handler and appended.
- `match_hybrid`: for each ASR cue pick the OCR cue with the greatest overlap `> 0` (ties → earlier OCR start); `agrees = text_similarity ≥ HYBRID_AGREEMENT_RATIO`; disagreement adds flag `"hybrid_disagreement"`; ASR cue without an overlapping OCR cue → candidate with `ocr_text=None`, `agrees=None`, no flag. The output has exactly one cue per ASR cue with ASR text and timing. OCR cues overlapping no ASR cue go to `unmatched_ocr`.
- `run_hybrid`: no audio → `unsupported`, `NO_AUDIO_STREAM`, warning `"use_ocr_mode"` (OCR is not run); runs ASR then OCR sequentially; warnings `"hybrid_disagreement"` / `"unmatched_ocr_text"` when present; ASR producing no cues → `no_content` even if OCR found text (warning `"ocr_text_without_speech"`), OCR cues retained in `unmatched_ocr`.

- [ ] **Step 1: Write the failing tests**

```python
def test_validate_asr_cues_clamps_overlap_drops_empty_and_clips():
    cues, warnings = validate_asr_cues([AsrCue(0, 1200, "你好", .9), AsrCue(1000, 1100, "嗯", .9),
                                        AsrCue(1100, 2000, " ", .9), AsrCue(1200, 6000, "再见", .7)], duration_ms=5000)
    assert [(c.start_ms, c.end_ms, c.text) for c in cues] == [(0, 1200, "你好"), (1200, 5000, "再见")]
    assert "dropped_overlapping_cue" in warnings

def test_asr_cue_without_valid_timestamps_raises():
    with pytest.raises(AsrTimestampsInvalid): validate_asr_cues([AsrCue(1000, 1000, "x", None)], duration_ms=5000)

def test_long_cue_flagged_for_review(): ...          # 31_000 ms cue -> flags ("long_cue",)
def test_asr_preserves_audio_start_offset_in_source_time(...): ...
    # dialogue starts +2500ms vs video -> output WAV begins with 2.5s silence; cue remains at +2500ms; negative pre-roll trims
def test_asr_audio_is_mono_16k(ffmpeg_tools, tmp_path): ...    # wav_info(asr_input.wav) == (16000, 1, ~frames)
def test_asr_uses_vocals_input_when_given(ffmpeg_tools, tmp_path): ...   # asr_input_path set -> FakeAsrBackend saw asr_input.wav derived from it; outcome.asr_input == "vocals"
def test_asr_no_audio_stream_is_unsupported(ffmpeg_tools, tmp_path): ...  # make_clip(audio=None) -> unsupported, NO_AUDIO_STREAM
def test_silent_audio_with_no_cues_is_no_content(ffmpeg_tools, tmp_path): ...  # audio="silence", FakeAsrBackend([]) -> no_content

def test_hybrid_keeps_asr_text_and_flags_disagreement():
    asr = [Cue(0, 2000, "今天天气很好", .9), Cue(2000, 4000, "我们去公园", .9)]
    ocr = [Cue(0, 1900, "今天天气很好", .95), Cue(1900, 4100, "我们去商店", .9)]
    m = match_hybrid(asr, ocr)
    assert [(c.start_ms, c.end_ms, c.text) for c in m.cues] == [(0, 2000, "今天天气很好"), (2000, 4000, "我们去公园")]
    assert [c.flags for c in m.cues] == [(), ("hybrid_disagreement",)]
    assert (m.candidates[1].ocr_text, m.candidates[1].agrees) == ("我们去商店", False)

def test_hybrid_tie_prefers_earlier_ocr_interval():
    m = match_hybrid([Cue(1000, 2000, "甲", .9)], [Cue(500, 1500, "乙", .9), Cue(1500, 2500, "甲", .9)])
    assert m.candidates[0].ocr_text == "乙" and m.cues[0].flags == ("hybrid_disagreement",)

def test_hybrid_unmatched_ocr_is_retained_not_duplicated(): ...   # OCR cue in a speech gap -> unmatched_ocr, len(cues) == len(asr)
def test_hybrid_no_audio_is_unsupported_with_ocr_suggestion(ffmpeg_tools, tmp_path):
    out = run_hybrid(mode_env(ffmpeg_tools, make_clip(ffmpeg_tools, tmp_path / "v.mp4", audio=None), tmp_path,
                              mode="hybrid", ocr=FakeOcrBackend([]), asr=FakeAsrBackend([]),
                              region=NormalizedRect(x=0, y=0.8, width=1, height=0.2)))
    assert (out.status, out.error_code, out.warnings) == ("unsupported", ErrorCode.NO_AUDIO_STREAM, ("use_ocr_mode",))
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extraction_asr.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `asr.py` and `hybrid.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extraction_asr.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/extraction/asr.py engine/frameflow/media/extraction/hybrid.py tests/engine/test_extraction_asr.py
git commit -m "feat(extraction): add ASR cue validation and hybrid OCR+ASR matching"
```

---

## Task 8: Extract job handler, promotion and activation review

**Files:**
- Create: `media/extraction/service.py`, `media/extraction/handler.py`
- Test: `tests/engine/test_extract_handler.py`

**Interfaces:**
- Consumes: Tasks 1–7; M1 `create_job`, `enqueue_job`, `transition_job`, `cancel_job`, `get_job`, `check_attempt_fence`, `cas_editor_revision`, `set_active_extraction`, `bump_batch_revision`, `insert_artifact`, `insert_segments`, `insert_extraction`, `update_extraction_result`, `get_extraction_config`, `get_source_video(_for_project)`, `resolve_existing_project_file`, `resolve_project_path`, `sha256_file`, `sha256_json`; M2 `JobContext`, `HandlerOutcome`, `JobCancelled`.
- Produces:
```python
# service.py
# ExtractJobInput is imported from Task 5 inputs.py; service.py re-exports it for existing consumers.
def resolve_models(config: ExtractionConfig, registry: ModelRegistry) -> tuple[str | None, str | None]
    # (asr_model_id, ocr_model_id) for the mode, defaulting to registry.default_model_id; require_installed on each -> ModelNotInstalled
def enqueue_extraction(tx: Transaction, *, source: SourceVideo, expected_config_revision: int, source_hash: str,
                       asr_model_id: str | None, ocr_model_id: str | None, prepared_input: ExtractJobInput,
                       next_job_id: str | None = None) -> tuple[Job, Extraction]
def create_chain_extract_job(tx: Transaction, *, source_video_id: str, next_job_id: str | None) -> Job   # state created, no input yet
@dataclass(frozen=True)
class ActivationResult: source_video_id: str; active_extraction_id: str; editor_revision: int
def activate_extraction(tx: Transaction, *, project_id: str, source_video_id: str, extraction_id: str,
                        expected_active_extraction_id: str | None, expected_editor_revision: int,
                        replace_edited: bool) -> ActivationResult
def fail_interrupted_extractions(ctx: AppContext) -> None      # RECOVERY_HOOKS entry (R18); one tx: mark_interrupted_extractions(tx)
# handler.py
class ExtractHandler:                 # JobHandler for JobKind.extract
    def __init__(self, *, tools: FfmpegTools, registry: ModelRegistry, backends: BackendRegistry,
                 probe: Callable[..., MediaProbe] = probe_media) -> None: ...   # probe(ffprobe, path, run=...)
    def __call__(self, ctx: JobContext) -> HandlerOutcome: ...
```

Decisions:
- `prepare_extract_input(source, config, registry, probe) -> ExtractJobInput` is an outside-transaction preflight helper (assigns extraction_id, pins source/audio/model identities). enqueue_extraction uses its extraction_id and allocates only the job_id.
- `enqueue_extraction` (inside one write transaction; model installation is checked by the caller before it opens the transaction): re-read config → missing or `revision != expected_config_revision` → `RevisionConflict(current_revision)`; `source.source_status != downloaded` or `source_path is None` → `SourceNotReady`; `source_hash != source.source_hash` → `SourceHashMismatch`; use prepared_input.extraction_id (already allocated outside tx); build the resolved input using caller-prepared immutable artifact/model pins and recheck their source/config pointers in this transaction; `job = create_job(tx, kind=extract, project_id=source.project_id, source_video_id=source.id, input_snapshot_hash=sha256_json(resolved_input))` **before** inserting `Extraction(id=extraction_id, status="queued", mode, region, config_revision, job_id=job.id)` (immediate FK); `set_job_input` with ResolvedExtractInput; every other `extract` job of this source in `waiting_review` → `transition_job(cancelled, step="superseded")`; `enqueue_job`.
- `create_chain_extract_job`: `input_snapshot_hash = sha256_json({"kind": "extract", "source_video_id": id, "deferred": True})`, no input, no Extraction yet. On its first attempt, prepare source artifact pin, selected ready vocals pin (else original dialogue-stream pin), immutable model generation/version/weight hashes and current ExtractionConfig outside a write transaction. Then check_attempt_fence against the original deferred scheduling hash, re-read source/config/artifact pointers to ensure unchanged, insert the linked Extraction (Job already exists), and set_job_input exactly once with ResolvedExtractInput. Job.input_snapshot_hash and JobAttempt.input_snapshot_hash remain the immutable deferred sentinel for scheduling/fencing; the separate resolved_input_hash is the complete semantic identity used by artifacts/cache. A changed preflight pointer causes a bounded preflight retry before publishing; later attempts load the durable resolved input and never read current vocals/model pointers. Missing pinned media/model -> explicit ArtifactMissing/ModelNotInstalled, never silent substitution.
- Handler flow:

```
resolved = get_job_input(job) or freeze_deferred_input(ctx)          # envelope, tx + original scheduling fence
inp = resolved.resolved_input; semantic_hash = resolved.resolved_input_hash
prior = previously_promoted_outcome(extraction_id=inp.extraction_id, semantic_hash=semantic_hash)
if prior: return prior  # verify ready pinned result before tx; never reactivate or append to an already-promoted set
with tx: check_attempt_fence(...ctx.job.input_snapshot_hash); set_extraction_running(...)
try:
    ffmpeg, ffprobe = require_ffmpeg(self.tools)                          # FfmpegUnavailable
    source_artifact = get_artifact(conn, inp.source_artifact.artifact_id); source_path = resolve_existing_project_file(ctx.project_root, source_artifact.path)
    probe = self.probe(ffprobe, source_path, run=ctx.run_subprocess)      # M2 MediaProbeFailed
    verify pinned source file SHA-256 == inp.source_artifact.sha256 == inp.source_hash; source row source_hash still equals inp.source_hash; resolve only inp.asr_input_artifact
    # no lookup of current source.separation_artifact_ids; re-separation does not change this request
    backends = load only needed inp.models through registry.require_pinned (exact version/weight hash; never download)
    outcome = run_<mode>(ModeEnv(...))
except JobCancelled: in its own tx, fail_extraction(JOB_CANCELLED, only_if_running=True) only when this job still owns the extraction and no promotion_outcome exists; re-raise
except FrameFlowError as e: tx: fence ok -> fail_extraction(e.code); return HandlerOutcome("failed", e.code)
segments = build_segments(outcome.cues, ...) ; doc = ExtractionDocument(...) ; sha = write_extraction_document(doc, work_dir/"extraction.json")
artifact = Artifact(kind=extraction, path=f"{attempt.work_path}/extraction.json", producer_step="extract",
                    producer_config_hash=semantic_hash, sha256=sha, size_bytes=...)
promote (one write tx, no file I/O):
    insert_artifact(artifact)        # always: a fenced result stays as a cache artifact
    try check_attempt_fence(...) except AttemptFenceRejected: return HandlerOutcome("failed", ATTEMPT_FENCED)   # commit artifact only
    re-read source/config identity (source_hash must equal inp.source_hash; changed media -> SourceHashMismatch)
    if this extraction already has promotion_outcome for semantic_hash: return that prior outcome (do not insert segments)
    if outcome.status == "complete": insert_segments(segments)
    update_extraction_result(status=outcome.status, result_artifact_id=artifact.id if complete else None,
                             error_code=outcome.error_code, confidence_summary={**confidence_summary(cues), "asr_input", "models", "resolved_input_hash": semantic_hash,
                                                 "promotion_outcome": serialized HandlerOutcome chosen below},
                             warnings=outcome.warnings, model_name/version=primary used model)
    unsupported            -> HandlerOutcome("waiting_review", outcome.error_code)
    no_content             -> HandlerOutcome("waiting_review", EXTRACTION_NO_CONTENT)
    complete and (source.active_extraction_id is None or not list_user_edited_segment_ids(active)):
        cas_editor_revision(tx, sid, expected_editor_revision=<current>, expected_active_extraction_id=<current>)
        set_active_extraction(tx, sid, ext.id); bump_batch_revision if source.batch_id
        -> HandlerOutcome("completed", output_artifact_id=artifact.id)
    complete with user edits -> HandlerOutcome("waiting_review", EXTRACTION_REPLACEMENT_PENDING, artifact.id)
```
  The fence-rejected path inserts no segments and leaves the shared Extraction row untouched. Persist the chosen HandlerOutcome (state/error/artifact ID) alongside result metadata in the same promotion transaction, including no_content/unsupported. Retrying waiting_review or recovering a crash after promotion returns it unchanged. To actually run extraction again, create a new Job+Extraction. A committed set is never reset to running or appended to; if its pinned result is missing, fail explicitly and request a fresh extraction. Activation/CAS uses current source rows in the promotion transaction and never rewrites RenderSpec.revision (R19).
- Progress: probe 0.05, mode work 0.05–0.9 (scaled from the mode's progress), promotion 1.0.
- `activate_extraction` (route Task 10 and tests): `get_source_video_for_project` → `NotFound`; extraction of another source → `NotFound`; extraction status not in `{complete, no_content}` or already active → `InvalidStateTransition`; `cas_editor_revision(expected…)`; current active set has user edits and not `replace_edited` → `EditsWouldBeReplaced(edited_segment_ids)` (raised after the CAS so the transaction rolls back); `set_active_extraction`; `bump_batch_revision` when in a batch; the extraction's job (by `job_id`) in `waiting_review`: `complete` → `transition_job(completed)` (which enqueues `next_job_id`), `no_content` (manual fallback: empty active set for manual segments in the editor) → `transition_job(cancelled, step="manual_fallback")` so the chain stops. Old sets and their voice artifacts are untouched.
- `fail_interrupted_extractions` is a recovery hook, not a startup hook (R18): `install_media_services` (Task 10) registers it in M2's `RECOVERY_HOOKS` (`frameflow/jobs/handlers.py`), and M5's `acquire_worker_and_recover_hook` runs it only after acquiring the worker lock, before M5's own job/attempt/ProviderRequest recovery. It marks every `running` Extraction `failed`/`SIDECAR_INTERRUPTED` in one transaction through `mark_interrupted_extractions`. A second process (e.g. the CLI beside the sidecar) that does not hold the lock never runs it.

- [ ] **Step 1: Write the failing tests**

```python
def test_first_extraction_activates_and_completes(app_db, downloaded_source, asr_setup):
    job, ext = enqueue(app_db, downloaded_source, mode="asr")             # helper wraps enqueue_extraction
    ctx = make_handler_ctx(app_db, job)
    out = ExtractHandler(**asr_setup.handler_kwargs(cues=[AsrCue(0, 1000, "你好", .9)]))(ctx)
    conn = app_db.connection(); ext = get_extraction(conn, ext.id); src = get_source_video(conn, downloaded_source.id)
    assert out.state == "completed" and out.output_artifact_id == ext.result_artifact_id
    assert ext.status == "complete" and src.active_extraction_id == ext.id
    assert src.editor_revision == downloaded_source.editor_revision + 1
    art = get_artifact(conn, ext.result_artifact_id)
    assert art.path == f"work/{job.id}/attempt-1/extraction.json" and art.kind == "extraction"
    assert art.producer_config_hash == get_job_input(conn, job.id)["resolved_input_hash"]
    assert [s.source_text for s in list_active_segments(conn, ext.id)] == ["你好"]

def test_enqueue_extraction_obeys_immediate_job_foreign_key(...): ...
    # foreign_keys ON -> job first then linked Extraction and frozen input committed atomically
def test_retry_waiting_replacement_reuses_same_promoted_segments(...): ...
    # retry -> identical segment IDs/count/intervals and artifact ID, remains pending, no new active set
def test_crash_after_extract_promotion_before_worker_outcome_is_idempotent(...): ...
def test_retry_uses_frozen_vocals_and_model_generation_after_current_pointers_change(...): ...
def test_reextraction_preserves_manual_edit_after_tts_overflow_or_status_override(...): ...
def test_reextraction_without_edits_replaces_active_set(...): ...      # second run -> completed, active == new id, old segments untouched

def test_reextraction_with_user_edits_waits_for_review_and_keeps_active_set(app_db, source_with_active_set, asr_setup):
    src, seg = source_with_active_set
    with app_db.transaction() as tx:                                        # simulate an editor save marking the text edited
        cas_editor_revision(tx, src.id, expected_editor_revision=1, expected_active_extraction_id=src.active_extraction_id)
        update_segment(tx, edited(seg, "改过的"))
    job, new_ext = enqueue(app_db, src, mode="asr")
    out = ExtractHandler(**asr_setup.handler_kwargs(cues=[AsrCue(0, 900, "新的", .9)]))(make_handler_ctx(app_db, job))
    conn = app_db.connection(); now = get_source_video(conn, src.id)
    assert (out.state, out.error_code) == ("waiting_review", ErrorCode.EXTRACTION_REPLACEMENT_PENDING)
    assert now.active_extraction_id == src.active_extraction_id and now.editor_revision == 2
    assert get_segment(conn, seg.id).source_text == "改过的"
    assert get_extraction(conn, new_ext.id).status == "complete"

def test_cancelling_waiting_extract_job_keeps_active_set(app_db, source_with_active_set, asr_setup):
    # R17: "keep the old set" = cancel the waiting_review extract job (M5's POST /jobs/{id}/cancel calls cancel_job)
    src, seg = source_with_active_set
    with app_db.transaction() as tx:
        cas_editor_revision(tx, src.id, expected_editor_revision=1, expected_active_extraction_id=src.active_extraction_id)
        update_segment(tx, edited(seg, "改过的"))
    job, new_ext = enqueue(app_db, src, mode="asr")
    out = ExtractHandler(**asr_setup.handler_kwargs(cues=[AsrCue(0, 900, "新的", .9)]))(make_handler_ctx(app_db, job))
    apply_outcome_as_worker(app_db, job.id, out)            # job -> waiting_review/EXTRACTION_REPLACEMENT_PENDING
    with app_db.transaction() as tx: cancel_job(tx, job.id)
    conn = app_db.connection(); now = get_source_video(conn, src.id)
    assert get_job(conn, job.id).state == "cancelled"
    assert now.active_extraction_id == src.active_extraction_id and now.editor_revision == 2
    assert [s.id for s in list_active_segments(conn, src.active_extraction_id)] == [seg.id]
    assert get_segment(conn, seg.id).source_text == "改过的"
    assert get_extraction(conn, new_ext.id).status == "complete"     # replacement kept, never activated

def test_late_extraction_result_from_cancelled_attempt_is_not_activated(app_db, downloaded_source, asr_setup):
    job, ext = enqueue(app_db, downloaded_source, mode="asr")
    ctx = make_handler_ctx(app_db, job)
    def cancel_and_restart():                       # user cancels and retries while attempt 1 is still transcribing
        with app_db.transaction() as tx: cancel_job(tx, job.id)
        with app_db.transaction() as tx: retry_job(tx, job.id, acknowledge_possible_charge=False); start_attempt(tx, job.id)
    asr = FakeAsrBackend([AsrCue(0, 1000, "旧结果", .9)], on_transcribe=cancel_and_restart)
    out = ExtractHandler(**asr_setup.handler_kwargs(asr=asr))(ctx)
    conn = app_db.connection()
    assert (out.state, out.error_code) == ("failed", ErrorCode.ATTEMPT_FENCED)
    assert get_source_video(conn, downloaded_source.id).active_extraction_id is None
    assert list_active_segments(conn, ext.id) == []
    assert get_extraction(conn, ext.id).status == "running"          # owned by attempt 2 now
    assert len(list_artifacts(conn, downloaded_source.project_id, kind="extraction")) == 1   # cache artifact kept

def test_extract_with_uninstalled_model_fails_without_download(app_db, downloaded_source, fake_registry, tmp_path):
    with app_db.transaction() as tx: job = create_chain_extract_job(tx, source_video_id=downloaded_source.id, next_job_id=None); enqueue_job(tx, job.id)
    before = sorted(fake_registry.models_dir.rglob("*"))
    out = ExtractHandler(tools=ffmpeg_tools, registry=fake_registry, backends=fake_backends())(make_handler_ctx(app_db, job))
    assert (out.state, out.error_code) == ("failed", ErrorCode.MODEL_NOT_INSTALLED)
    assert sorted(fake_registry.models_dir.rglob("*")) == before

def test_deferred_chain_job_freezes_config_at_first_attempt(...): ...   # config rev 2 at start -> get_job_input()["config_revision"] == 2; Extraction.job_id == job.id
def test_no_content_waits_for_review_without_activation(...): ...      # silent clip, FakeAsrBackend([]) -> waiting_review/EXTRACTION_NO_CONTENT, no artifact, active unchanged
def test_image_subtitles_unsupported_outcome(...): ...                 # injected probe with pgs only -> waiting_review/IMAGE_SUBTITLES_UNSUPPORTED, Extraction unsupported
def test_corrupt_media_marks_extraction_failed(...): ...               # random-bytes source -> failed/MEDIA_PROBE_FAILED, Extraction failed
def test_cancel_marks_extraction_cancelled_and_promotes_nothing(...): ...  # TripwireCancel -> JobCancelled raised; Extraction failed/JOB_CANCELLED; no segments/artifact
def test_low_confidence_segments_flagged_and_summarized(...): ...      # confidences .9/.3 -> second needs_review; summary low_confidence_count == 1; "low_confidence" in warnings
def test_speech_only_end_to_end_uses_vocals_when_separated(...): ...   # ready vocals artifact -> confidence_summary["asr_input"] == "vocals"
def test_ocr_end_to_end_with_fake_backend(...): ...                    # burned-in path: region + FakeOcrBackend -> complete, segments from merged samples
def test_hybrid_end_to_end_flags_disagreement(...): ...                # segment needs_review; document candidates hold both texts
def test_enqueue_extraction_rejects_stale_revision_and_hash(...): ...  # RevisionConflict(current_revision) / SourceHashMismatch / SourceNotReady
def test_enqueue_extraction_cancels_superseded_waiting_review_job(...): ...
def test_activate_with_edits_requires_replace_edited(...): ...         # EditsWouldBeReplaced details edited_segment_ids; revision unchanged; with flag -> active switched
def test_activate_completes_waiting_job_and_enqueues_next(...): ...    # job completed, next job queued
def test_activate_no_content_is_manual_fallback_and_stops_chain(...):  # active set empty; job cancelled step "manual_fallback"; next job still created
def test_activate_rejects_stale_editor_revision(...): ...              # RevisionConflict
def test_fail_interrupted_extractions(app_context, ...): ...           # fail_interrupted_extractions(app_context): running -> failed/SIDECAR_INTERRUPTED; queued and complete untouched
```

(`asr_setup` / `downloaded_source` fixtures in `extraction_fixtures.py`: a source with a real FFmpeg clip at `sources/<id>/generations/<fixture-attempt-id>/original.mp4`, `source_status="downloaded"`, `source_hash`, `duration_ms`, a saved ExtractionConfig, fake models installed, and an enqueue helper which calls prepare_extract_input outside the transaction then passes prepared_input to enqueue_extraction; `handler_kwargs(cues=..., asr=..., ocr=...)` building `ExtractHandler` kwargs with `fake_backends()`. `apply_outcome_as_worker(db, job_id, outcome)` applies a `HandlerOutcome` the way M5's worker does — `transition_job(tx, job_id, outcome.state, attempt_state=completed for completed; for waiting_review use R26: PROVIDER_OUTCOME_UNKNOWN -> outcome_unknown, spend cap/price/unset -> failed, all other review codes -> completed; failed -> failed; cancelled -> cancelled, error_code=outcome.error_code, output_artifact_id=outcome.output_artifact_id)` — so tests can reach `waiting_review` without M5.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_extract_handler.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `service.py` and `handler.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_extract_handler.py tests/engine/test_extraction_repo.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/extraction tests/engine/extraction_fixtures.py tests/engine/test_extract_handler.py
git commit -m "feat(extraction): add extract job handler with fenced promotion and activation review"
```

---

## Task 9: Separation job and existing music track registration

**Files:**
- Create: `media/separation/service.py`, `media/separation/handler.py`
- Test: `tests/engine/test_separation.py`

**Interfaces:**
- Consumes: Task 1 audio helpers and probe, Task 3 registry, Task 4 `SeparationBackend`; M1 `create_job`, `enqueue_job`, `check_attempt_fence`, `insert_artifact`, `update_source_video`, `SeparationArtifacts`, `SeparationPolicy`.
- Produces:
```python
class SeparateJobInput(DomainModel):
    source_video_id: UUIDStr; policy: SeparationPolicyField          # "required" for manual requests
    model_id: str | None; music_stream_index: int | None            # requested audio_index, or auto-detect
    source_hash: Sha256Hex | None = None; source_artifact: PinnedArtifact | None = None
    model: PinnedModel | None = None
    dialogue_audio_index: int | None = None; dialogue_source_start_ms: int = 0
    sample_rate: int | None = None; frames: int | None = None; resolved: bool = False
    # resolved=True requires source_hash/source_artifact and exact stream/model identity when used.
class SeparateInputEnvelope(DomainModel):
    schema_version: Literal[1] = 1; resolved_input: SeparateJobInput; resolved_input_hash: Sha256Hex
    promotion_outcome: dict[str, object] | None = None   # outside resolved semantic hash
    # validator recomputes resolved_input_hash from resolved_input only
def create_separate_job(tx: Transaction, *, source_video_id: str, policy: SeparationPolicy, model_id: str | None = None,
                        music_stream_index: int | None = None, next_job_id: str | None = None) -> Job   # state created
def enqueue_separation(tx: Transaction, *, source: SourceVideo, model_id: str | None,
                       music_stream_index: int | None) -> Job                                        # policy required, queued
class SeparateHandler:               # JobHandler for JobKind.separate
    def __init__(self, *, tools: FfmpegTools, registry: ModelRegistry, backends: BackendRegistry,
                 probe: Callable[..., MediaProbe] = probe_media) -> None: ...   # probe(ffprobe, path, run=...)
    def __call__(self, ctx: JobContext) -> HandlerOutcome: ...
STEM_MIN_RATIO = 0.9
```

Decisions:
- First-attempt freeze: create_separate_job stores an unresolved SeparateJobInput (source_hash may be None because chain creation precedes download), with Job.input_snapshot_hash=sha256_json(the scheduling request). On first execution, probe/hash/pin current source and resolve music/dialogue streams and model generation outside a write transaction; then under the original attempt fence re-read source artifact/hash and ensure unchanged, publish SeparateInputEnvelope exactly once. The initial Job/JobAttempt scheduling hash stays immutable; resolved_input_hash is the complete semantic artifact/cache identity. Retries reuse this envelope and exact pins, never select a new current model/source/track. Missing pinned inputs fail explicitly.
- Idempotent retry: if this job envelope has a committed promotion_outcome, verify its registered files outside tx and return the same HandlerOutcome without processing or changing source pointers. This covers a crash after pointer promotion and model-free/no-audio completion. New attempts never overwrite registered files.
- Reference length: dialogue stream sample_rate S and frames=round(source.duration_ms*S/1000); source_duration is the displayed-video timeline, not the unpadded audio packet duration. All stems are aligned to source zero, including leading silence/negative pre-roll correction.
- No audio stream: policy `required` → `HandlerOutcome("failed", NO_AUDIO_STREAM)`; `auto` → `HandlerOutcome("completed")` with step `skipped_no_audio` reported through `ctx.progress(1.0, "skipped_no_audio")` and no artifacts. `off` never creates a job.
- Existing music track (resolved `music_stream_index`, selected explicitly or by `find_music_track(probe)` at first freeze): `extract_wav` that stream with its source_start_ms and full source_duration_ms → `normalize_wav(sample_rate=S, frames=frames)` → `separation/background.wav`; no model or backend is loaded; `vocals_artifact_id = None`.
- Otherwise: use the resolved PinnedModel through registry.require_pinned (never current default or downloads) → extract_wav dialogue stream at S, original channels, frozen source_start_ms and source_duration_ms → `separation/input.wav` → `backend.separate(...)` → for each stem: `wav_info(stem).frames * S / stem_rate < STEM_MIN_RATIO * frames` → `SeparationOutputInvalid`; else `normalize_wav(sample_rate=S, frames=frames)` into `separation/vocals.wav` / `separation/background.wav`.
- Promotion: hash outside the transaction; one transaction inserts both Artifacts (`kind` vocals/background, `producer_step="separate"`, `producer_config_hash=envelope.resolved_input_hash`), then `check_attempt_fence` (rejected → artifacts kept as cache, `HandlerOutcome("failed", ATTEMPT_FENCED)`), then the source's `source_hash` and pinned source Artifact ID must still equal the resolved input; recheck no prior promotion_outcome, then `update_source_video(tx, sid, separation_artifact_ids=SeparationArtifacts(vocals_artifact_id=…, background_artifact_id=…))`. Earlier separation artifacts are not touched (snapshots pin them). `output_artifact_id` = background artifact. Persist promotion_outcome and both result Artifact IDs in the job input envelope in the same SQL transaction; resolved_input and its hash are unchanged. No-audio auto completion likewise persists its no-artifact outcome under the fence. A fenced result never sets promotion_outcome or source pointers.
- `JobCancelled` from the backend propagates; nothing is registered.

- [ ] **Step 1: Write the failing tests**

```python
def test_separation_stems_match_source_sample_rate_and_count(app_db, separated_source, ffmpeg_tools):
    # clip audio 48 kHz, 2.0 s; fake backend writes 44.1 kHz stems with +300 extra frames
    out = SeparateHandler(**separated_source.handler_kwargs(FakeSeparationBackend(sample_rate=44100, extra_frames=300)))(ctx)
    src = get_source_video(app_db.connection(), separated_source.id)
    for aid in (src.separation_artifact_ids.vocals_artifact_id, src.separation_artifact_ids.background_artifact_id):
        art = get_artifact(app_db.connection(), aid)
        assert wav_info(Path(project.root_path) / art.path) == WavInfo(sample_rate=48000, channels=2, frames=96000)
    assert out.state == "completed" and art.path.startswith(f"work/{job.id}/attempt-1/separation/")

def test_truncated_stem_fails_separation_output_invalid(...): ...     # truncate_to=0.5 -> failed/SEPARATION_OUTPUT_INVALID, no artifacts, source unchanged
def test_chain_separation_created_before_download_freezes_source_once(...): ...
    # initial hash sentinel unchanged; input resolves after download, source/model hashes enter semantic hash
def test_separation_retry_after_commit_returns_same_artifact_ids_without_reprocessing(...): ...
def test_separation_retry_keeps_frozen_source_and_model_or_fails_explicitly(...): ...
    # current pointers/catalog changed -> original exact generation; source hash changed -> SOURCE_HASH_MISMATCH, no promotion
def test_existing_music_track_registered_as_background_without_model(...): ...  # make_clip(music_track=True), no installed model -> background only, vocals None
def test_separation_no_audio_required_fails(...): ...                 # failed/NO_AUDIO_STREAM
def test_separation_no_audio_under_auto_policy_completes_without_artifacts(...): ...
def test_separation_with_uninstalled_model_fails_without_download(...): ...   # MODEL_NOT_INSTALLED
def test_separation_cancel_registers_nothing(...): ...                # TripwireCancel -> JobCancelled; no vocals/background artifacts
def test_late_separation_result_kept_as_cache_only(...): ...          # fence rejected -> artifacts exist, source.separation_artifact_ids unchanged
def test_reseparation_keeps_previous_artifacts(...): ...              # second run -> new IDs on source; old artifacts still ready
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_separation.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `media/separation/service.py` and `handler.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_separation.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/separation tests/engine/extraction_fixtures.py tests/engine/test_separation.py
git commit -m "feat(separation): add separation job with stem normalization and music-track registration"
```

---

## Task 10: Extraction and separation routes, startup wiring

**Files:**
- Create: `engine/frameflow/media/setup.py`
- Modify: `api/routes/sources.py` (four M3 routes; two assignments in M2's `GET /sources/{source_id}` handler), `api/schemas/sources.py` (two `SourceDetail` fields), `media/extraction/service.py` (`build_extraction_view`), `api/app.py` (append to `STARTUP_HOOKS`), `pyproject.toml`
- Test: `tests/engine/test_api_extraction.py`

**Interfaces:**
- Consumes: everything above; M1 `ProjectDep`, `DbDep`, `ContextDep`, `ERROR_RESPONSES`, `upsert_extraction_config`, `get_source_video_for_project`; M2 `register_handler`, `RECOVERY_HOOKS`.
- Produces:
```python
# api/routes/sources.py
class ExtractionConfigPut(ApiModel):
    expected_revision: int | None                 # None only when no config exists yet
    mode: ExtractionModeField; region: NormalizedRect | None
    sample_fps: float = 2.0; ocr_merge_gap_ms: int = 750      # 0.5–5.0; 0–10000
    asr_model_id: str | None = None; ocr_model_id: str | None = None
# PUT  /sources/{source_id}/extraction-config            -> 200 ExtractionConfig
class StartExtractionRequest(ApiModel): config_revision: int; source_hash: Sha256Hex
class StartExtractionResponse(ApiModel): job_id: UUIDStr; extraction_id: UUIDStr
# POST /sources/{source_id}/extract                      -> 202 StartExtractionResponse
class SeparateRequest(ApiModel): model_id: str | None = None; music_stream_index: int | None = None
class JobCreatedResponse(ApiModel): job_id: UUIDStr
# POST /sources/{source_id}/separate                     -> 202 JobCreatedResponse
class ActivateExtractionRequest(ApiModel):
    expected_active_extraction_id: UUIDStr | None; expected_editor_revision: int; replace_edited: bool = False
class ActivateExtractionResponse(ApiModel): source_video_id: UUIDStr; active_extraction_id: UUIDStr; editor_revision: int
# POST /sources/{source_id}/extractions/{extraction_id}/activate -> 200 ActivateExtractionResponse
# media/extraction/service.py
def build_extraction_view(conn: sqlite3.Connection, source: SourceVideo) -> tuple[ExtractionConfig | None, Extraction | None]
    # (get_extraction_config(conn, source.id), get_pending_extraction(conn, source.id))
# api/schemas/sources.py (M2's SourceDetail, additive)
#   extraction_config: ExtractionConfig | None = None; pending_extraction: Extraction | None = None
# GET /sources/{source_id} (M2 route) -> SourceDetail now carries both fields
# media/setup.py
def install_media_services(ctx: AppContext, *, catalog: Sequence[ModelSpec] = MODEL_CATALOG,
                           backends: BackendRegistry | None = None, downloader: Downloader | None = None) -> None
```

Decisions:
- `GET /sources/{source_id}`: M2's handler keeps building the summary and jobs; M3 adds `extraction_config, pending_extraction = build_extraction_view(conn, source)` and passes both to `SourceDetail`. No other part of M2's route changes.
- All four source routes require `X-FrameFlow-Project`; a source of another project → 404 `NOT_FOUND`. Handlers are sync `def`; any filesystem/registry check (model installed) happens before `db.transaction()`.
- PUT: unknown model ID or wrong area → 422 `VALIDATION_FAILED` with `field_errors["body.asr_model_id"]` / `["body.ocr_model_id"]`; region/fps errors → 422 with `body.region` / `body.sample_fps`; `source_hash` copied from the source (may be `None` before download); stale `expected_revision` → 409 `REVISION_CONFLICT` with `details.current_revision`.
- POST extract: outside tx resolve_models and prepare exact source/audio/model pins; enqueue_extraction rechecks source/config pointers in its transaction before creating job then Extraction. POST separate: source not ready → 409 SOURCE_NOT_READY; a negative music index → 422. Queue with policy required and defer model prerequisite to handler after probe: an auto-detected or explicitly selected BGM track requires no installed separation model; no usable BGM -> handler requires pinned model and emits MODEL_NOT_INSTALLED. Never reject a model-free music-track path merely because music_stream_index was omitted.
- `install_media_services`: `tools = resolve_ffmpeg_tools(ctx.settings)` (M2; when a binary is missing the handlers still register and fail their jobs with `FFMPEG_UNAVAILABLE` via `require_ffmpeg`); `registry = ModelRegistry(ctx.settings.models_dir, catalog, db=ctx.db)`; `register_handler(JobKind.extract, ExtractHandler(...))`, `register_handler(JobKind.separate, SeparateHandler(...))`, `register_handler(JobKind.model_install, ModelInstallHandler(registry, downloader or HttpsDownloader()))`; `ctx.probes.register_backend_probe(area, lambda: backends.availability(area, registry))` for `ocr`, `asr`, `separation`; `ctx.probes.set_models_provider(registry.list_states)`; appends model-staging recovery and `fail_interrupted_extractions` to M2's `RECOVERY_HOOKS` if not already present (idempotent; it does not call it). Ordering: `install_media_services` sits in `STARTUP_HOOKS` before M5's `acquire_worker_and_recover_hook` (M3's entry is appended earlier in execution order), so the hook is registered before RECOVERY_HOOKS run. `get_model_registry` returns the same registry (stored on the module-level holder set here).

- [ ] **Step 1: Write the failing tests**

```python
def test_put_extraction_config_creates_then_requires_revision(api_client, project_headers, downloaded_source_without_config):
    downloaded_source = downloaded_source_without_config
    url = f"/sources/{downloaded_source.id}/extraction-config"
    body = {"expected_revision": None, "mode": "ocr", "region": {"x": 0, "y": 0.8, "width": 1, "height": 0.2}}
    r1 = api_client.put(url, json=body, headers=project_headers)
    assert r1.status_code == 200 and r1.json()["revision"] == 1 and r1.json()["source_hash"] == downloaded_source.source_hash
    r2 = api_client.put(url, json=body, headers=project_headers)
    assert r2.status_code == 409 and r2.json()["code"] == "REVISION_CONFLICT" and r2.json()["details"]["current_revision"] == 1

def test_put_extraction_config_validation_errors(api_client, project_headers, downloaded_source): ...
    # ocr without region -> 422 "body.region"; sample_fps 6.0 -> 422 "body.sample_fps"; ocr_model_id "fake-asr-1" -> 422 "body.ocr_model_id"
def test_default_separate_request_uses_detected_bgm_without_installed_model(...): ...
    # POST {} ->202, handler completes background-only without model load
def test_extract_returns_job_and_extraction_ids(api_client, project_headers, app_db, downloaded_source): ...
    # 202; job kind extract state queued; Extraction status queued with job_id
def test_extract_rejects_stale_revision_hash_and_unready_source(...): ...   # 409 REVISION_CONFLICT / SOURCE_HASH_MISMATCH / SOURCE_NOT_READY
def test_extract_rejects_uninstalled_model(...): ...                       # 409 MODEL_NOT_INSTALLED details.model_id
def test_separate_enqueues_job_and_validates(...): ...                     # 202 job kind separate input policy "required"; uninstalled model without music_stream_index -> 409
def test_activate_maps_errors(...): ...                                    # 409 EDITS_WOULD_BE_REPLACED details.edited_segment_ids; 409 REVISION_CONFLICT; 409 INVALID_STATE_TRANSITION for a failed extraction
def test_activate_success_returns_new_revision(...): ...
def test_source_routes_reject_cross_project_source(api_client, make_project, downloaded_source): ...  # 404 NOT_FOUND on all four
def test_source_detail_extraction_config_null_then_saved(api_client, project_headers, downloaded_source_without_config):
    url = f"/sources/{downloaded_source_without_config.id}"
    assert api_client.get(url, headers=project_headers).json()["extraction_config"] is None
    api_client.put(f"{url}/extraction-config", json={"expected_revision": None, "mode": "asr", "region": None}, headers=project_headers)
    cfg = api_client.get(url, headers=project_headers).json()["extraction_config"]
    assert (cfg["revision"], cfg["mode"], cfg["sample_fps"], cfg["ocr_merge_gap_ms"]) == (1, "asr", 2.0, 750)

def test_source_detail_pending_extraction_for_replacement_review(api_client, app_db, project_headers, source_with_edits_and_waiting_replacement):
    src, new_ext = source_with_edits_and_waiting_replacement      # handler ran, outcome applied -> waiting_review/EXTRACTION_REPLACEMENT_PENDING
    body = api_client.get(f"/sources/{src.id}", headers=project_headers).json()
    assert body["pending_extraction"]["id"] == new_ext.id and body["pending_extraction"]["status"] == "complete"
    assert body["source"]["active_extraction_id"] == src.active_extraction_id
    # activate with replace_edited=true -> next GET: pending_extraction is None, active_extraction_id == new_ext.id

def test_source_detail_pending_extraction_for_no_content(api_client, project_headers, source_with_waiting_no_content):
    body = api_client.get(f"/sources/{source_with_waiting_no_content[0].id}", headers=project_headers).json()
    assert body["pending_extraction"]["status"] == "no_content" and body["source"]["active_extraction_id"] is None

def test_source_detail_pending_extraction_null_cases(api_client, app_db, project_headers, ...): ...
    # no extraction at all -> None; first extraction auto-activated (job completed) -> None;
    # unsupported outcome (waiting_review/IMAGE_SUBTITLES_UNSUPPORTED) -> None;
    # replacement whose waiting job was cancelled ("keep the old set", R17) -> None

def test_source_list_items_have_no_extraction_fields(api_client, project, project_headers, downloaded_source): ...
    # GET /projects/{id}/sources items lack "extraction_config"/"pending_extraction" (detail-only)

# Fixtures (extraction_fixtures.py): downloaded_source_without_config = downloaded_source minus its ExtractionConfig;
# source_with_edits_and_waiting_replacement -> (SourceVideo, Extraction) built like the R17 test in Task 8
# (edit, enqueue, ExtractHandler with FakeAsrBackend, apply_outcome_as_worker); source_with_waiting_no_content ->
# (SourceVideo, Extraction) after a first extraction on a silent clip ended waiting_review/EXTRACTION_NO_CONTENT.

def test_install_media_services_registers_handlers_and_probes(app_context, fake_registry): ...
    # also: fail_interrupted_extractions in RECOVERY_HOOKS exactly once after two calls; a running Extraction is still
    # running after install_media_services (it registers, never runs, recovery)
    # get_handler(JobKind.extract/separate/model_install) are the M3 handlers; /health ocr/asr/separation not "not installed" when fakes registered
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_extraction.py -v`
Expected: FAIL — 404/405 on the routes.

- [ ] **Step 3: Implement** the routes, `media/setup.py`, the `STARTUP_HOOKS` append and the pyproject extras/pins from the Task 0 ledger.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_extraction.py -v && make check`
Expected: all passed; `make check` green (ruff, mypy, all engine tests, regenerated `schema.d.ts` committed).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api engine/frameflow/media/setup.py pyproject.toml uv.lock apps/desktop/src/lib/api tests/engine/test_api_extraction.py
git commit -m "feat(api): add extraction routes and extraction fields on source detail"
```

---

## Final verification

- [ ] Run: `make check`
  Expected: all green; no network beyond loopback; FFmpeg-backed tests ran (not skipped) on the development Mac.
- [ ] Run, with the Task 0 selected models installed through `POST /models/{model_id}/install` on a dev sidecar: `FRAMEFLOW_TEST_MODELS_DIR=<app-data>/models uv run pytest tests/engine/test_extraction_backends.py -v`
  Expected: the opt-in adapter test PASSES with sockets blocked (proves adapters load from local files only).
- [ ] Record in `docs/phase-1-feasibility-results.md` which backend adapters and catalog pins this milestone shipped; do not mark any quality gate passed from these deterministic tests.

---

## Self-review

1. **Spec coverage (full-plan Task 5 and related contract):** ffprobe parsing → Task 1. Embedded text subtitles, image subtitles unsupported → Task 5. Separation with backend, source sample rate/duration, progress, cancellation, existing music track → Task 9. OCR region selection/normalized validation, sampling at configurable FPS, grayscale/scale/contrast, confidence, merge within `ocr_merge_gap_ms` with blank always breaking → Task 6. Mono 16 kHz audio, vocals input recorded → Task 7/8. ASR model selection, CPU fallback, CUDA detection, progress, cancellation, cue-level timestamps → Tasks 4/7. Hybrid (ASR canonical, greatest overlap, earlier-tie, both candidates retained, review, no duplicates, no-audio unsupported) → Task 7. Re-extraction review/activation → Task 8/10. no_content/low-confidence/unsupported outcomes → Tasks 5–8. Tests named in Task 5 (embedded, burned-in, speech-only, silent, corrupted, rotated, Unicode path, separation duration equality, cancellation, hybrid mismatch, OCR blank gap, no-audio hybrid, manual fallback, replacement rejection) → Tasks 1, 5–9. `GET /models`, `POST /models/{model_id}/install`, no implicit install → Task 3/8. Routes are exactly the six M3 routes; M2's `GET /sources/{source_id}` only gains the two M3-owned `SourceDetail` fields (`extraction_config`, `pending_extraction`) for M6.
2. **Step scan:** every code step names files, signatures and pinned values; algorithm blocks only for OCR merging, handler promotion and freezing; no function bodies.
3. **Type consistency:** `ExtractJobInput`, `ModeEnv`, `ModeOutcome`, `Cue`, `AsrCue`, `OcrResult`, `UsedModel`, `ModelRegistry.require_installed`, `HandlerOutcome(state, error_code, output_artifact_id)` are used with the same names in all tasks; M1 calls use M1 keyword names (`check_attempt_fence(conn, *, job_id, attempt_id, input_snapshot_hash)`, `cas_editor_revision(tx, sid, *, expected_editor_revision, expected_active_extraction_id)`, `transition_job(tx, job_id, to_state, *, step=…)`).
4. **Review Focus:** five items, each pinned by a named test in its owning task (Tasks 3, 6, 8, 9).
5. **Proportion:** code blocks are tests, signatures and two algorithm sketches.

## Spec gaps resolved by decision in this plan

- No job input payload in the canonical Job/M1 `Job` → `jobs.input_json` via `job_inputs.py` (`set_job_input` upserts); Job model unchanged; adopted by all milestones as R3.
- No link from Extraction to its job → `extractions.job_id`.
- Low confidence and hybrid disagreement do not stop the chain: the job completes, affected segments are `needs_review`, and the Extraction records `low_confidence`/`hybrid_disagreement` warnings and a confidence summary (M2's `compute_source_review` derives needs_attention from them, R7). `no_content` and `unsupported` end the job in `waiting_review` with a stable code so the chain stops for that source.
- "Keep the old set" = cancel the waiting job (`POST /jobs/{id}/cancel`, M5; accepted as R17) or start another extraction (supersedes it); the active set and editor revision stay unchanged (pinned by `test_cancelling_waiting_extract_job_keeps_active_set`); "manual fallback" = activating a `no_content` extraction (empty set for manual segments), which cancels its job so the chain stops.
- "Existing edits" = any segment of the active extraction that is tombstoned or has `review_status` `edited`/`approved`.
- Chain extract jobs are created before download, so they freeze their config at the first attempt (`create_chain_extract_job`).
- Model weights/manifests live in immutable generation directories under settings.models_dir (R2); migration0005 model_activations is the fenced active-generation pointer. Install jobs stage under <models_dir>/.staging on the same volume; no live-directory swap or filesystem write inside a DB transaction.
- `ModelState` fields and a live models provider are added to M1's capabilities.
- Separation with an existing music track registers only a background stem; `SeparationArtifacts.vocals_artifact_id` may be `None`.
