# FrameFlow Phase 1 — M5 Render, Worker/Queue/Chains and Headless CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn a source's saved editor state into an immutable RenderSnapshot and a validated MP4 (+ output-time SRT/VTT + manifest) through a typed FFmpeg render plan, run every job kind through one FIFO worker with chains, cancellation, recovery and cleanup, and expose the same pipeline headlessly as `frameflow run`.

**Architecture:** `media/render/` is a pure core (ASS/SRT/VTT serialization, render geometry, bundled fonts, a typed `RenderPlan` compiled to an FFmpeg argv) wrapped by an imperative shell (`execute.py`: resolve pinned files, run FFmpeg in the attempt directory, ffprobe-validate, atomic rename, register artifacts). `services/render.py` creates the snapshot and its job in one transaction; the job finds its snapshot through M3's `jobs.input_json`. `jobs/` adds the single worker that implements M2's `JobContext` on top of M2's handler registry, `run_handler` and cancellable subprocess runner, applies results through M1's job service, builds preset chains through `next_job_id` with each owner's job factory, maintains batch counters/status, recovers after a crash and cleans unpinned files. The CLI runs the same `STARTUP_HOOKS` sequence and the same worker class as the sidecar.

**Tech Stack:** Python 3.12, FastAPI, `sqlite3` via M1 repositories, FFmpeg/ffprobe ≥ 7.0 subprocesses (argv only, via M2's runner), pytest with M1/M2 fixtures; bundled Noto Sans (SIL OFL 1.1) font.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` (canonical: "RenderSpec", "RenderSnapshot", "Job state machine", "Preset auto-run chain", "Project filesystem contract", "Geometry, timing and invalidation", "Contract amendments", "Job handler contract", "API route ownership", "Cross-milestone reconciliation" R1–R17, Tasks 7, 8, 8A). Shared names come verbatim from `…-m1-foundation.md` → "Shared interfaces for later milestones", and from the owning milestone plans `…-m2-sources.md`, `…-m3-extraction.md`, `…-m4-localization.md`. Background: `docs/frame-flow-phase-1-design.md`; render gates: `docs/superpowers/plans/2026-12-11-phase-1-feasibility.md` ("Final render" row).

**Milestone mapping:** canonical Task 7 → M5 Tasks 1–4 and 6; canonical Task 8 → M5 Tasks 5, 7, 8 (routes), 9, 10; canonical Task 8A → M5 Task 11.

## Global Constraints

- Platforms: macOS ARM64 and Windows x64; Python `==3.12.*`; one application-wide SQLite DB; commands run from the repo root `/Users/buibatruong/Documents/Projects/frame-flow` with `uv run pytest …`.
- Media positions/durations are integer milliseconds in source time; lifecycle timestamps `YYYY-MM-DDTHH:MM:SS.fffZ` from `tx.now_iso`.
- Mask/crop rectangles are normalized to the orientation-correct source display frame; watermark rectangles to the final output frame; top-left origin `(x, y, width, height)`.
- Filter order (verbatim): orientation → source-space blur/solid masks → source-space crop → horizontal mirror → scale/pad to output dimensions → Vietnamese ASS subtitles → output-space text/image watermark → global speed.
- Global speed s ∈ [0.5, 2.0]; output time = source time / s; FFmpeg adjusts video PTS and mixed-audio tempo once; exported SRT/VTT divide by s. A 10 s source at s=2 spans ≈5 s.
- Music modes: `original` (full original audio at original volume), `background_only` (separated background stem), `background_plus_vocals` (background plus separated vocals at the separate `vocals_volume`); separated modes require ready separation artifacts.
- Encoder: NVENC, VideoToolbox or libx264 chosen only after a real encode probe.
- FFmpeg runs with argv arrays, `shell=False`, writes a temporary output, and the final file appears only by atomic rename after ffprobe validation. Source files are immutable; rendered files are new files; a registered artifact path is never overwritten.
- Render duration error ≤ max(100 ms, two frames) (feasibility "Final render" gate).
- Queued/running renders consume only the snapshot, never mutable editor rows. A missing pinned artifact fails the render with `ARTIFACT_MISSING`; never substitute the newest artifact.
- Output paths: `P/snapshots/<snapshot-id>.json`, `P/previews/<snapshot-id>/<attempt-number>/video.mp4`, `P/outputs/<source-video-id>/<snapshot-id>/<attempt-number>/{video.mp4,vi.srt,vi.vtt,manifest.json}`, work files under `P/work/<job-id>/attempt-<n>/`.
- One worker runs one job at a time for every job kind, ordered by `Job.queue_position` across all projects.
- Job state transitions only through M1 `jobs/service.py`; events only via `tx.emit`; no filesystem I/O, hashing or subprocess inside a write transaction.
- Every promotion: `check_attempt_fence` in the same transaction as the write.
- One implementation each (R1, R14): FFmpeg discovery is M2's `frameflow/media/tools.py`; process-tree kill and the cancellable runner are M2's `frameflow/jobs/subprocess_runner.py`; ffprobe parsing is M2's `frameflow/media/probe.py`.
- Logs and `error_detail` pass through `redact()`; manifests never contain secrets.
- Do not commit real videos; test media is generated at test time with FFmpeg `lavfi`.

## Review Focus

1. **Hostile subtitle/watermark text and Unicode/space project paths reaching FFmpeg** (quotes, colons, backslashes, `{}`, `-->`, a project root `Dự án thử`): the filtergraph must reference only fixed ASCII relative names inside the attempt directory and the text must render literally. Pinned by `test_render_unicode_root_and_hostile_text` (Task 6).
2. **User cancels while FFmpeg runs and the handler later returns**: the FFmpeg process tree must be gone, only the attempt's `*.partial.*` file removed, and the late outcome must not overwrite the `cancelled` state. Pinned by `test_cancel_kills_ffmpeg_tree_and_removes_only_partial_output` (Task 6) and `test_late_outcome_after_cancel_is_not_applied` (Task 5).
3. **Crash between atomic rename and artifact registration**, then retry: the retry must neither fail forever on an existing unregistered file nor overwrite a registered one. Pinned by `test_retry_after_crash_between_rename_and_register` (Task 6).
4. **`frameflow run` while the desktop sidecar is running on the same app-data**: two workers (and a second startup recovery) would break FIFO and mark the live job interrupted; the second must refuse. Pinned by `test_cli_refuses_when_worker_lock_held` (Task 11), `test_recovery_skipped_without_worker_lock` and `test_recovery_hooks_not_run_without_lock` (Task 9).
5. **Rotated phone source (display matrix 90°)**: masks/crop must land in display coordinates, not coded-frame coordinates. Pinned by `test_rotated_source_mask_lands_in_display_coordinates` (Task 6).

---

## File Structure

Paths relative to the repo root. New unless marked Modify.

**Render core (`engine/frameflow/media/render/`)**
- `__init__.py` — `RENDERER_VERSION = "1"`; re-exports the names M7 consumes (see "Exports for M7").
- `encoder.py` — `EncoderChoice`, `ffmpeg_version`, `default_encoder_candidates`, `select_encoder`, `encoder_args` (on top of M2's `FfmpegTools`).
- `fonts.py` — `BundledFont`, `BUNDLED_FONTS`, `bundled_font_path`, `DEFAULT_FONT_FAMILY`.
- `subtitles.py` — `to_output_ms`, `serialize_ass`, `serialize_srt`, `serialize_vtt`, `ass_color`.
- `geometry.py` — `PixelRect`, `rect_to_pixels`, `crop_to_pixels`, `output_rect_to_pixels`, `RenderGeometry`, `resolve_render_geometry`.
- `plan.py` — `RenderPlan` and step dataclasses, `build_render_plan`, `compile_ffmpeg_argv`.
- `execute.py` — `RenderRuntime`, `run_render` (materialize inputs, run, validate, finalize).
- `manifest.py` — `build_output_manifest`.
- `handlers.py` — `make_render_handler`, `make_preview_render_handler`, `install_render_handlers` (STARTUP_HOOKS entry).
- `fonts/NotoSans-Regular.ttf`, `fonts/OFL.txt` — bundled default font and license.

**Services**
- `engine/frameflow/services/render.py` — `RENDER_INPUT_PURPOSES`, `PreparedRenderInputs`, `prepare_render_inputs`, `ensure_bundled_font_artifact`, `build_snapshot_body`, `create_render_snapshot_and_job`, `get_render_job_input`.

**Jobs (`engine/frameflow/jobs/`)**
- `context.py` — `WorkerJobContext`.
- `worker.py` — `JobWorker`.
- `policy.py` — `ErrorClass`, `classify_error`, `AUTO_RETRY_CODES`.
- `lock.py` — `WorkerLock`.
- `chains.py` — `CHAIN_ORDER`, `chain_kinds`, `start_batch`, `render_ready_sources`.
- `batch_status.py` — `refresh_batch_status` (counters/status/revision; review state from M2's `compute_source_review`).
- `recovery.py` — `recover_on_startup`.
- `reuse.py` — `find_reusable_artifact`.
- `cleanup.py` — `CLEANUP_RETENTION_DAYS`, `pinned_artifact_ids`, `plan_cleanup`, `cleanup_handler`, `enqueue_cleanup_if_due`.
- `runtime.py` — `acquire_worker_and_recover_hook`, `start_job_worker_hook`, `stop_job_worker_hook`.

**API**
- `engine/frameflow/api/schemas/render.py`, `api/schemas/jobs.py` — request/response models.
- `api/routes/render.py` (Modify) — `POST /sources/{source_id}/render`, `POST /sources/{source_id}/preview-render`.
- `api/routes/batches.py` (Modify) — `POST /batches/{batch_id}/start`, `POST /batches/{batch_id}/render-ready`.
- `api/routes/jobs.py` (Modify) — `GET /jobs/{job_id}`, `POST /jobs/{job_id}/cancel`, `POST /jobs/{job_id}/retry`.
- `api/deps.py` (Modify) — `get_worker`, `WorkerDep`.
- `api/app.py`, `api/context.py`, `config.py`, `errors.py` (Modify) — see "Additions to shared contract".

**CLI**
- `engine/frameflow/cli.py` — `run_command`, `cleanup_command`.
- `engine/frameflow/__main__.py` (Modify) — `run` and `cleanup` subcommands; `pyproject.toml` (Modify) — `[project.scripts] frameflow = "frameflow.__main__:main"`.

**Tests**
- `tests/engine/conftest.py` (Modify) — M5 fixtures (below).
- `tests/engine/test_render_encoder.py`, `test_render_subtitles.py`, `test_render_plan.py`, `test_render_snapshot.py`, `test_worker.py`, `test_render_execute.py`, `test_chains.py`, `test_api_jobs_render.py`, `test_recovery.py`, `test_cleanup.py`, `test_cli.py`.

M5 fixtures added to `tests/engine/conftest.py` (FFmpeg-dependent tests carry M2's `@pytest.mark.requires_ffmpeg`):

| Fixture | Yields |
|---|---|
| `ffmpeg_tools` (session) | M2 `FfmpegTools` from `resolve_ffmpeg_tools(<settings with FRAMEFLOW_FFMPEG_DIR>)`; `ffmpeg_version(tools)` must be ≥ 7 |
| `make_media` (session) | `(kind: Literal["quadrants","grid","tone","silent_video","rotated"], *, seconds: float, size=(320, 240), audio=True) -> bytes` cached MP4/WAV bytes generated with `lavfi` |
| `render_runtime` | `RenderRuntime(tools=ffmpeg_tools, encoder=EncoderChoice(name="libx264", hardware=False), ffmpeg_version=ffmpeg_version(ffmpeg_tools))` |
| `render_ready_source` | `RenderReadySource(source, segments, voice_artifacts, voice_track, spec)`: `project` source (4 s quadrants clip, registered `source` artifact), active extraction with two segments (0–1500 ms "你好" / "Xin chào", 2000–3500 ms "再见" / "Tạm biệt"), translations complete; voice artifacts and the voice track are built with M4's key functions and recorded with M4's `record_voice_track`, so `check_voice_dependencies(conn, source.id).ready` is True; RenderSpec = `default_render_spec_value()` with target 180×320; bundled font registered |
| `fake_handlers` | `dict[JobKind, JobHandler]` pre-filled with handlers returning `HandlerOutcome("completed")`; tests replace entries |
| `worker` | `JobWorker(app_db, app_data_dir=app_data_dir, resolve_handler=fake_handlers.__getitem__, monotonic=<fake>)`, not started (tests call `run_once`) |
| `job_api_client` | `api_client` whose app context has `worker` set to the `worker` fixture |

---

## Additions to shared contract

- **ErrorCode** (`frameflow/errors.py`, Modify): `RENDER_FAILED` (FFmpeg exited non-zero; 500), `RENDER_OUTPUT_INVALID` (ffprobe validation failed; 500), `ENCODER_UNAVAILABLE` (no candidate encoder passed the probe; 503), `WORKER_LOCKED` (another worker holds the app-data lock; 409; CLI exit 3). Subclasses `RenderFailed`, `RenderOutputInvalid`, `EncoderUnavailable`, `WorkerLocked`. Reused, not redefined (R12): `FFMPEG_UNAVAILABLE`/`FfmpegUnavailable` (M3, 503), `MEDIA_PROBE_FAILED` (M2), `SOURCE_NOT_READY` (M3).
- **No migration** (R13). Render/preview_render jobs store their payload in `jobs.input_json` through M3's `db/repositories/job_inputs.py`: `set_job_input(tx, job_id, {"snapshot_id": <id or None>, "purpose": "final" | "preview"})`. A chain preview job is created with `snapshot_id: None` and its handler writes the snapshot ID with `set_job_input` when it runs (R3). Consumers (M7) read `get_job_input(conn, job_id)["snapshot_id"]`, never `input_snapshot_hash`.
- **`SidecarSettings.run_job_worker: bool = False`** (`config.py`, Modify); `from_env` sets it from `FRAMEFLOW_JOB_WORKER` (default `"1"`; `"0"` disables). Direct construction (tests, CLI) starts no background worker thread.
- **`AppContext.worker: JobWorker | None = None`** and **`AppContext.worker_lock: WorkerLock | None = None`** (`api/context.py`, Modify); **`SHUTDOWN_HOOKS: list[Callable[[AppContext], None]]`** (`api/app.py`, Modify) run in reverse registration order in the lifespan before the Database is closed.
- **STARTUP_HOOKS entries** (R5), appended after M2–M4's entries in this order: `install_render_handlers` (registers `render`, `preview_render`, `cleanup`), `acquire_worker_and_recover_hook` (acquires the worker lock, then runs M2's `RECOVERY_HOOKS` in order, then M5's job/attempt/ProviderRequest recovery; runs none of them without the lock — R18), `start_job_worker_hook`. SHUTDOWN_HOOKS entry: `stop_job_worker_hook`.
- **`JobContext` concrete semantics** (M5's `WorkerJobContext`, R4): `project_root` is always a `Path` — the app-data directory for project-less jobs (`tool_update`, `model_install`, project-less `cleanup`); `work_dir = project_root / attempt.work_path`; children run with `cwd = work_dir`; extra attributes `app_data_dir: Path`, `clock: Clock`.
- `pyproject.toml` console script `frameflow`; `python -m frameflow run|cleanup`.
- Bundled font `engine/frameflow/media/render/fonts/NotoSans-Regular.ttf` (+ `OFL.txt`) included in the wheel (M8 packages it).

### Exports for M7 (R11)

`frameflow.media.render` re-exports, and M7 imports from there (or from the defining module shown):

```python
# frameflow/media/render/subtitles.py
def serialize_ass(segments: Sequence[SnapshotSegment], style: SubtitleStyle, *, play_res: tuple[int, int],
                  font_family: str | None = None) -> str          # source-time events; font_family None -> style.font_family
def serialize_srt(segments: Sequence[SnapshotSegment], *, speed: float) -> str
def serialize_vtt(segments: Sequence[SnapshotSegment], *, speed: float) -> str
def to_output_ms(source_ms: int, speed: float) -> int
# frameflow/media/render/geometry.py
@dataclass(frozen=True)
class RenderGeometry:
    source_width: int; source_height: int
    crop_x: int; crop_y: int; crop_width: int; crop_height: int              # source px, edges rounded outward, even w/h
    output_width: int; output_height: int
    content_x: int; content_y: int; content_width: int; content_height: int  # scaled crop inside the padded output
def resolve_render_geometry(source_width: int, source_height: int, transform: Transform, *, preview: bool = False) -> RenderGeometry
# frameflow/media/render/fonts.py
@dataclass(frozen=True)
class BundledFont: family: str; file_name: str; sha256: str
BUNDLED_FONTS: Mapping[str, BundledFont]          # keyed by family; contains "Noto Sans"
DEFAULT_FONT_FAMILY = "Noto Sans"
def bundled_font_path(family: str) -> Path        # KeyError for an unknown family
# re-exported M1 names (defined in frameflow.domain.render / frameflow.domain.segment, unchanged)
SnapshotSegment; segment_content_hash
```

`play_res` is the FINAL geometry `(resolve_render_geometry(..., preview=False).output_width, ...output_height)`; M7 builds its JASSUB ASS with that same final-resolution call. A reduced rendered preview composites all overlays at final dimensions then downsamples the completed frame; it never changes subtitle coordinate space.

---

## Task 1: Encoder probe and FFmpeg version on M2's tools

**Files:**
- Create: `engine/frameflow/media/render/__init__.py`, `media/render/encoder.py`
- Modify: `engine/frameflow/errors.py` (codes above), `tests/engine/conftest.py` (`ffmpeg_tools`, `make_media`)
- Test: `tests/engine/test_render_encoder.py`

**Interfaces:**
- Consumes: M2 `frameflow.media.tools.FfmpegTools` (`ffmpeg: Path | None`, `ffprobe: Path | None`, `require() -> tuple[Path, Path]`), `resolve_ffmpeg_tools(settings)`; M2 `frameflow.media.probe.probe_media(ffprobe, path, run) -> MediaProbe`; M2 `run_cancellable_subprocess`, `CancelToken`; M3 `FfmpegUnavailable`; M1 `OutputSettings`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class EncoderChoice: name: Literal["h264_videotoolbox", "h264_nvenc", "libx264"]; hardware: bool
  def ffmpeg_version(tools: FfmpegTools) -> str                 # "7.1"; FfmpegUnavailable if missing or major < 7
  def default_encoder_candidates(platform: str = sys.platform) -> tuple[str, ...]
  def select_encoder(tools: FfmpegTools, work_dir: Path, *, candidates: Sequence[str] | None = None) -> EncoderChoice   # EncoderUnavailable
  def encoder_args(choice: EncoderChoice, output: OutputSettings, *, preview: bool) -> list[str]
  ```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_render_encoder.py
def test_ffmpeg_version_requires_tools():
    with pytest.raises(FfmpegUnavailable) as e: ffmpeg_version(FfmpegTools(ffmpeg=None, ffprobe=None))
    assert e.value.code == "FFMPEG_UNAVAILABLE" and e.value.status_code == 503

@pytest.mark.requires_ffmpeg
def test_ffmpeg_version_parses_major(ffmpeg_tools): assert int(ffmpeg_version(ffmpeg_tools).split(".")[0]) >= 7

def test_default_encoder_candidates_per_platform():
    assert default_encoder_candidates("darwin") == ("h264_videotoolbox", "libx264")
    assert default_encoder_candidates("win32") == ("h264_nvenc", "libx264")
    assert default_encoder_candidates("linux") == ("libx264",)

@pytest.mark.requires_ffmpeg
def test_select_encoder_skips_listed_but_failing_encoder(ffmpeg_tools, tmp_path):
    assert select_encoder(ffmpeg_tools, tmp_path, candidates=("h264_nonexistent", "libx264")) == EncoderChoice("libx264", False)

@pytest.mark.requires_ffmpeg
def test_select_encoder_raises_when_none_work(ffmpeg_tools, tmp_path):
    with pytest.raises(EncoderUnavailable): select_encoder(ffmpeg_tools, tmp_path, candidates=("h264_nonexistent",))

def test_select_encoder_env_override(monkeypatch, ffmpeg_tools, tmp_path): ...   # FRAMEFLOW_RENDER_ENCODER=libx264 -> only libx264 probed

def test_encoder_args_preview_is_faster_and_bitrate_honored():
    out = default_render_spec_value().output
    assert encoder_args(EncoderChoice("libx264", False), out, preview=True)[:4] == ["-c:v", "libx264", "-preset", "veryfast"]
    assert "-b:v" in encoder_args(EncoderChoice("h264_videotoolbox", True), out, preview=False)
    assert encoder_args(EncoderChoice("libx264", False), out, preview=False)[-2:] == ["-pix_fmt", "yuv420p"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_render_encoder.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.render`.

- [ ] **Step 3: Implement**

- `ffmpeg_version`: `tools.require()` (`ToolNotInstalled` → re-raise as `FfmpegUnavailable`), run `[ffmpeg, "-version"]` through `run_cancellable_subprocess` with a fresh `CancelToken`, parse `ffmpeg version N.M`; major < 7 → `FfmpegUnavailable`. Cached per ffmpeg path.
- `select_encoder`: for each candidate encode 0.5 s `testsrc2=size=320x240:rate=30` twice, using `encoder_args(choice, default balanced output, preview=True)` and `preview=False` to `work_dir/encprobe-<name>-<purpose>.mp4`; M2 `probe_media` must report h264 for BOTH files; first candidate passing both wins; env `FRAMEFLOW_RENDER_ENCODER` restricts candidates to that one name. `hardware = name != "libx264"`.
- `encoder_args`: libx264 → `["-c:v","libx264","-preset", "veryfast" if preview else {"fast": "veryfast", "balanced": "medium", "quality": "slow"}[output.quality_preset], "-crf", "28" if preview else "20"]` plus `-b:v {kbps}k` only when `output.video_bitrate_kbps` is set; videotoolbox → `["-c:v","h264_videotoolbox","-b:v", f"{kbps or 6000}k"]`; nvenc → `["-c:v","h264_nvenc","-preset", {"fast":"p3","balanced":"p5","quality":"p7"}[output.quality_preset],"-b:v", f"{kbps or 6000}k"]`; preview default bitrate 1500k. Application quality enum is exactly `fast|balanced|quality`; CPU maps as above, NVENC maps `p3|p5|p7`, VideoToolbox uses configured bitrate (defaults 4000|6000|10000 kbps). Never pass an application label directly as an encoder preset. Probe both preview and final args for default balanced. Always end with `-pix_fmt yuv420p`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_render_encoder.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/render engine/frameflow/errors.py tests/engine/conftest.py tests/engine/test_render_encoder.py
git commit -m "feat(render): probe working encoders and FFmpeg version on the shared tools"
```

---

## Task 2: Bundled fonts, ASS serialization and output-time SRT/VTT

**Files:**
- Create: `engine/frameflow/media/render/fonts.py`, `media/render/subtitles.py`, `media/render/fonts/NotoSans-Regular.ttf`, `media/render/fonts/OFL.txt`
- Test: `tests/engine/test_render_subtitles.py`

**Interfaces:**
- Consumes: M1 `SnapshotSegment`, `SubtitleStyle`, `sha256_file`.
- Produces (pure; M7 calls these for JASSUB preview): `BundledFont`, `BUNDLED_FONTS`, `DEFAULT_FONT_FAMILY`, `bundled_font_path`, `to_output_ms`, `ass_color(css: str, *, opacity: float = 1.0) -> str`, `serialize_ass`, `serialize_srt`, `serialize_vtt` (signatures in "Exports for M7").

Decisions the tests do not fully determine:
- ASS carries **source-time** events: it is burned before the speed step, and JASSUB plays it against the source-time video at playback rate s. Only SRT/VTT use output time.
- `to_output_ms = round_half_up(Fraction(source_ms) / Fraction(str(speed)))`.
- ASS times are centiseconds: start = round-half-up(ms/10), end = max(start+1, round-half-up(ms/10)).
- Text from `translated_text`; segments with `translated_text` None/empty are omitted. ASS escaping: `\r\n`/`\n` → `\N`; `\` → `\` + U+2060 (so `\N`, `\h`, `\n` sequences in user text stay literal); `{` → U+FF5B, `}` → U+FF5D (libass treats `{…}` as override blocks; ASS-only, SRT/VTT keep the original characters).
- `[Script Info]`: `ScriptType: v4.00+`, `PlayResX/PlayResY = play_res`, `WrapStyle: 0`, `ScaledBorderAndShadow: yes`, `YCbCr Matrix: TV.709`. One `Style: Default,…` from `SubtitleStyle` (font name = `font_family or style.font_family or DEFAULT_FONT_FAMILY`; alignment numpad 1–9 as stored; margins in px).
- SRT: index from 1, `HH:MM:SS,mmm`, blank lines inside text collapsed to one newline. VTT: `WEBVTT` header, `HH:MM:SS.mmm`, `&`→`&amp;`, `<`→`&lt;`, `>`→`&gt;` (this also neutralizes `-->`).
- `BUNDLED_FONTS = {"Noto Sans": BundledFont("Noto Sans", "NotoSans-Regular.ttf", <sha256 of the committed file>)}`; `bundled_font_path(family)` → `Path(__file__).parent / "fonts" / file_name`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_render_subtitles.py
def seg(i, s, e, vi, zh="中"): return SnapshotSegment(id=f"00000000-0000-4000-8000-00000000000{i}", ordinal=i,
    start_ms=s, end_ms=e, source_text=zh, translated_text=vi, voice_enabled=True, content_hash="0"*64)

@pytest.mark.parametrize("ms,speed,out", [(10_000, 2.0, 5_000), (1_001, 2.0, 501), (1_000, 0.5, 2_000), (333, 1.5, 222)])
def test_to_output_ms(ms, speed, out): assert to_output_ms(ms, speed) == out

def test_srt_and_vtt_use_output_time_at_speed_two():
    segs = [seg(1, 0, 1_500, "Xin chào"), seg(2, 8_000, 10_000, "Tạm biệt")]
    srt = serialize_srt(segs, speed=2.0)
    assert "00:00:00,000 --> 00:00:00,750\nXin chào" in srt and "00:00:04,000 --> 00:00:05,000\nTạm biệt" in srt
    vtt = serialize_vtt(segs, speed=2.0); assert vtt.startswith("WEBVTT\n\n") and "00:00:04.000 --> 00:00:05.000" in vtt

def test_ass_uses_source_time_and_output_play_res():
    ass = serialize_ass([seg(1, 2_000, 3_500, "Xin chào")], default_render_spec_value().subtitle_style, play_res=(1080, 1920))
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    assert "Dialogue: 0,0:00:02.00,0:00:03.50,Default,,0,0,0,,Xin chào" in ass

def test_ass_escapes_override_braces_and_backslashes_but_srt_keeps_them():
    text = 'Anh nói: "{\\b1}đi\\N" C:\\path'
    ass = serialize_ass([seg(1, 0, 1000, text)], STYLE, play_res=(320, 240))
    line = [l for l in ass.splitlines() if l.startswith("Dialogue:")][0]
    assert "{" not in line.split(",,", 1)[1] and "\\b1" not in line.replace("\\\u2060", "")
    assert text in serialize_srt([seg(1, 0, 1000, text)], speed=1.0)

def test_ass_font_family_defaults_to_style_then_bundled(): ...   # style.font_family "" -> "Style: Default,Noto Sans,"
def test_ass_multiline_uses_hard_break(): ...                     # "dòng 1\ndòng 2" -> "dòng 1\\Ndòng 2"
def test_vtt_escapes_markup_and_arrow(): ...                      # "a --> <b>&" -> "a --&gt; &lt;b&gt;&amp;"
def test_untranslated_segments_are_omitted(): ...                 # translated_text None -> no cue; SRT numbering contiguous
def test_ass_color_conversion():
    assert ass_color("#FF8000") == "&H000080FF" and ass_color("#FF800080") == "&H7F0080FF" and ass_color("#000000", opacity=0.5) == "&H80000000"
def test_bundled_fonts_present_hashed_and_licensed():
    f = BUNDLED_FONTS["Noto Sans"]; p = bundled_font_path("Noto Sans")
    assert p.exists() and sha256_file(p) == f.sha256 and (p.parent / "OFL.txt").exists()
    with pytest.raises(KeyError): bundled_font_path("Comic Sans")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_render_subtitles.py -v`
Expected: FAIL — `ImportError: cannot import name 'serialize_ass'`.

- [ ] **Step 3: Implement** `fonts.py` and `subtitles.py` per the decisions; download Noto Sans Regular (OFL) from the official `notofonts` GitHub release once, commit the TTF and `OFL.txt`, include `fonts/*` in the hatch wheel. ASS alpha: `AA = round((1 - opacity*alpha_from_hex) * 255)`. Add the re-exports in `media/render/__init__.py`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_render_subtitles.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/render pyproject.toml tests/engine/test_render_subtitles.py
git commit -m "feat(render): bundle fonts and serialize source-time ASS and output-time SRT/VTT"
```

---

## Task 3: Render geometry, typed render plan and FFmpeg argv compiler

**Files:**
- Create: `engine/frameflow/media/render/geometry.py`, `media/render/plan.py`
- Test: `tests/engine/test_render_plan.py`

**Interfaces:**
- Consumes: Task 1 `EncoderChoice`, `encoder_args`; Task 2 names; M2 `MediaProbe` (`duration_ms`, `video.rotation`, `video.frame_rate`, `display_width`, `display_height`, `audio`, `format_names`); M1 `RenderSnapshotBody`, `Transform`, `NormalizedRect`, `OutputSettings`.
- Produces (pure, no I/O):
  ```python
  @dataclass(frozen=True)
  class PixelRect: x: int; y: int; w: int; h: int
  def rect_to_pixels(rect: NormalizedRect, frame_w: int, frame_h: int) -> PixelRect | None   # outward rounding, intersect, None if empty
  def crop_to_pixels(rect: NormalizedRect | None, frame_w: int, frame_h: int) -> PixelRect   # even w/h; None -> full frame
  def output_rect_to_pixels(rect: NormalizedRect, out_w: int, out_h: int) -> PixelRect
  RenderGeometry; resolve_render_geometry(...)                     # see "Exports for M7"

  # steps, in this exact order in RenderPlan.video_steps
  @dataclass(frozen=True) class OrientationStep: display_w: int; display_h: int; rotation: int   # applied by FFmpeg autorotate
  @dataclass(frozen=True) class MaskStep: rect: PixelRect; mode: Literal["blur", "solid"]; blur_sigma: float | None; fill_rgba: str | None
  @dataclass(frozen=True) class CropStep: rect: PixelRect
  @dataclass(frozen=True) class MirrorStep: pass
  @dataclass(frozen=True) class ScalePadStep: geometry: RenderGeometry
  @dataclass(frozen=True) class SubtitleStep: ass_name: str; fonts_dir: str                      # relative to work_dir
  @dataclass(frozen=True) class WatermarkImageStep: input_index: int; rect: PixelRect; opacity: float
  @dataclass(frozen=True) class WatermarkTextStep: text_file: str; font_file: str; rect: PixelRect; opacity: float
  @dataclass(frozen=True) class PreviewScaleStep: width: int; height: int
  @dataclass(frozen=True) class SpeedStep: speed: float
  VideoStep = OrientationStep | MaskStep | CropStep | MirrorStep | ScalePadStep | SubtitleStep | WatermarkImageStep | WatermarkTextStep | PreviewScaleStep | SpeedStep

  @dataclass(frozen=True)
  class AudioSource: input_index: int; volume: float; role: Literal["original", "background", "vocals", "voice", "silence"]
  @dataclass(frozen=True)
  class RenderInputs:                       # names relative to work_dir; produced by execute.materialize
      source: str; voice_track: str | None; background: str | None; vocals: str | None
      watermark_images: Mapping[str, str]   # watermark id -> file name
      ass_name: str; fonts_dir: str; font_file: str; watermark_text_files: Mapping[str, str]
  @dataclass(frozen=True)
  class RenderPlan:
      input_args: list[list[str]]           # one argv fragment per input, in index order
      video_steps: list[VideoStep]; audio_sources: list[AudioSource]; speed: float
      geometry: RenderGeometry; encoded_width: int; encoded_height: int; source_duration_ms: int; expected_duration_ms: int; preview: bool
      # geometry is always final-resolution; encoded dimensions may be reduced for previews
  def build_render_plan(body: RenderSnapshotBody, *, probe: MediaProbe, inputs: RenderInputs, preview: bool) -> RenderPlan
  def plan_step_names(plan: RenderPlan) -> list[str]        # ["orientation","mask",...,"speed"]
  def compile_ffmpeg_argv(plan: RenderPlan, *, ffmpeg: Path, encoder: EncoderChoice,
                          output: OutputSettings, output_name: str, progress_name: str) -> list[str]
  ```

Decisions:
- **Orientation**: FFmpeg's default input autorotation applies the display matrix first; the plan never passes `-noautorotate`, and all source-space pixel math uses `probe.display_width/height`.
- **Masks**: only `enabled` masks; `rect_to_pixels` floors left/top, ceils right/bottom, intersects the frame; blur → `crop` + `gblur=sigma=<blur_radius>` + `overlay` back at (x, y) (gblur has no minimum-size constraint, unlike boxblur); solid → `drawbox=x:y:w:h:color=0xRRGGBB@<alpha>:t=fill`.
- **Geometry** (`resolve_render_geometry`): resolve crop by `crop_preset`: `custom` requires crop_rect and uses `crop_to_pixels`; `original` uses the full source display frame; `9:16`, `16:9`, `1:1`, `4:5` use a centered largest in-frame crop with the requested ratio. Round each ideal crop dimension to nearest even integer (half upward) and clamp to the largest even in-frame dimension; center with floor offsets. Thus 1920x1080 → `9:16` yields crop 608x1080 at (656,0). A supplied crop_rect is consumed only with `custom`; tests must set that preset. Output uses explicit target_width/height if present, otherwise the resolved even crop dimensions (no undefined None). Content scales inside output preserving aspect and rounds down to even; center with floor offsets. `preview=True` returns a proportional longest-side≤640 output for UI/validation, but `build_render_plan` uses `preview=False` for composition, stores final geometry, and separately sets encoded_width/height from the preview geometry.
- **Scale/pad**: `scale=<content_w>:<content_h>,pad=<out_w>:<out_h>:<content_x>:<content_y>:black,setsar=1`.
- **Subtitles**: `subtitles=filename=<ass_name>:fontsdir=<fonts_dir>` with relative ASCII names; skipped when no segment has translated text.
- **Watermarks**: only `enabled`, positioned with `output_rect_to_pixels` in the output frame; image → input `-loop 1 -i <name>`, `scale=w:h,format=rgba,colorchannelmixer=aa=<opacity>` then `overlay=x:y:eof_action=pass:shortest=1`; text → `drawtext=textfile=<name>:fontfile=<font_file>:fontsize=<round(rect.h*0.8)>:x=<x>:y=<y>:fontcolor=white@<opacity>:borderw=2:bordercolor=black@<opacity>`. Never mirrored (they come after `hflip`).
- **Preview downscale**: after subtitles and all watermarks, add `scale=<encoded_width>:<encoded_height>` only for a reduced preview as `PreviewScaleStep` (step name `preview_scale`, before SpeedStep). Final plan step names stay unchanged; preview tests expect this additional penultimate step. Every pixel style/font/margin/outline is composed at final resolution before this step, preserving final line wrapping and relative size.
- **Speed**: `setpts=PTS/<s>` last in the video chain; audio `atempo=<s>` after the mix (single filter; 0.5–2.0 is in range).
- **Audio**: inputs 0 = source, then voice track, background, vocals, then watermark images. Mix by `audio.music_mode`: `original` → original×`original_volume`; `background_only` → background×`original_volume`; `background_plus_vocals` → background×`original_volume` + vocals×`vocals_volume`; plus voice×`voice_volume` when a voice track is pinned. Source without audio in `original` mode → a `-f lavfi -t <D> -i anullsrc=r=48000:cl=stereo` silence input. Each branch: `aformat=sample_rates=48000:channel_layouts=stereo,volume=<v>,apad,atrim=0:<D/1000>`; `amix=inputs=n:normalize=0:duration=first`; then `atempo`.
- **Argv**: `[ffmpeg, -hide_banner, -nostdin, -n, -progress, <progress_name>, *inputs, -filter_complex, <graph>, -map, [vout], -map, [aout], *encoder_args, -c:a, aac, -b:a, 192k (preview 96k), -movflags, +faststart, -f, mp4, <output_name>]`. Every non-numeric filter-argument value is a fixed relative name chosen by `execute.py`; the compiler asserts each matches `^[A-Za-z0-9_./-]+$` and raises `ValueError` otherwise.
- `expected_duration_ms = to_output_ms(source_duration_ms, speed)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_render_plan.py
def test_rect_to_pixels_rounds_outward_and_clips():
    assert rect_to_pixels(NormalizedRect(x=0.101, y=0.0, width=0.2, height=0.5), 100, 100) == PixelRect(10, 0, 21, 50)
    assert rect_to_pixels(NormalizedRect(x=0.9, y=0.9, width=0.1, height=0.1), 100, 100) == PixelRect(90, 90, 10, 10)

def test_resolve_render_geometry_crop_scale_pad():
    t = default_render_spec_value().transform.model_copy(update={"crop_preset": "custom", "crop_rect": NormalizedRect(x=0.0, y=0.0, width=0.5, height=1.0),
                                                                  "target_width": 180, "target_height": 320})
    g = resolve_render_geometry(320, 240, t)
    assert (g.crop_x, g.crop_y, g.crop_width, g.crop_height) == (0, 0, 160, 240)
    assert (g.output_width, g.output_height) == (180, 320) and g.content_width % 2 == 0 and g.content_height % 2 == 0
    assert g.content_x == (180 - g.content_width) // 2

def test_resolve_render_geometry_preview_caps_longest_side():   # target 1080x1920 preview -> output 360x640
def test_default_geometry_uses_even_source_dimensions(): ...
def test_named_9_16_crop_1920x1080_is_centered_608x1080(): ...
def test_preview_uses_full_resolution_ass_then_downscales_without_rewrap(): ...
def test_balanced_final_cpu_args_encode_successfully(): ... # real 0.5s ffmpeg encode, no invalid balanced preset
def test_crop_is_even(): ...                                    # crop width 0.333 of 320 -> even width

def test_filter_order_is_fixed(snapshot_body_all_features, probe_320x240, inputs_all):
    plan = build_render_plan(snapshot_body_all_features, probe=probe_320x240, inputs=inputs_all, preview=False)
    assert plan_step_names(plan) == ["orientation", "mask", "mask", "crop", "mirror", "scale_pad",
                                     "subtitles", "watermark_image", "watermark_text", "speed"]

def test_disabled_masks_and_watermarks_are_dropped(...): ...
def test_compiled_graph_orders_filters_and_applies_speed_once(...):
    argv = compile_ffmpeg_argv(plan, ffmpeg=Path("ffmpeg"), encoder=EncoderChoice("libx264", False), output=OUT,
                               output_name="render.partial.mp4", progress_name="progress.txt")
    g = argv[argv.index("-filter_complex") + 1]
    idx = [g.index(t) for t in ("gblur", "drawbox", "crop=", "hflip", "scale=", "subtitles=", "overlay=", "drawtext=", "setpts=PTS/2")]
    assert idx == sorted(idx) and g.count("setpts=") == 1 and g.count("atempo=2") == 1
    assert "-n" in argv and argv[-1] == "render.partial.mp4"

def test_graph_contains_no_absolute_path_or_user_text(...):
    # project root "Dự án thử", watermark text 'a:b\\c"d' -> graph contains neither the root path nor the watermark text
def test_compile_rejects_unsafe_relative_name(...):
    with pytest.raises(ValueError): compile_ffmpeg_argv(replace(plan, video_steps=[SubtitleStep("a:b.ass", "fonts")]), ...)

@pytest.mark.parametrize("mode,roles", [
    ("original", ["original", "voice"]), ("background_only", ["background", "voice"]),
    ("background_plus_vocals", ["background", "vocals", "voice"])])
def test_audio_sources_by_music_mode(mode, roles, ...): assert [a.role for a in plan.audio_sources] == roles

def test_no_source_audio_uses_silence_input(...)    # probe.audio == () and mode original -> roles ["silence","voice"], argv has "anullsrc"
def test_no_voice_track_mixes_only_music(...)       # inputs.voice_track None -> no "voice" role
def test_expected_duration_divides_by_speed(...)    # 10_000 ms, speed 2.0 -> 5_000
def test_rotated_source_uses_display_dims_for_masks(...)  # probe display 240x320 rotation 90; mask x 0..0.5 -> PixelRect(0, 0, 120, 320)
```

Module-local helpers build `snapshot_body_all_features` (blur + solid masks, crop 9:16, mirror, image + text watermarks, speed 2.0, target 180×320) with `make_snapshot_body(...)`, `probe_320x240` with M2's `MediaProbe`, and `inputs_all`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_render_plan.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `geometry.py` and `plan.py` per the decisions (graph labels `[v0]…[vout]`, `[a0]…[aout]`); add `RenderGeometry`/`resolve_render_geometry` to the package re-exports.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_render_plan.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/render tests/engine/test_render_plan.py
git commit -m "feat(render): resolve render geometry and compile the typed plan in the fixed filter order"
```

---

## Task 4: RenderSnapshot creation and the render job input

**Files:**
- Create: `engine/frameflow/services/render.py`
- Modify: `tests/engine/conftest.py` (`render_ready_source`)
- Test: `tests/engine/test_render_snapshot.py`

**Interfaces:**
- Consumes: M1 repositories (`get_source_video_for_project`, `get_extraction`, `get_extraction_config`, `list_active_segments`, `get_render_spec`, `list_artifacts`, `get_artifact`, `insert_artifact`, `insert_render_snapshot`), `create_job`, `enqueue_job`, `validate_active_segments`, `sha256_json`, `sha256_file`, `resolve_project_path`, `DependenciesStale`, `RevisionConflict`; M3 `set_job_input`, `get_job_input`; M4 `check_voice_dependencies(conn, source_video_id) -> VoiceDependencyReport` (`ready`, `voice_artifacts: dict[segment_id, VoiceArtifact]`, `missing_segment_ids`, `overflow_segment_ids`, `voice_track: Artifact | None`), `get_voice_track(conn, source_video_id) -> VoiceTrackRef | None`, `voice_track_config_hash` (M4-owned per R8; M5 does not define it); Task 2 `BUNDLED_FONTS`, `bundled_font_path`, `DEFAULT_FONT_FAMILY`.
- Produces:
  ```python
  RenderPurpose = Literal["final", "preview"]
  BUNDLED_FONT_STEP = "bundled_font"
  @dataclass(frozen=True)
  class RenderJobInput: snapshot_id: str | None; purpose: RenderPurpose
  def get_render_job_input(conn, job_id: str) -> RenderJobInput | None     # parses get_job_input; None for non-render jobs
  @dataclass(frozen=True)
  class PreparedRenderInputs: bundled_font: Artifact
  def ensure_bundled_font_artifact(db: Database, project: Project, family: str = DEFAULT_FONT_FAMILY) -> Artifact   # copies once per project (outside any tx)
  def prepare_render_inputs(db: Database, project: Project) -> PreparedRenderInputs
  def build_snapshot_body(conn, *, project: Project, source_id: str, expected_editor_revision: int,
                          voice_artifact_ids: Sequence[str] | None, prepared: PreparedRenderInputs,
                          renderer: Mapping[str, str]) -> RenderSnapshotBody   # RevisionConflict | DependenciesStale | NotFound
  def create_render_snapshot_and_job(tx, *, project: Project, source_id: str, expected_editor_revision: int,
                                     voice_artifact_ids: Sequence[str] | None, purpose: RenderPurpose,
                                     prepared: PreparedRenderInputs, renderer: Mapping[str, str]) -> tuple[RenderSnapshot, Job]
      # build body, insert snapshot, create_job(kind=render|preview_render, input_snapshot_hash=snapshot.canonical_sha256),
      # set_job_input(job.id, {"snapshot_id": snapshot.id, "purpose": purpose}), enqueue_job — all in tx
  ```

Dependency rules for `build_snapshot_body` (each failure adds to `affected_ids`; any → `DependenciesStale(affected_ids)`; expected revision mismatch → `RevisionConflict(current_revision, current_active_extraction_id)` checked first, read-only, no bump):
- the source's ready `source` Artifact (by `source_video_id`, kind `source`) → else the source id;
- `active_extraction_id` set → else `"active_extraction"`; `validate_active_segments(segments, duration_ms)` must pass → else the offending segment ids;
- per active segment: `translated_text` non-empty and `translation_status` in (`complete`, `context_stale`) → else segment id; if `voice_enabled`: `review_status != "needs_review"` (unacknowledged overflow or other review flags block until the user approves/edits/disables voice) → else segment id;
- voice: `report = check_voice_dependencies(conn, source_id)`; `missing_segment_ids + overflow_segment_ids` → affected; if any voice-enabled segment exists: `report.voice_track` not None, `get_voice_track(conn, source_id)` exists with `stale is False` and `artifact_id == report.voice_track.id` → else `"voice_track"`. Explicit `voice_artifact_ids` must equal `{v.id for v in report.voice_artifacts.values()}` → else each mismatching id (unknown/foreign ids included). Pinned voice artifacts = `report.voice_artifacts` (their Artifact rows must be `ready`);
- RenderSpec exists → else `"render_spec"`; expected_editor_revision CAS is against SourceVideo only. RenderSpec.revision records its last editor save and need not equal current editor_revision (R19). Every referenced font/watermark artifact ready and in this project → else its id;
- `background_only` requires a ready background artifact, allows vocals_artifact_id=None and pins only the background; `background_plus_vocals` requires both ready stems. Missing mode-required stem → `"separation"`. `original` pins no separation stems.
- `assets` = referenced font/watermark artifacts plus `prepared.bundled_font` (always pinned; used when `subtitle_style.font_artifact_id` is None); `renderer = {"renderer_version": RENDERER_VERSION, "ffmpeg_version": <ffmpeg_version(tools)>}`.
- The body copies segment id/ordinal/timing/texts/voice_enabled/content_hash into `SnapshotSegment`s.

All reads in `build_snapshot_body` run on `tx.conn` when called from `create_render_snapshot_and_job`, so the status checks and the snapshot insert are one transaction (cleanup marks artifacts stale in its own `IMMEDIATE` transaction; Task 10).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_render_snapshot.py
def test_snapshot_and_job_created_atomically(app_db, project, render_ready_source):
    r = render_ready_source; prepared = prepare_render_inputs(app_db, project)
    with app_db.transaction() as tx:
        snap, job = create_render_snapshot_and_job(tx, project=project, source_id=r.source.id, expected_editor_revision=r.source.editor_revision,
                                                   voice_artifact_ids=None, purpose="final", prepared=prepared, renderer=RENDERER)
    assert job.kind == "render" and job.state == "queued" and job.input_snapshot_hash == snap.canonical_sha256
    assert get_render_job_input(app_db.connection(), job.id) == RenderJobInput(snapshot_id=snap.id, purpose="final")
    assert get_job_input(app_db.connection(), job.id) == {"snapshot_id": snap.id, "purpose": "final"}
    assert [s.id for s in snap.body.segments] == [s.id for s in r.segments]
    assert {p.artifact_id for p in snap.body.voice_artifacts} == {v.artifact_id for v in r.voice_artifacts}
    assert snap.body.voice_track.artifact_id == r.voice_track.id

def test_wrong_editor_revision_is_conflict_and_creates_nothing(...)   # RevisionConflict details current_revision; no snapshot, no job rows
def test_missing_voice_is_dependencies_stale_with_ids(...):
    # set_voice_artifact_status(tx, [r.voice_artifacts[1].id], "stale")
    # DependenciesStale; affected_ids contains r.segments[1].id and "voice_track"; no rows inserted
def test_stale_voice_track_ref_blocks(...)                            # M4 mark_voice_track_stale -> affected ["voice_track"]
def test_overflow_segment_blocks_until_voice_disabled(...):
    # segment review_status needs_review -> DependenciesStale [seg id]; voice_enabled False on all segments -> succeeds with voice_track None
def test_context_stale_translation_does_not_block(...)
def test_background_attachment_revision_bump_does_not_stale_renderspec(...): ...
def test_existing_music_stream_background_without_vocals_can_render(...): ...
def test_separated_music_mode_requires_ready_stems(...)              # music_mode background_only, no separation ids -> affected ["separation"]
def test_explicit_voice_ids_must_match_current_voices(...)           # one id from another project -> affected [that id]
def test_bundled_font_copied_once_per_project(app_db, make_project):
    p = make_project(); a = ensure_bundled_font_artifact(app_db, p); b = ensure_bundled_font_artifact(app_db, p)
    assert a.id == b.id and a.kind == "font" and a.producer_step == "bundled_font" and a.sha256 == BUNDLED_FONTS["Noto Sans"].sha256
def test_get_render_job_input_none_for_other_kinds(...)              # extract job -> None
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_render_snapshot.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.services.render`.

- [ ] **Step 3: Implement** `services/render.py` and the `render_ready_source` fixture (generates and registers media with `make_artifact`, inserts extraction/segments/voice rows through M1 repositories, builds voice and voice-track artifacts with M4's key functions/`voice_track_config_hash` and calls M4's `record_voice_track`).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_render_snapshot.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services/render.py tests/engine
git commit -m "feat(render): create immutable render snapshots and jobs atomically with dependency checks"
```

---

## Task 5: FIFO worker, JobContext implementation and outcome application

**Files:**
- Create: `engine/frameflow/jobs/context.py`, `jobs/worker.py`, `jobs/policy.py`, `jobs/batch_status.py`
- Modify: `tests/engine/conftest.py` (`fake_handlers`, `worker`)
- Test: `tests/engine/test_worker.py`

**Interfaces:**
- Consumes: M2 `frameflow.jobs.handlers` (`CancelToken` with `cancel()`, `JobCancelled`, `HandlerOutcome`, `HandlerResult`, `JobContext`, `JobHandler`, `get_handler` (LookupError if none), `run_handler(handler, ctx) -> HandlerResult`); M2 `run_cancellable_subprocess(argv, *, cancel, timeout_s, env, cwd)`; M2 `compute_source_review(conn, source) -> SourceReview` (`state` in `pending|processing|ready|needs_attention|failed`, `reasons`); M1 `next_queued_job`, `start_attempt`, `transition_job`, `checkpoint_job`, `retry_job`, `get_job`, `get_project`, `get_source_video`, `list_sources_by_batch`, `get_batch`, `update_batch`, `resolve_project_path`, `redact`.
- Produces:
  ```python
  # jobs/context.py
  @dataclass
  class WorkerJobContext:                                  # satisfies JobContext (R4)
      db: Database; job: Job; attempt: JobAttempt; project_root: Path; work_dir: Path; cancel: CancelToken
      app_data_dir: Path; clock: Clock
      def progress(self, fraction: float, message: str) -> None: ...      # checkpoint_job, throttled ≤ 1/s; ValueError outside 0..1
      def run_subprocess(self, argv: list[str], *, timeout_s: float | None = None,
                         env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]: ...
          # run_cancellable_subprocess(argv, cancel=self.cancel, timeout_s=..., env=..., cwd=self.work_dir)

  # jobs/policy.py
  ErrorClass = Literal["retryable", "needs_user_action", "terminal"]
  AUTO_RETRY_CODES: frozenset[ErrorCode] = frozenset({ErrorCode.SIDECAR_INTERRUPTED, ErrorCode.DATABASE_BUSY})
  def classify_error(code: str | None) -> ErrorClass | None

  # jobs/batch_status.py
  def refresh_batch_status(tx, batch_id: str) -> Batch       # one update_batch call (revision += 1)

  # jobs/worker.py
  class JobWorker:
      def __init__(self, db: Database, *, app_data_dir: Path, resolve_handler: Callable[[JobKind], JobHandler] = handlers.get_handler,
                   clock: Clock | None = None, monotonic: Callable[[], float] = time.monotonic,
                   poll_interval_s: float = 0.5) -> None: ...
      def run_once(self) -> bool: ...                       # False when nothing queued
      def run_until_idle(self, *, until: Callable[[], bool] | None = None, timeout_s: float | None = None) -> None: ...
      def start(self) -> None: ...                          # background thread (caller holds the WorkerLock)
      def stop(self, *, timeout_s: float = 10.0) -> None: ...
      def wake(self) -> None: ...
      def request_cancel(self, job_id: str) -> None: ...    # under _current_lock, cancel matching token; no DB access
      @property
      def current_job_id(self) -> str | None: ...
      # Constructor creates threading.Lock() as _current_lock; publish/read/clear _current use that lock.
      # Every path after token publication (including preflight/database/path errors) clears only the matching
      # attempt in an outer finally. Database failure before dispatch never invokes a handler; leave recovery state.
  ```

`run_once` algorithm:

```
with db.transaction() as tx:       # BEGIN IMMEDIATE; selection AND start are atomic
    job = next_queued_job(tx.conn); if None: return False
    job, attempt = start_attempt(tx, job.id); refresh batch of job's source if any
# If a claim is lost/rejected before the transaction wins (e.g. future repository CAS), treat
# InvalidStateTransition/claim mismatch as no work and continue polling, never kill the worker.
token = CancelToken()
with self._current_lock: self._current = (job.id, attempt.id, token)
# Close claim-commit -> token-publication cancellation gap. Request cancellation before publication
# is detected by this fresh read; after publication request_cancel sees/cancels this same token.
with db.read() as conn:
    current = get_job(conn, job.id)
    if current.state != running or current.active_attempt_id != attempt.id: token.cancel()
    project = get_project(conn, job.project_id) if job.project_id else None
if token.is_cancelled():
    with self._current_lock: clear _current only if its attempt.id still equals attempt.id
    return True  # durable cancel already won; never resolve/invoke handler or create a subprocess
root = Path(project.root_path) if project else app_data_dir          # R4
try: work_dir = resolve_project_path(root, attempt.work_path); work_dir.mkdir(parents=True, exist_ok=False)
except OSError/FrameFlowError -> clear matching _current under lock; apply HandlerResult("failed", INTERNAL_ERROR or e.code, ...); return True
try: handler = resolve_handler(job.kind)
except LookupError: result = HandlerResult("failed", INTERNAL_ERROR, f"no handler for {job.kind}", None)
else: result = run_handler(handler, ctx)                    # M2 maps JobCancelled/FrameFlowError/other exceptions
finally:
    with self._current_lock: clear _current only if its attempt.id still equals attempt.id
if self._stopping: return True                              # leave running; startup recovery handles it
apply_result(job.id, attempt.id, result)
```

`apply_result` (one transaction, decision BEFORE transition): re-read the job; if `state != running` or `active_attempt_id != attempt.id` → do nothing (cancel already won; unresolved ledger rows still gate M1 retry/send). Otherwise query `list_unresolved_provider_requests(tx.conn, job_id=job.id)` across ALL attempts. If any exist, replace the result with `waiting_review/PROVIDER_OUTCOME_UNKNOWN`, regardless of surfaced error (`DATABASE_BUSY` included), and prohibit automatic retry. Map attempt state using R26: cancelled→cancelled, completed→completed, failed→failed; waiting_review→outcome_unknown for PROVIDER_OUTCOME_UNKNOWN, failed for SPEND_CAP_REACHED/SPEND_PRICE_UNKNOWN/SPEND_LIMIT_UNSET, otherwise completed (including TTS_OVERFLOW and EXTRACTION_REPLACEMENT_PENDING). Only then call `transition_job(... result.state, attempt_state=..., error_detail=redact(...), output_artifact_id=...)`. Auto-retry is allowed only if the resulting job failed with a code in AUTO_RETRY_CODES, attempts remain AND the all-attempt unresolved query is empty; `retry_job(... acknowledge_possible_charge=False)` clears active_attempt_id (R27). Finally refresh the source's batch. A DB error while applying state is retried as the SAME state-application operation, never another handler/provider invocation; leave Job running for startup recovery if persistence cannot finish. `classify_error`: AUTO_RETRY_CODES→retryable; SOURCE_AUTH_REQUIRED, SOURCE_RATE_LIMITED, SPEND_*, PROVIDER_OUTCOME_UNKNOWN, DEPENDENCIES_STALE, ARTIFACT_MISSING, ENCODER_UNAVAILABLE, FFMPEG_UNAVAILABLE, MODEL_NOT_INSTALLED→needs_user_action; other codes→terminal; None→None.

`refresh_batch_status(tx, batch_id)` (R7: M5 owns counters/status/revision, M2 owns the review derivation): unchanged when batch status is `created` or `cancelled`; else take `compute_source_review(tx.conn, s).state` for every source of the batch, ignoring `pending`: any `processing` → `running`; else any `needs_attention` → `needs_review`; else all `failed` → `failed`; else → `completed` (sets `completed_at` once). `completed_count` = ready, `failed_count` = failed. Always one `update_batch` call, so every member job transition bumps `Batch.revision` and the job event carries the new `batch_revision` plus nullable `source_video_id` copied from the job (R24). Export this exact helper from `frameflow.jobs.batch_status`; M7 calls it in the SAME editor-save transaction after review-state-changing mutations (review status, deletion, active extraction or voice enablement), not only worker outcomes (R23).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_worker.py
def test_run_once_returns_false_when_queue_empty(worker): assert worker.run_once() is False

def test_fifo_order_across_two_projects(app_db, worker, fake_handlers, make_project, make_job):
    seen = []; fake_handlers["extract"] = lambda ctx: (seen.append(ctx.job.id), HandlerOutcome("completed"))[1]
    p1, p2 = make_project(), make_project()
    jobs = [make_job(project_id=p.id, state="queued") for p in (p1, p2, p1, p2)]
    while worker.run_once(): pass
    assert seen == [j.id for j in jobs]

def test_context_has_absolute_work_dir_created_per_attempt(app_db, worker, fake_handlers, make_job, project_root):
    got = {}; fake_handlers["extract"] = lambda ctx: (got.update(wd=ctx.work_dir, root=ctx.project_root), HandlerOutcome("completed"))[1]
    j = make_job(state="queued"); worker.run_once()
    assert got["root"] == project_root and got["wd"] == project_root / "work" / j.id / "attempt-1" and got["wd"].is_dir()

def test_project_less_job_runs_under_app_data(...)   # tool_update -> project_root == app_data_dir; work_dir app_data_dir/work/<id>/attempt-1
def test_subprocess_runs_in_work_dir(...)            # handler runs [python, -c, "import os;print(os.getcwd())"] -> stdout == work_dir

@pytest.mark.parametrize("outcome,state,attempt_state", [
    (HandlerOutcome("completed"), "completed", "completed"),
    (HandlerOutcome("waiting_review", error_code=ErrorCode.EXTRACTION_REPLACEMENT_PENDING), "waiting_review", "completed"),
    (HandlerOutcome("waiting_review", error_code=ErrorCode.SPEND_CAP_REACHED), "waiting_review", "failed"),
    (HandlerOutcome("waiting_review", error_code=ErrorCode.PROVIDER_OUTCOME_UNKNOWN), "waiting_review", "outcome_unknown"),
    (HandlerOutcome("failed", error_code=ErrorCode.SOURCE_UNAVAILABLE), "failed", "failed")])
def test_outcome_applied_with_attempt_state(outcome, state, attempt_state, ...)

def test_exceptions_map_to_failed_codes(...):
    # ArtifactMissing -> failed ARTIFACT_MISSING; RuntimeError("secret-xyz") -> failed INTERNAL_ERROR, error_detail lacks "secret-xyz"
def test_missing_handler_fails_job_with_internal_error(...)
def test_late_outcome_after_cancel_is_not_applied(app_db, worker, fake_handlers, make_job):
    def h(ctx):
        with app_db.transaction() as tx: cancel_job(tx, ctx.job.id)      # user cancel lands mid-run
        return HandlerOutcome("completed")
    fake_handlers["extract"] = h; j = make_job(state="queued"); worker.run_once()
    job = get_job(app_db.connection(), j.id); assert job.state == "cancelled" and job.output_artifact_id is None
    assert [a.state for a in list_job_attempts(app_db.connection(), j.id)] == ["cancelled"]

def test_request_cancel_kills_child_tree(app_db, worker, fake_handlers, make_job):
    # handler runs ctx.run_subprocess([sys.executable, SPAWNER, pidfile]) (child spawns a sleeping grandchild);
    # Timer after 0.5 s: cancel_job (tx) + worker.request_cancel(j.id) -> run_once returns within 5 s;
    # job cancelled; child and grandchild pids gone (psutil)
def test_progress_is_throttled_to_one_checkpoint_per_second(...)  # 10 calls at fake t=0..0.9 -> 1 checkpoint; t=1.0 -> 2
def test_concurrent_cancel_between_selection_and_start_does_not_stop_worker(...): ...
def test_cancel_after_claim_before_token_publication_does_not_invoke_handler(...): ...
    # Barrier after start_attempt commit, before _current publication: cancel_job + request_cancel (no token yet).
    # Resume -> fresh DB state check cancels token; handler spy untouched, no child, worker processes next queued job.
def test_cancel_after_token_publication_before_handler_is_seen(...): ...
    # Barrier after recheck; cancel route cancels published token; run_handler precheck refuses invocation.
def test_databasebusy_after_paid_response_blocks_automatic_retry(...): ...
def test_cancelled_job_with_unresolved_request_stays_cancelled_and_requires_ack(...): ...
def test_waiting_review_attempt_mapping_matches_R26(...): ... # compare M4 finish_like_worker fixture parity; unknown->outcome_unknown; SPEND trio->failed; TTS_OVERFLOW->completed
def test_auto_retry_requeues_retryable_failure_until_max_attempts(...):
    # handler raises DatabaseBusy each time, max_attempts=2 -> after 2 run_once: state failed, attempts == 2, queue empty
def test_completed_job_enqueues_next_and_worker_runs_it(...)      # chain of 2 via next_job_id -> both completed
def test_batch_status_follows_compute_source_review(...):
    # parametrize: processing -> running; one needs_attention -> needs_review; all failed -> failed; ready+failed -> completed (1/1)
def test_batch_revision_bumped_on_member_transition_and_carried_in_event(app_db, publisher, ...):
    # run one job of a batch source -> last state_changed event.batch_revision == get_batch(...).revision
```

`SPAWNER` is `tests/fixtures/processes/spawn_grandchild.py` (create it: spawns `python -c "import time; time.sleep(60)"`, writes its pid to the given file, sleeps 60).

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_worker.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.jobs.worker`.

- [ ] **Step 3: Implement** `context.py`, `policy.py`, `batch_status.py`, `worker.py` per the algorithm. `start()` runs `while not stopping: try run_once(); if idle wait(poll_interval_s); except claim-race/DatabaseBusy: log redacted diagnostic and wait before retry; except unexpected worker infrastructure error: log, retain recoverable running state, report unhealthy worker and continue bounded polling rather than silently exiting`. Handler exceptions remain mapped by run_handler, not swallowed. `stop()` sets stopping, calls `cancel()` on the current token (M2's runner kills the child tree), joins.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_worker.py tests/engine/test_jobs_service.py tests/engine/test_job_handlers.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/jobs tests/engine/conftest.py tests/engine/test_worker.py tests/fixtures/processes
git commit -m "feat(jobs): add single FIFO worker implementing the job handler contract"
```

---

## Task 6: Render execution and render/preview_render handlers

**Files:**
- Create: `engine/frameflow/media/render/execute.py`, `media/render/manifest.py`, `media/render/handlers.py`, `engine/frameflow/jobs/reuse.py`
- Modify: `tests/engine/conftest.py` (`render_runtime`)
- Test: `tests/engine/test_render_execute.py`

**Interfaces:**
- Consumes: Tasks 1–5; M2 `probe_media`, `resolve_ffmpeg_tools`, `register_handler`; M3 `get_job_input`, `set_job_input`, `FfmpegUnavailable`; M1 `get_render_snapshot`, `insert_render_snapshot`, `get_artifact`, `insert_artifact`, `check_attempt_fence`, `resolve_project_path`, `resolve_existing_project_file`, `sha256_file`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class RenderRuntime: tools: FfmpegTools; encoder: EncoderChoice | None; ffmpeg_version: str | None
      # None fields: discovery failed at startup; handlers then fail jobs with FFMPEG_UNAVAILABLE / ENCODER_UNAVAILABLE
  @dataclass(frozen=True)
  class RenderResult: video: Artifact; subtitles: list[Artifact]; manifest: Artifact | None; reused: bool
  def run_render(ctx: JobContext, runtime: RenderRuntime, snapshot: RenderSnapshot, *, purpose: RenderPurpose) -> RenderResult
  def build_output_manifest(snapshot: RenderSnapshot, *, voices: Sequence[VoiceArtifact], encoder: EncoderChoice,
                            ffmpeg_version: str, outputs: Mapping[str, str]) -> dict[str, object]
  def find_reusable_artifact(conn, project_id: str, *, kind: ArtifactKind, path: str | None = None,
                             producer_config_hash: str | None = None, project_root: Path) -> Artifact | None   # ready + file present with same size
  def render_config_hash(snapshot: RenderSnapshot, purpose: str) -> str   # sha256_json({snapshot hash, purpose, RENDERER_VERSION})
  def make_render_handler(runtime: RenderRuntime) -> JobHandler
  def make_preview_render_handler(runtime: RenderRuntime) -> JobHandler
  def install_render_handlers(ctx: AppContext) -> None
      # STARTUP_HOOKS entry (R5): runtime from resolve_ffmpeg_tools(ctx.settings) + ffmpeg_version + select_encoder
      # (failures logged, fields None); register_handler(render, preview_render, cleanup);
      # ctx.probes.set_selected_encoder_probe(lambda: runtime.encoder and runtime.encoder.name)
  ```

`run_render` steps (each a checkpoint via `ctx.progress`):
1. **Runtime check**: `runtime.ffmpeg_version is None` → `FfmpegUnavailable`; `runtime.encoder is None` → `EncoderUnavailable`.
2. **Verify pins**: for `source_artifact`, every `voice_artifacts`, `voice_track`, `assets`, `separation` entry: `get_artifact` must exist in this project, `status == "ready"`, `resolve_existing_project_file` must succeed and `sha256_file == pinned.sha256` → else `ArtifactMissing` (job fails `ARTIFACT_MISSING`, no substitution).
3. **Reuse**: search ready render by `render_config_hash` in this project (both final and preview, with purpose included), not the new attempt path. Validate video, all required sidecars and canonical snapshot artifact (same size/hash, file present). Repair missing/unregistered snapshot JSON from the immutable DB body BEFORE returning. A complete result returns `reused=True` without another render/promotion. If registered output/sidecar bytes are missing or stale, mark only affected artifacts stale and regenerate the entire result into a NEW attempt-qualified directory; never reuse/overwrite registered paths. Target is `previews/<snapshot_id>/<attempt-number>/video.mp4` or `outputs/<source_id>/<snapshot_id>/<attempt-number>/video.mp4`.
4. **Materialize** into `ctx.work_dir` (fixed ASCII names): `subtitles/vi.ass` (`serialize_ass`, `play_res=(final_geometry.output_width, final_geometry.output_height)` with final_geometry resolved using preview=False), `fonts/<artifact_id>.ttf` copies of pinned fonts, `wm-<watermark_id>.txt` (UTF-8 text), `wm-<watermark_id>.<ext>` image copies, `voice-track.wav`, `background.wav`, `vocals.wav`, `source.<ext>` as a hard link or copy of the pinned source (never a path into `sources/`). `ctx.cancel.raise_if_cancelled()` between copies.
5. **Probe** `source.<ext>` with M2 `probe_media(ffprobe, path, ctx.run_subprocess)`; build plan; compile argv with `output_name="render.partial.mp4"`, `progress_name="progress.txt"`.
6. **Run** `ctx.run_subprocess(argv)` while a daemon thread tails `progress.txt` (`out_time_us`) and calls `ctx.progress(min(out_time/expected, 0.99), "rendering")`; non-zero exit → write the redacted stderr tail to `ffmpeg.log` in work_dir and raise `RenderFailed` (detail = last 2 KiB, redacted). `JobCancelled` → unlink `render.partial.mp4` (only that file) and re-raise.
7. **Validate** `render.partial.mp4` with `probe_media`: `format_names` contains `mp4`, video codec `h264` with `(display_width, display_height) == (plan.encoded_width, plan.encoded_height)`, one audio stream `aac`, `|duration_ms - expected_duration_ms| <= max(100, ceil(2000 / frame_rate))` → else `RenderOutputInvalid`.
8. **Finalize** (final purpose also writes `vi.srt`, `vi.vtt` via `serialize_srt/vtt(speed)` and `manifest.json` into work_dir first): create the target dir; for each file: target path is a registered artifact → `RenderFailed("output exists")` (overwrite protection; unreachable when step 3 reuse applies); an unregistered file at the target (crash between rename and registration) is replaced, since snapshot directories are written only by this snapshot's job; `os.replace(work file, target)`.
9. **Register** in one transaction: `check_attempt_fence(tx.conn, job_id=ctx.job.id, attempt_id=ctx.attempt.id, input_snapshot_hash=ctx.job.input_snapshot_hash)`, then `insert_artifact` for video (`kind="render"`, `producer_step="render"` or `"preview_render"`, `producer_config_hash=render_config_hash`), `subtitle` ×2, `manifest`. A fence rejection leaves the files (cache) and re-raises.
10. `ensure_snapshot_artifact(ctx, snapshot) -> Artifact` writes canonical body to attempt staging, verifies any existing registered snapshot hash/path, atomically publishes `P/snapshots/<snapshot_id>.json` when absent and inserts/reuses its Artifact in a fenced transaction. Called BEFORE successful completion on BOTH fresh and reuse paths. Never overwrite a different registered snapshot. An unregistered crash leftover with correct bytes is adopted; wrong unregistered bytes are replaced. Result is not considered complete until video, required sidecars and snapshot artifact all exist. A crash after video registration is repaired by step 3 without re-encoding.

Handlers: render handler → `get_render_job_input(conn, ctx.job.id).snapshot_id` → `get_render_snapshot` → `run_render(…, purpose="final")` → `HandlerOutcome("completed", output_artifact_id=video.id)`. Preview handler: if the input's `snapshot_id` is None (chain job), first `prepare_render_inputs`, then one transaction: `build_snapshot_body(tx.conn, expected_editor_revision=<current>, voice_artifact_ids=None, …)`, `insert_render_snapshot`, `set_job_input(tx, job.id, {"snapshot_id": snap.id, "purpose": "preview"})` (R3); `DependenciesStale` → `HandlerOutcome("waiting_review", error_code=ErrorCode.DEPENDENCIES_STALE, error_detail=<affected ids>)`. The chain job's `input_snapshot_hash` stays the chain hash (Task 7); the fence in step 9 uses `ctx.job.input_snapshot_hash`.

Manifest keys (exact): `schema_version` (1), `snapshot_id`, `snapshot_sha256`, `source` (`artifact_id`, `sha256`), `extraction_id`, `editor_revision`, `segments` (`id`, `content_hash`), `voices` (`artifact_id`, `sha256`, `provider`, `model`, `voice`), `voice_track`, `fonts`, `images`, `separation`, `speed` (`factor`, `source_duration_ms`, `output_duration_ms`), `renderer` (`renderer_version`, `ffmpeg_version`, `encoder`), `outputs` (file name → sha256). No settings, keys or cookies.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_render_execute.py  (requires_ffmpeg; libx264; tiny generated media; each test < 20 s)
def enqueue_and_run(app_db, worker, project, src, purpose="final"): ...   # prepare + create_render_snapshot_and_job, then worker.run_once()

def test_final_render_produces_validated_outputs(app_db, worker_with_render, project, project_root, render_ready_source, ffmpeg_tools):
    snap, job = enqueue_and_run(...)
    job = get_job(app_db.connection(), job.id); assert job.state == "completed"
    out = project_root / "outputs" / render_ready_source.source.id / snap.id / "1"
    assert {p.name for p in out.iterdir()} == {"video.mp4", "vi.srt", "vi.vtt", "manifest.json"}
    m = json.loads((out / "manifest.json").read_text()); assert m["snapshot_sha256"] == snap.canonical_sha256 and "outputs" in m
    assert not list((project_root / "work" / job.id / "attempt-1").glob("*.partial.*"))

def test_queued_render_uses_snapshot_after_edits(app_db, worker_with_render, project, project_root, render_ready_source):
    snap, job = enqueue(...)                       # not run yet
    # edit segment 0 translated text "Đã sửa" + style font_size + speed 2.0 through cas_editor_revision/update_segment/upsert_render_spec
    worker_with_render.run_once()
    srt = (project_root / "outputs" / src.id / snap.id / "1" / "vi.srt").read_text()
    assert "Xin chào" in srt and "Đã sửa" not in srt and "00:00:01,500" in srt   # original text and speed 1.0 timing

def test_speed_two_halves_duration_and_srt(...)   # speed 2.0, 4 s source -> duration 2000±100 ms; SRT cue 2 starts 00:00:01,000
def test_combined_geometry_on_labelled_quadrants(...):
    # source "quadrants": TL red, TR green, BL blue, BR white (320x240); crop right half, mirror, solid black mask over TR (source space),
    # image watermark (left half black / right half white PNG) at output top-left 0.25x0.1, speed 2, target 160x240.
    # decode the middle frame (`-frames:v 1 -f rawvideo -pix_fmt rgb24`) and assert: TR region black (mask before crop/mirror);
    # former BR (white) appears bottom-left (mirror); watermark left half dark / right half bright (not mirrored); duration ≈ 2000 ms
def test_rotated_source_mask_lands_in_display_coordinates(...):
    # "rotated" source (coded 320x240 + display rotation 90 -> display 240x320); solid black mask over the top half (normalized);
    # target 240x320: top-half pixels black, bottom half not
def test_render_unicode_root_and_hostile_text(...):
    # project root "Dự án thử" (fixture default); translated text 'Nói: "{\\b1}a\\N" C:\\x --> <b>'; text watermark 'a:b\\c"d'
    # job completed; vi.srt contains the exact text; work-dir vi.ass has no '{'; the -filter_complex value has no root path
def test_no_original_audio_renders_with_voice(...)        # silent_video source -> completed, output has audio
def test_missing_separation_artifact_fails_snapshot(...)  # background_only with no stems -> DependenciesStale at enqueue (no job)
def test_deleted_watermark_image_fails_render_with_artifact_missing(...)  # unlink asset after enqueue -> failed ARTIFACT_MISSING, no outputs dir
def test_missing_voice_segment_file_fails_with_artifact_missing(...)
def test_long_subtitle_line_renders(...)                  # 400-char translated text -> completed
def test_cancel_kills_ffmpeg_tree_and_removes_only_partial_output(...):
    # 30 s source; once progress > 0: cancel_job tx + worker.request_cancel; run_once returns < 10 s; no ffmpeg descendant alive (psutil);
    # work dir keeps subtitles/vi.ass, has no render.partial.mp4; no outputs dir; job cancelled
def test_retry_after_crash_between_rename_and_register(...):
    # monkeypatch insert_artifact to raise CrashForTest on the first video registration -> run_once raises;
    # transition the job failed/SIDECAR_INTERRUPTED via the service + retry_job; run_once -> completed;
    # exactly one render artifact for the target path; file is a valid mp4
def test_registered_output_is_never_overwritten(...):
    # second render job with the same {"snapshot_id"} input -> reused=True, file mtime unchanged
def test_crash_after_video_registration_repairs_snapshot_before_reuse(...): ...
def test_missing_registered_output_regenerates_under_new_attempt_path(...): ...
def test_preview_render_writes_preview_only(...)          # previews/<snapshot>/<attempt-number>/video.mp4 longest side <= 640; no outputs dir; no SRT
def test_chain_preview_writes_snapshot_id_when_it_runs(...):
    # preview job with input {"snapshot_id": None, "purpose": "preview"} -> completed; get_job_input(...)["snapshot_id"] is the new snapshot
def test_chain_preview_with_stale_voice_waits_for_review(...)   # waiting_review DEPENDENCIES_STALE; snapshot_id stays None
def test_unavailable_runtime_fails_with_code(...)         # RenderRuntime(ffmpeg_version=None) -> failed FFMPEG_UNAVAILABLE
def test_manifest_has_no_secrets(...)                     # register_secret("sk-x"); manifest lacks it and lacks "api_key"
```

`worker_with_render` = `worker` fixture with `fake_handlers["render"] = make_render_handler(render_runtime)` and the same for `preview_render`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_render_execute.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.render.execute`.

- [ ] **Step 3: Implement** `execute.py`, `manifest.py`, `handlers.py`, `jobs/reuse.py` per the steps above; append `install_render_handlers` to `STARTUP_HOOKS` in `api/app.py` after the M2–M4 entries.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_render_execute.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/render engine/frameflow/jobs/reuse.py engine/frameflow/api/app.py tests/engine/conftest.py tests/engine/test_render_execute.py
git commit -m "feat(render): execute snapshot renders with validation, atomic rename and cancellation"
```

---

## Task 7: Preset auto-run chains and batch start / render-ready services

**Files:**
- Create: `engine/frameflow/jobs/chains.py`
- Test: `tests/engine/test_chains.py`

**Interfaces:**
- Consumes: M1 `create_job`, `enqueue_job`, `get_batch_for_project`, `list_sources_by_batch`, `list_jobs`, `update_batch`, `InvalidStateTransition`; M2 `source_job_input_hash(kind, source)`, `compute_source_review`; M3 `create_separate_job(tx, *, source_video_id, policy, model_id=None, music_stream_index=None, next_job_id=None)`, `create_chain_extract_job(tx, *, source_video_id, next_job_id)`, `set_job_input`; M4 `create_translate_job(tx, *, source, segment_refs=None, next_job_id=None)`, `create_tts_job(tx, *, source, segment_refs=None, next_job_id=None)`; Task 4 `prepare_render_inputs`, `create_render_snapshot_and_job`; Task 5 `refresh_batch_status`.
- Produces:
  ```python
  CHAIN_ORDER: tuple[JobKind, ...] = ("download", "proxy", "separate", "extract", "translate", "tts", "preview_render")
  def chain_kinds(applied_preset: Preset | None, *, source_status: SourceStatus) -> list[JobKind]
  @dataclass(frozen=True)
  class StartedSource: source_id: str; job_ids: list[str]
  @dataclass(frozen=True)
  class SkippedSource: source_id: str; reason: Literal["failed_import", "already_running"]
  @dataclass(frozen=True)
  class BatchStartResult: batch: Batch; started: list[StartedSource]; skipped: list[SkippedSource]
  def start_batch(tx, *, batch_id: str, project_id: str) -> BatchStartResult        # NotFound | InvalidStateTransition
  @dataclass(frozen=True)
  class RenderReadyItem: source_id: str; snapshot_id: str | None; job_id: str | None; error_code: str | None; affected_ids: list[str]
  def render_ready_sources(db: Database, *, project: Project, batch_id: str, renderer: Mapping[str, str],
                           source_ids: Sequence[str] | None = None) -> list[RenderReadyItem]
  ```

Decisions:
- `chain_kinds`: `auto_run_until` = `none` or no preset → `["download"]`; `extracted` → up to `extract`; `voiced` → up to `tts`; `preview_rendered` → up to `preview_render`. `separate` only if `separation in (auto, required)` **and** `render_spec_defaults.audio.music_mode != "original"` (canonical wording). `proxy` is always included after `download` (R17; M2's proxy handler completes with no artifact when the source plays natively). `download` is omitted when `source_status == "downloaded"` (then `proxy` heads the chain).
- Job creation per kind, built last-to-first so each `next_job_id` is known, all in `created` state: `download`/`proxy` → `create_job(kind, project_id, source_video_id, input_snapshot_hash=source_job_input_hash(kind, source), next_job_id=…)`; `separate` → M3 `create_separate_job(policy=applied_preset.separation)`; `extract` → M3 `create_chain_extract_job`; `translate`/`tts` → M4 factories with `segment_refs=None` (scope resolved at run time); `preview_render` → `create_job(kind="preview_render", input_snapshot_hash=sha256_json({"chain": 1, "batch_id", "source_id", "kind": "preview_render"}), next_job_id=None)` then `set_job_input(tx, job.id, {"snapshot_id": None, "purpose": "preview"})`. Only the head is enqueued.
- `start_batch`: batch must be `created` → else `InvalidStateTransition`. Per source: `source_status == "failed"` → skipped `failed_import`; any job for the source in `queued`/`running`/`waiting_review` → skipped `already_running`; otherwise build its chain. Then `update_batch(status="running", started_at=tx.now_iso)` and `refresh_batch_status` (all skipped → `failed`).
- Chain stop: M1's `transition_job` only enqueues `next_job_id` on `completed`; `waiting_review`/`failed` leave downstream jobs in `created`, and a later successful user retry of the stopped job resumes the chain.
- `render_ready_sources`: for each requested (or every) source of the batch whose `compute_source_review(conn, source).state == "ready"` (R7): `prepare_render_inputs` (outside tx), then one transaction per source reading `editor_revision` in that tx and calling `create_render_snapshot_and_job(purpose="final")`. `DependenciesStale`/`RevisionConflict` → item with `error_code`/`affected_ids`; other sources continue. Requested sources that are not ready → item `error_code="DEPENDENCIES_STALE"`, `affected_ids=[source_id]`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_chains.py
@pytest.mark.parametrize("until,expected", [
    ("none", ["download"]), ("extracted", ["download", "proxy", "extract"]),
    ("voiced", ["download", "proxy", "extract", "translate", "tts"]),
    ("preview_rendered", ["download", "proxy", "extract", "translate", "tts", "preview_render"])])
def test_chain_kinds_stop_at_auto_run_until(until, expected, make_preset): ...

def test_chain_includes_separate_only_when_music_mode_needs_it(make_preset): ...  # (auto, background_only) yes; (required, original) no; (off, background_only) no
def test_downloaded_source_starts_at_proxy(...)
def test_start_batch_links_chain_and_enqueues_only_first(app_db, project, batch_with_preset_and_two_sources):
    with app_db.transaction() as tx: r = start_batch(tx, batch_id=b.id, project_id=project.id)
    for s in r.started:
        jobs = [get_job(conn, j) for j in s.job_ids]
        assert [j.next_job_id for j in jobs[:-1]] == s.job_ids[1:] and jobs[-1].next_job_id is None
        assert [j.state for j in jobs] == ["queued"] + ["created"] * (len(jobs) - 1)
        assert get_job_input(conn, jobs[-1].id) == {"snapshot_id": None, "purpose": "preview"}
    assert r.batch.status == "running" and r.batch.started_at is not None

def test_chain_uses_owner_factories(...)                 # extract job == create_chain_extract_job shape; translate/tts carry M4 inputs
def test_start_batch_twice_is_invalid_transition(...)    # second call -> InvalidStateTransition (409)
def test_failed_import_rows_are_skipped(...)              # source_status failed -> skipped failed_import; other source started
def test_full_chain_runs_to_preview_and_source_is_ready(app_db, worker, fake_handlers, ...):
    # all fakes complete -> every job completed in CHAIN_ORDER; compute_source_review ready; batch completed, completed_count 2
def test_chain_stops_on_waiting_review_for_that_source_only(...):
    # source A extract -> waiting_review; source B completes -> A's downstream jobs stay created; batch needs_review
def test_failure_after_translation_marks_source_failed(...):
    # tts fake fails (ValidationFailed) -> preview stays created; counts completed 1 / failed 1; batch completed
def test_retry_of_stopped_job_resumes_chain(...)          # retry waiting_review extract, fake completes -> translate queued then runs
def test_all_failed_batch_is_failed(...)
def test_render_ready_creates_one_snapshot_per_ready_source(...):
    # two ready sources, one needs_attention -> 2 items with job ids, 1 item DEPENDENCIES_STALE
def test_render_ready_dependency_failure_does_not_abort_others(...)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_chains.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.jobs.chains`.

- [ ] **Step 3: Implement** `chains.py` per the decisions.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_chains.py tests/engine/test_worker.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/jobs/chains.py tests/engine/test_chains.py
git commit -m "feat(jobs): build preset auto-run chains and bulk render of ready sources"
```

---

## Task 8: M5 API routes (render, preview-render, batch start/render-ready, jobs)

**Files:**
- Create: `engine/frameflow/api/schemas/render.py`, `api/schemas/jobs.py`
- Modify: `api/routes/render.py`, `api/routes/batches.py`, `api/routes/jobs.py`, `api/deps.py`, `api/context.py` (`worker`, `worker_lock` fields), `tests/engine/conftest.py` (`job_api_client`)
- Test: `tests/engine/test_api_jobs_render.py`

**Interfaces:**
- Consumes: M1 `ProjectDep`, `DbDep`, `ContextDep`, `ERROR_RESPONSES`, `ApiModel`, `get_job_visible_to_project`, `get_batch_for_project`, `get_source_video_for_project`, `cancel_job`, `retry_job`, `list_job_attempts`, `get_artifact_for_project`; M2 `resolve_ffmpeg_tools`; Tasks 1, 4–7.
- Produces (routes, all sync `def`, `responses=ERROR_RESPONSES`, require `X-FrameFlow-Project`):

| Route | Request | Response | Errors |
|---|---|---|---|
| `POST /sources/{source_id}/render` | `RenderEnqueueRequest{expected_editor_revision: int, voice_artifact_ids: list[UUIDStr] \| None = None}` | 202 `RenderEnqueueResponse{snapshot_id, job_id, job_revision}` | 404, 409 `REVISION_CONFLICT`/`DEPENDENCIES_STALE` (details.affected_ids), 422, 503 `FFMPEG_UNAVAILABLE` |
| `POST /sources/{source_id}/preview-render` | same | 202 same (job kind `preview_render`) | same |
| `POST /batches/{batch_id}/start` | — | 200 `BatchStartResponse{batch_id, batch_revision, status, started: [{source_id, job_ids}], skipped: [{source_id, reason}]}` | 404, 409 `INVALID_STATE_TRANSITION` |
| `POST /batches/{batch_id}/render-ready` | `RenderReadyRequest{source_ids: list[UUIDStr] \| None = None}` | 200 `RenderReadyResponse{batch_id, results: [{source_id, snapshot_id, job_id, error_code, affected_ids}]}` | 404 |
| `GET /jobs/{job_id}` | — | 200 `JobView` | 404 |
| `POST /jobs/{job_id}/cancel` | — | 200 `JobView` | 404, 409 `INVALID_STATE_TRANSITION` |
| `POST /jobs/{job_id}/retry` | `RetryRequest{acknowledge_possible_charge: bool = False}` | 200 `JobView` | 404, 409 `ACKNOWLEDGEMENT_REQUIRED`/`INVALID_STATE_TRANSITION` |

```python
class JobAttemptView(ApiModel): id: str; attempt_number: int; state: JobAttemptStateField; started_at: str; finished_at: str | None; error_code: str | None
class ArtifactView(ApiModel): id: str; kind: ArtifactKindField; path: str; sha256: str; size_bytes: int; status: ArtifactStatusField
class JobView(ApiModel):
    id: str; project_id: str | None; source_video_id: str | None; kind: JobKindField; state: JobStateField; step: str
    revision: int; attempts: int; max_attempts: int; active_attempt_id: str | None; next_job_id: str | None
    queue_position: int | None; error_code: str | None; error_detail: str | None; error_class: str | None
    output_artifact: ArtifactView | None; snapshot_id: str | None; attempt_history: list[JobAttemptView]
    created_at: str; started_at: str | None; finished_at: str | None; updated_at: str
def get_worker(request: Request) -> JobWorker | None      # ctx.worker
WorkerDep = Annotated[JobWorker | None, Depends(get_worker)]
```

Rules: render/preview call `prepare_render_inputs` before the transaction; `renderer` uses `ffmpeg_version(resolve_ffmpeg_tools(settings))` cached on first use (`FfmpegUnavailable` → 503 envelope). Every mutating route registers `tx.after_commit(worker.wake)` when a worker is present; cancel registers `tx.after_commit(lambda: worker.request_cancel(job_id))` and calls `refresh_batch_status` in the same tx; retry calls `refresh_batch_status` too. `JobView.error_detail` passes through `redact()`; `snapshot_id` from `get_render_job_input` (None for other kinds).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_api_jobs_render.py
def test_render_enqueue_returns_snapshot_and_job(job_api_client, project_headers, render_ready_source):
    r = job_api_client.post(f"/sources/{src.id}/render", json={"expected_editor_revision": src.editor_revision}, headers=project_headers)
    assert r.status_code == 202 and set(r.json()) == {"snapshot_id", "job_id", "job_revision"}
    j = job_api_client.get(f"/jobs/{r.json()['job_id']}", headers=project_headers).json()
    assert j["kind"] == "render" and j["state"] == "queued" and j["snapshot_id"] == r.json()["snapshot_id"]

def test_render_enqueue_stale_dependencies_409(...)   # stale voice -> 409 DEPENDENCIES_STALE, details.affected_ids lists the segment
def test_render_enqueue_revision_conflict_409(...)    # expected 99 -> 409 REVISION_CONFLICT, details.current_revision
def test_render_other_project_source_404(...)
def test_preview_render_enqueues_preview_job(...)     # body {"expected_editor_revision": n} only -> 202
def test_batch_start_and_second_start_conflict(...)   # 200 then 409 INVALID_STATE_TRANSITION
def test_render_ready_returns_per_source_results(...)
def test_cancel_running_job_signals_worker(job_api_client, ...):
    # running job, worker spy -> 200 state cancelled, active_attempt_id None; spy.request_cancel(job_id) called after commit
def test_cancel_completed_job_409(...)
def test_retry_outcome_unknown_requires_ack(...)      # no body -> 409 ACKNOWLEDGEMENT_REQUIRED; {"acknowledge_possible_charge": true} -> queued
def test_job_without_project_visible_under_any_project(...)   # tool_update job -> 200
def test_job_view_error_detail_redacted(...)
def test_openapi_contains_m5_routes(app): ...         # paths present; JobView, RenderEnqueueResponse, BatchStartResponse exported
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_jobs_render.py -v`
Expected: FAIL — 404/405 for the routes.

- [ ] **Step 3: Implement** the schemas, routes, `get_worker`, `AppContext.worker`/`worker_lock`; regenerate TS types.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_jobs_render.py tests/engine/test_api_projects.py -v && make api-types && git diff --stat apps/desktop/src/lib/api/schema.d.ts`
Expected: all passed; `schema.d.ts` updated with the new schemas.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api tests/engine apps/desktop/src/lib/api/schema.d.ts
git commit -m "feat(api): add render, batch start/render-ready and job control routes"
```

---

## Task 9: Startup recovery, worker lock and worker lifecycle in the sidecar

**Files:**
- Create: `engine/frameflow/jobs/recovery.py`, `jobs/runtime.py`, `jobs/lock.py`
- Modify: `engine/frameflow/config.py` (`run_job_worker`), `api/app.py` (`SHUTDOWN_HOOKS`; append the M5 hooks)
- Test: `tests/engine/test_recovery.py`

**Interfaces:**
- Consumes: M1 `recover_provider_requests_on_startup`, `RecoveryResult`, `list_unresolved_provider_requests`, `list_jobs`, `transition_job`, `retry_job`, `reconcile_project_artifacts`, `list_projects`, `STARTUP_HOOKS`; M2 `frameflow.jobs.handlers.RECOVERY_HOOKS: list[Callable[[AppContext], None]]` (R18; M2 registers `scrub_credentials_hook` and `mark_interrupted_downloads`, M3 registers `fail_interrupted_extractions` there, not in STARTUP_HOOKS); Tasks 5, 6, 10. RECOVERY_HOOKS fix their own domain rows; M5 fixes Job/JobAttempt/ProviderRequest rows.
- Produces:
  ```python
  @dataclass(frozen=True)
  class StartupRecovery: interrupted_job_ids: list[str]; requeued_job_ids: list[str]; outcome_unknown_job_ids: list[str]
                         provider: RecoveryResult
  def recover_on_startup(db: Database) -> StartupRecovery
  class WorkerLock:                               # exclusive OS lock on <app-data>/worker.lock
      def __init__(self, app_data_dir: Path) -> None: ...
      def acquire(self) -> None: ...              # WorkerLocked if held by another process
      def release(self) -> None: ...
  def acquire_worker_and_recover_hook(ctx: AppContext) -> None   # STARTUP_HOOKS
  def start_job_worker_hook(ctx: AppContext) -> None             # STARTUP_HOOKS, last entry
  def stop_job_worker_hook(ctx: AppContext) -> None              # SHUTDOWN_HOOKS
  ```

`recover_on_startup` (one write transaction; no file I/O):
1. `res = recover_provider_requests_on_startup(tx)`.
2. For every job in `running`: if ANY attempt of this job has an unresolved ProviderRequest (`sent`/`outcome_unknown`, acknowledged_at IS NULL; after step 1) → `transition_job(waiting_review, attempt_state="outcome_unknown", error_code=PROVIDER_OUTCOME_UNKNOWN)`; else → `transition_job(failed, attempt_state="failed", error_code=SIDECAR_INTERRUPTED)` and, if `attempts < max_attempts`, `retry_job(...)` (re-queued at the FIFO tail; the next attempt gets a new number and work dir and may reuse validated artifacts through each handler's reuse check).
3. `refresh_batch_status` for each affected batch.

`acquire_worker_and_recover_hook`: try `WorkerLock(app_data_dir).acquire()`; on `WorkerLocked` log and return (another live worker owns the queue; no credential-temp scrub, RECOVERY_HOOKS entry or M5 recovery runs, `ctx.worker_lock` stays None). Otherwise store it in `ctx.worker_lock`, run every `RECOVERY_HOOKS` entry in list order with `ctx` (R18; an exception in one is logged with a diagnostic ID and the next still runs), then run `recover_on_startup`, then delete `*.partial.*` files only inside the work dirs of the interrupted attempts, `reconcile_project_artifacts(db, p)` for each project (no hash verification) and `enqueue_cleanup_if_due` per project (Task 10). `start_job_worker_hook`: only when `ctx.settings.run_job_worker` and `ctx.worker_lock` is held → `ctx.worker = JobWorker(ctx.db, app_data_dir=…, clock=ctx.clock)`, `ctx.worker.start()`. `stop_job_worker_hook`: `ctx.worker.stop()` (cancels the current token, M2's runner kills the child tree; state stays `running` for the next startup's recovery), then `ctx.worker_lock.release()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_recovery.py
@pytest.mark.parametrize("kind", ["download", "proxy", "separate", "extract", "translate", "tts", "render", "preview_render"])
def test_restart_at_every_stage_requeues_local_interruption(app_db, make_job, kind):
    j = make_job(kind=kind, state="running", max_attempts=3)
    r = recover_on_startup(app_db)
    job = get_job(app_db.connection(), j.id)
    assert j.id in r.interrupted_job_ids and job.state == "queued" and job.active_attempt_id is None
    assert list_job_attempts(app_db.connection(), j.id)[0].error_code == "SIDECAR_INTERRUPTED"

def test_interrupted_job_at_max_attempts_stays_failed(...)
def test_sent_provider_request_becomes_outcome_unknown_and_job_waits(app_db, make_job):
    j = make_job(kind="translate", state="running")   # reserve + mark_provider_request_sent on its active attempt
    r = recover_on_startup(app_db)
    job = get_job(...); assert job.state == "waiting_review" and job.error_code == "PROVIDER_OUTCOME_UNKNOWN"
    assert r.outcome_unknown_job_ids == [j.id] and list_job_attempts(...)[0].state == "outcome_unknown"
    assert next_queued_job(app_db.connection()) is None        # nothing resent automatically
def test_prepared_request_released_job_requeued(...)          # prepared -> not_sent; job failed -> queued
def test_queued_and_waiting_jobs_untouched(...)
def test_recovery_updates_batch_status(...)
def test_failure_during_render_then_restart_completes(app_db, worker_with_render, ...):
    # render job left running (start_attempt then "crash"), recover, run_once -> completed with attempt_number 2
def test_worker_lock_is_exclusive_across_processes(app_data_dir):
    WorkerLock(app_data_dir).acquire()
    r = subprocess.run([sys.executable, "-c", f"from frameflow.jobs.lock import WorkerLock; from pathlib import Path; WorkerLock(Path({str(app_data_dir)!r})).acquire()"])
    assert r.returncode != 0
def test_recovery_skipped_without_worker_lock(app_context, make_job, app_data_dir):
    j = make_job(state="running"); held = subprocess.Popen(<child holding WorkerLock(app_data_dir) for 10 s>)
    acquire_worker_and_recover_hook(app_context)
    assert app_context.worker_lock is None and get_job(app_context.db.connection(), j.id).state == "running"
def test_recovery_hooks_run_under_lock_before_job_recovery(app_context, make_job, monkeypatch):
    calls = []; j = make_job(state="running")
    def recording(ctx): calls.append(("hook", get_job(ctx.db.connection(), j.id).state))   # still running -> ran before M5 recovery
    monkeypatch.setattr(handlers, "RECOVERY_HOOKS", [recording])
    acquire_worker_and_recover_hook(app_context)
    assert calls == [("hook", "running")] and get_job(app_context.db.connection(), j.id).state == "queued"
def test_recovery_hooks_not_run_without_lock(app_context, monkeypatch, app_data_dir):
    calls = []; monkeypatch.setattr(handlers, "RECOVERY_HOOKS", [lambda ctx: calls.append("hook")])
    held = subprocess.Popen(<child holding WorkerLock(app_data_dir) for 10 s>)
    acquire_worker_and_recover_hook(app_context)
    assert calls == [] and app_context.worker_lock is None
def test_failing_recovery_hook_does_not_skip_the_rest(...)    # first hook raises -> second hook and M5 recovery still run
def test_worker_not_started_when_disabled(app_context): ...   # run_job_worker False -> ctx.worker None after both hooks
def test_sidecar_process_runs_queued_job(spawn_sidecar, ...):  # FRAMEFLOW_JOB_WORKER=1 real sidecar; a queued cleanup job completes within 10 s
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_recovery.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.jobs.recovery`.

- [ ] **Step 3: Implement** `recovery.py`, `lock.py` (POSIX `fcntl.flock(LOCK_EX | LOCK_NB)`, Windows `msvcrt.locking(LK_NBLCK)` on byte 0; file kept open while held), `runtime.py`, the `SidecarSettings` field, `SHUTDOWN_HOOKS`, and append the hooks after `install_render_handlers`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_recovery.py tests/engine/test_sidecar_process.py tests/engine/test_config.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/jobs engine/frameflow/config.py engine/frameflow/api/app.py engine/frameflow/api/context.py tests/engine/test_recovery.py
git commit -m "feat(jobs): recover interrupted jobs under a worker lock and run the worker in the sidecar"
```

---

## Task 10: Cleanup with snapshot, editor and extraction reference checks

**Files:**
- Create: `engine/frameflow/jobs/cleanup.py`
- Test: `tests/engine/test_cleanup.py`

**Interfaces:**
- Consumes: M1 `list_artifacts`, `mark_artifacts_stale`, `list_render_snapshots`, `list_jobs`, `list_job_attempts`, `get_extraction`, `list_active_segments`, `list_voice_artifacts`, `get_render_spec`, `create_job`, `enqueue_job`, `resolve_project_path`; M3 `get_job_input`; M4 `get_voice_track`; Task 4 `get_render_job_input`.
- Produces:
  ```python
  CLEANUP_RETENTION_DAYS = 7
  def pinned_artifact_ids(conn, project_id: str) -> set[str]
  @dataclass(frozen=True)
  class CleanupPlan: artifact_ids: list[str]; files: list[str]       # project-relative
  def plan_cleanup(tx, project: Project, *, now: datetime) -> CleanupPlan   # marks the planned artifacts stale in tx
  def cleanup_handler(ctx: JobContext) -> HandlerOutcome
  def enqueue_cleanup_if_due(tx, project_id: str) -> Job | None       # none queued and none completed in the last 24 h
  ```

Rules:
- **Pinned** (never deleted): every artifact in a `RenderSnapshot` body that is (a) referenced through `get_render_job_input(...).snapshot_id` by a render/preview job in `created`/`queued`/`running`/`waiting_review`, (b) the snapshot of a ready final `render` artifact (retained output), or (c) the newest preview snapshot per source; the active extraction's `result_artifact_id`; per source's editor state: RenderSpec font/watermark artifacts, ready VoiceArtifacts of active segments, the voice track from M4's `get_voice_track` (and the newest ready `voice_track`), separation artifacts, `source`/`proxy`/`thumbnail` artifacts; extraction results of `waiting_review` extract jobs (replacement review).
- **Deletable registered artifacts** (older than retention, not pinned): `render` artifacts with `producer_step == "preview_render"`; `voice_track` artifacts. They are marked `stale` in the planning transaction (so a concurrent snapshot creation sees them as not ready) and their files deleted after commit. Rows are never deleted.
- **Deletable unregistered files**: files under `work/<job>/attempt-<n>/` of attempts that are not active, whose job is `completed`/`failed`/`cancelled`, finished more than retention ago, and whose project-relative path is not a registered artifact path.
- Never touches `sources/`, `outputs/`, `assets/`, `snapshots/`, or any kind not listed above. Every path goes through `resolve_project_path` before deletion; symlinks are unlinked, never followed.
- The `cleanup` job is project-scoped (`project_id` set, `source_video_id` NULL); `cleanup_handler` returns `completed` with no output artifact.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_cleanup.py
def test_snapshot_pinned_voice_track_survives_cleanup(app_db, project, render_ready_source, frozen_clock, ...):
    # enqueue render (queued); register a newer voice_track so the pinned one is no longer current
    # frozen_clock.advance(8 * 86_400_000); run the cleanup job via the worker -> pinned voice_track file exists, status ready
def test_unpinned_old_preview_deleted_and_marked_stale(...)
def test_latest_preview_kept(...)
def test_active_extraction_and_editor_assets_kept(...)
def test_terminal_attempt_scratch_files_deleted_but_registered_files_kept(...)
def test_active_or_recent_attempt_dirs_untouched(...)
def test_cleanup_never_touches_sources_outputs_assets(...)
def test_snapshot_creation_after_cleanup_plan_sees_stale(...):
    # plan_cleanup marks an old voice_track stale; create_render_snapshot_and_job pinning it -> DependenciesStale ["voice_track"]
def test_symlinked_work_dir_not_followed(...)              # work/<job>/attempt-1 -> symlink outside; outside file survives
def test_enqueue_cleanup_if_due_is_idempotent(...)          # twice -> one job
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_cleanup.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.jobs.cleanup`.

- [ ] **Step 3: Implement** `cleanup.py` (`plan_cleanup` inside one `IMMEDIATE` transaction; directory walking for unregistered files happens before it on a read connection and is re-checked against the registered-path set inside it).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_cleanup.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/jobs/cleanup.py tests/engine/test_cleanup.py
git commit -m "feat(jobs): add reference-checked cleanup that never removes pinned artifacts"
```

---

## Task 11: Headless `frameflow run` CLI

**Files:**
- Create: `engine/frameflow/cli.py`
- Modify: `engine/frameflow/__main__.py` (subcommands `run`, `cleanup`), `pyproject.toml` (`[project.scripts]`)
- Test: `tests/engine/test_cli.py`

**Interfaces:**
- Consumes: M1 `SidecarSettings`, `AppContext`, `Database`, `EventPublisher`, `SystemClock`, `CapabilityProbes`, `STARTUP_HOOKS`, `SHUTDOWN_HOOKS`, `list_projects`, `insert_project`, `list_presets`, `configure_logging`; M2 `SourceInput(kind: Literal["url","file"], value: str)`, `create_batch_from_inputs(db, *, project, inputs, preset_id, app_data_dir, disabled_platforms) -> IntakeResult`, `compute_source_review`; Tasks 5–10.
- Produces:
  ```python
  def default_worker_factory(ctx: AppContext) -> JobWorker
      # return JobWorker(ctx.db, app_data_dir=ctx.settings.app_data_dir, clock=ctx.clock)
  def build_cli_context(app_data_dir: Path) -> AppContext          # same construction as create_app(context=None); run_job_worker=False
  def run_command(argv: Sequence[str], *, stdout: TextIO = sys.stdout,
                  worker_factory: Callable[[AppContext], JobWorker] | None = None) -> int
  def cleanup_command(argv: Sequence[str], *, stdout: TextIO = sys.stdout) -> int
  ```
  CLI: `frameflow run --project <dir> --preset <name> [--app-data <dir>] [--render-ready] [--timeout-s N] <url-or-file>...`; `frameflow cleanup --project <dir> [--app-data <dir>]`. Default app-data: `FRAMEFLOW_APP_DATA`, else the platform directory used by the desktop app.

Flow of `run_command`: parse → `ctx = build_cli_context(app_data)` → run every `STARTUP_HOOKS` entry in order (R5: migrations, M2–M4 handler registration, `install_render_handlers`, `acquire_worker_and_recover_hook` — which runs M2's `RECOVERY_HOOKS` and M5 recovery only if it gets the lock (R18); `start_job_worker_hook` is a no-op because `run_job_worker` is False) → if `ctx.worker_lock is None` print "another FrameFlow worker (desktop app or CLI) is running" to stderr, exit 3 → project by resolved root path, else `insert_project(name=<dir name>)` creating the directory if missing (`PROJECT_ROOT_INVALID` → exit 2) → preset by exact name (missing → exit 2 listing available names) → inputs mapped to `SourceInput(kind="url" if value starts with "http://" or "https://" else "file", value=…)` → `create_batch_from_inputs(..., disabled_platforms=ctx.settings.disabled_platforms)` (rejected/duplicate items printed) → `start_batch` → `worker = (worker_factory or default_worker_factory)(ctx)`; `worker.run_until_idle(until=<no job of this batch's sources is queued or running>)` → print one line per source `<source_ref>\t<review state>\t<reasons>` from `compute_source_review` → with `--render-ready`: `render_ready_sources(...)`, run until idle, print `<source_ref>\trendered\t<P/outputs/.../video.mp4>` or the error → run `SHUTDOWN_HOOKS` (releases the lock) → exit `1` if any source is `failed` or any requested render failed, else `0` (needs_attention sources are reported, exit 0). `KeyboardInterrupt` → `cancel_job` + `request_cancel` for the current job, print "cancelled", run shutdown hooks, exit 130.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_cli.py   (fake handlers for download/proxy/extract/translate/tts via worker_factory; real render)
def test_cli_runs_chain_and_prints_per_source_status(tmp_path, app_data_dir, make_preset, ...):
    out = io.StringIO()
    code = run_command(["--project", str(tmp_path / "Dự án"), "--preset", "Douyin 9:16", "--app-data", str(app_data_dir),
                        str(clip_a), str(clip_b)], stdout=out, worker_factory=fake_worker_factory)
    assert code == 0 and out.getvalue().count("\tready") == 2

def test_cli_without_injected_factory_constructs_real_worker_and_processes_fixture(...): ...
def test_cli_lock_refusal_never_scrubs_live_worker_cookie(...): ...
def test_cli_runs_startup_hooks_in_sidecar_order(monkeypatch, ...)   # spy STARTUP_HOOKS -> every entry called once, in list order
def test_cli_render_ready_prints_output_paths(...)     # --render-ready -> lines with "\trendered\t" and existing video.mp4 paths
def test_cli_exit_nonzero_when_a_source_failed(...)    # extract fake fails for clip_b -> exit 1; clip_a still ready
def test_cli_unknown_preset_exit_2_lists_names(...)
def test_cli_refuses_when_worker_lock_held(app_data_dir, tmp_path):
    WorkerLock(app_data_dir).acquire()   # held in this process; CLI runs in a subprocess
    r = subprocess.run([sys.executable, "-m", "frameflow", "run", "--project", str(tmp_path / "p"), "--preset", "x",
                        "--app-data", str(app_data_dir), "a.mp4"], capture_output=True, text=True)
    assert r.returncode == 3 and "another FrameFlow worker" in r.stderr
def test_cli_reuses_existing_project_row(...)          # second run same dir -> list_projects has one project
def test_cli_maps_urls_and_files_to_source_inputs(...) # "https://www.bilibili.com/video/BV1x" -> kind url; path -> kind file
def test_cli_cleanup_subcommand_runs_cleanup_job(...)
def test_python_m_frameflow_run_help(): ...            # `python -m frameflow run --help` exit 0, mentions --render-ready
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_cli.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.cli`.

- [ ] **Step 3: Implement** `cli.py`, the `__main__` subparsers (delegating to `run_command`/`cleanup_command`) and the console script.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_cli.py -v`
Expected: all passed.

- [ ] **Step 5: Manual end-to-end on Mac (canonical Task 8A acceptance)**

Run (after M2–M4 are merged, with a configured translation/TTS provider and spend limit):
`uv run frameflow run --project ~/FrameFlowTest --preset "<preset name>" --render-ready ~/Movies/sample.mp4`
Expected: exit 0; the printed `video.mp4` plays with Vietnamese subtitles and voice; `vi.srt`, `vi.vtt`, `manifest.json` beside it. Record the observation (observed / blocked) in the commit message body; do not claim it if it was not run.

- [ ] **Step 6: Commit**

```bash
git add engine/frameflow/cli.py engine/frameflow/__main__.py pyproject.toml tests/engine/test_cli.py
git commit -m "feat(cli): add headless frameflow run driving the job chain and bulk render"
```

---

## Final verification

- [ ] Run: `make check`
  Expected: ruff, mypy, all engine tests (M1–M4 tests unchanged and passing), UI and Rust checks pass; `apps/desktop/src/lib/api/schema.d.ts` regenerated and clean.
- [ ] Run: `uv run pytest tests/engine -k "render or worker or chain or recovery or cleanup or cli" -v`
  Expected: all passed with real FFmpeg ≥ 7 on PATH (or `FRAMEFLOW_FFMPEG_DIR`).

---

## Self-review

1. **Spec coverage.** Canonical Task 7: RenderSpec revision rules → invalidation is owned by M7's editor save and M4's results; M5 enforces them at snapshot time (Task 4: style-only edits never require re-translation/TTS because only voice/translation state is checked). Snapshot with copied texts/timing/hashes and pins → Task 4. ASS + output-time SRT/VTT + JASSUB-shared ASS → Task 2 (exported for M7). Coordinate spaces and both mask modes → Task 3; asset import validation is M2; missing image/font dependencies → Tasks 4/6. Fixed filter order, setpts/atempo once, labelled clip with crop+mirror+mask+watermark+speed=2 → Tasks 3 and 6. Music modes and volumes → Task 3. Encoder probe + safe stderr → Tasks 1/6. Argv, temp output, ffprobe validation, atomic rename → Task 6. Cancellation kills FFmpeg and removes only temp output → Task 6. Unicode paths, quotes, missing voice segments, no original audio, missing separation, long lines, overwrite protection → Tasks 6/4. Queue-then-edit snapshot stability, stale dependency rejection, deleted watermark, pinned cleanup → Tasks 6, 4, 10. Task 8: FIFO worker, immutable attempt dirs, cancellation, post-commit events → Task 5; transition after every stage → M1 `transition_job` + Task 5; chains and batch status → Tasks 5, 7 (review derivation is M2's per R7); error classification → Task 5; recovery incl. ProviderRequest → Task 9; artifact reuse/stale → Tasks 6, 9, 10; cleanup → Task 10; the listed tests → Tasks 5, 7, 9, 10. Task 8A → Task 11. Routes: exactly the seven M5 routes → Task 8.
2. **Step scan.** Code steps name files, signatures and pinned values; algorithm blocks only for `run_once`, result mapping, recovery, chain construction, render steps.
3. **Type consistency.** `create_render_snapshot_and_job`, `build_snapshot_body`, `prepare_render_inputs`, `get_render_job_input`, `RenderRuntime`, `run_render`, `install_render_handlers(ctx)`, `JobWorker.run_once/request_cancel/wake`, `refresh_batch_status`, `start_batch`, `render_ready_sources`, `recover_on_startup`, `WorkerLock` are used with the same names/arguments in every task. Owner names are used verbatim: M1 (`transition_job(... attempt_state=...)`, `check_attempt_fence(conn, *, job_id, attempt_id, input_snapshot_hash)`, `retry_job`), M2 (`FfmpegTools.require`, `resolve_ffmpeg_tools`, `probe_media(ffprobe, path, run)`, `run_handler`, `HandlerResult`, `CancelToken.cancel`, `run_cancellable_subprocess`, `compute_source_review`, `create_batch_from_inputs`, `source_job_input_hash`), M3 (`set_job_input`, `get_job_input`, `create_chain_extract_job`, `create_separate_job`, `FfmpegUnavailable`), M4 (`check_voice_dependencies`, `get_voice_track`, `voice_track_config_hash`, `record_voice_track`, `create_translate_job`, `create_tts_job`).
4. **Review Focus.** Five items, each pinned by named tests in Tasks 5, 6, 9 and 11.
5. **Proportion.** Code blocks are tests, signatures and algorithms; no function bodies.

## Gaps and contradictions (decisions taken)

Resolved by "Cross-milestone reconciliation": job parameters → `jobs.input_json` (R3); proxy always chained (R17); handler registration via STARTUP_HOOKS (R5); batch import service (R6); review-state derivation (R7); voice-track ownership (R8); FFmpeg tools, process kill and ffprobe single implementations (R1, R14); `project_root` for project-less jobs (R4); migrations (R13, M5 adds none); voice-track identity (R8 — M4's final plan uses `voice_track_config_hash` and `get_voice_track`, so the earlier `voice_track_key` concern is moot); domain-row recovery under the worker lock via M2's `RECOVERY_HOOKS` (R18). Remaining:

1. **Overflow detection** ("no unacknowledged overflow", canonical line 224): decision — M4's `overflow_segment_ids` plus any voice-enabled segment with `review_status == "needs_review"` blocks render.
2. **Separation condition wording** (canonical line 346: "if preset separation is auto/required and the audio music mode needs it"): implemented literally — `required` with `original` music mode adds no separate job.
3. **M1 route-ownership table vs. canonical** (m1:1848–1849 put `GET /sources/{id}/preview` in `render.py` and `assets.py` under render/editor; canonical lines 485, 489 give them to M2/M7). Canonical wins: M5 implements only its seven routes.
4. **Stopped/cancelled member jobs** (canonical line 440 "cancelled by explicit cancel"; no batch-cancel route): M5 never sets batch `cancelled`; a cancelled member job counts as `needs_attention` because M2's `compute_source_review` maps it so (R7).
5. **Who enqueues cleanup** (canonical Task 8; M6 adds no routes): sidecar startup (under the worker lock) and `frameflow cleanup`, at most once per 24 h per project.
6. **Encoder in the snapshot** ("selected renderer configuration/version", canonical line 222): pinning the encoder would make a retry fail forever if hardware becomes unavailable. Decision: the snapshot pins `renderer_version` and `ffmpeg_version`; the encoder used is recorded in the manifest.
7. **M7's assumed `serialize_ass(..., play_res_x, play_res_y)`** (m7:113) differs from M5's canonical `play_res: tuple[int, int]` (R11). M7 adapts; M5 adds optional `font_family`.
8. **M7's assumption that `Job.input_snapshot_hash == RenderSnapshot.canonical_sha256`** (m7 "Consumed interfaces") holds for API-enqueued renders but not for chain preview jobs; per R3 M7 must read `get_job_input(...)["snapshot_id"]`.
