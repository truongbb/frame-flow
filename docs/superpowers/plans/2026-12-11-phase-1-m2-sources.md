# FrameFlow Phase 1 — M2 Sources, Presets and Tooling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give FrameFlow its intake side: the job-handler contract every later milestone plugs into, Bilibili/Douyin/local source adapters behind a managed standalone yt-dlp with checksum-verified update and rollback, encrypted per-platform cookie credentials, download and proxy job handlers, preset CRUD with preset assets, batch intake that freezes the preset, and the source/asset/credential/tool API routes the canonical plan assigns to M2.

**Architecture:** `frameflow/jobs/handlers.py` fixes the handler contract (registry, `JobContext` protocol, `CancelToken`, outcome mapping) and `frameflow/jobs/subprocess_runner.py` provides the one cancellable argv-only subprocess runner both the M5 worker and the M2 test fake use. Source adapters (`frameflow/media/sources/`) turn a sanitized `SourceReference` into `SourceMetadata` and a hashed `DownloadedSource`; the download handler does all file and subprocess work outside transactions, places files under `P/sources/<id>/`, then promotes in one fenced transaction. yt-dlp lives under `<app-data>/tools/yt-dlp/<version>/` and is always invoked through argv; cookies are decrypted (AES-256-GCM, key in the OS keychain) to an owner-only temp file per invocation. API routes are thin sync handlers over services in `frameflow/services/`.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, `sqlite3`, psutil, httpx (now a base dependency), `cryptography` (AES-GCM), `keyring`, `python-multipart`, Pillow; standalone yt-dlp executable; FFmpeg/ffprobe subprocesses; pytest with M1 fixtures.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` — canonical contract; "Contract amendments", "Job handler contract" and "API route ownership" override earlier text. Sections used: "Source tooling and credentials", "Domain model and database contract" (Preset, Batch, SourceVideo, Artifact, Job, SourceCredential, ToolInstall), "Project filesystem contract", "Preview, media transport and events" (proxy rules), "API contract", Task 4. Imports from `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` "Shared interfaces for later milestones" are used verbatim. Background: `docs/frame-flow-phase-1-design.md`; Task 0 (`2026-12-11-phase-1-feasibility.md`) supplies the live Bilibili/Douyin acceptance, which these deterministic tests do not replace.

**Milestone mapping:** canonical Task 4 + the Job handler contract + M2 routes → M2 Tasks 1–13. The worker, chains, batch start/counters and job routes are M5.

## Global Constraints

- Python 3.12; all commands from the repo root `/Users/buibatruong/Documents/Projects/frame-flow`; tests run with `uv run pytest …`; lint/type with `make engine-lint engine-typecheck` (ruff line-length 100, mypy strict).
- yt-dlp runs as the official standalone executable from `<app-data>/tools/yt-dlp/<version>/`, invoked with argv arrays (`shell=False`), never imported into the sidecar.
- tool_update downloads only from the official yt-dlp GitHub releases, verifies the published SHA-256 (`SHA2-256SUMS`), installs beside the current version, smoke-tests `--version`, then switches `is_active` in one transaction; a failed smoke test keeps the old version; the previous version stays installed for rollback.
- Cookies: one active `cookies_txt` credential per platform (bilibili, douyin), stored encrypted in `<app-data>` with a key held in the OS keychain; passed to yt-dlp only through a temporary decrypted file in `<app-data>/tmp/credentials/` (owner-only), created for one invocation, deleted afterwards including on cancellation; the directory is emptied at sidecar startup and before each source job. Cookie values are never logged.
- Error classification keeps `SOURCE_AUTH_REQUIRED`, `SOURCE_EXTRACTOR_FAILED`, `SOURCE_UNAVAILABLE`, `SOURCE_RATE_LIMITED` distinct; "fresh cookies needed" is `SOURCE_AUTH_REQUIRED` with the suggestion to re-import cookies or update yt-dlp.
- Never solve CAPTCHAs or bypass platform access controls.
- Proxy: source-time H.264/AAC yuv420p MP4 with faststart, orientation applied, longest side ≤ 1280, same duration/timing as the source, no crop or global speed; production export always uses the original.
- Paths: `P/sources/<source-video-id>/generations/<attempt-id>/original.<ext>`, `…/proxy.mp4`, `…/thumbnail.jpg` (source pointers select the current immutable generation), `P/assets/<artifact-id>.<ext>`, `<app-data>/presets/<preset_id>/assets/<asset_id><ext>`; all DB paths relative and normalized (`normalize_rel_path`/`resolve_project_path`).
- Every artifact has SHA-256, producer step, producer configuration hash and creation time; a retry never overwrites a registered artifact.
- Handlers promote their own result (attempt fence, one transaction, no file I/O or subprocess inside it) and never change `Job.state`.
- Batch import is independent per input; the batch preset is frozen at creation (`Batch.applied_preset`) and each source copies from it, never from the mutable preset.
- Watermark images: PNG/JPEG/WebP only; reject SVG/HTML; max 20 MB and 40 megapixels. Fonts are explicit imported files.
- Duplicate sources: unique per project on (platform, platform_source_id) and on source_hash → `409 DUPLICATE_SOURCE` with `details.existing_source_id`.
- Another project's ID → `404 NOT_FOUND`. Responses for credentials show presence/status/timestamps only.
- Tests are deterministic and offline: no real yt-dlp, GitHub or keychain; a fake yt-dlp script, a fake release source and an in-memory key store stand in. FFmpeg-dependent tests carry `@pytest.mark.requires_ffmpeg` and skip when FFmpeg is unavailable.

## Review Focus

1. **Plaintext cookies outliving their one invocation** — cancel mid-download, crash/forced kill, or yt-dlp echoing cookies into stderr: no cookie file may remain in `tmp/credentials/` and no cookie value may reach logs or `error_detail`. Pinned by `test_cookie_file_deleted_when_job_cancelled_mid_download` and `test_cookie_values_absent_from_logs_and_error_detail` (Task 8), `test_recovery_scrub_removes_orphaned_cookie_files` (Task 6).
2. **Pasted share text instead of a bare URL** (Douyin "复制打开抖音…" text with a short link, Bilibili `【标题】 https://b23.tv/…?share_medium=…`, trailing Chinese punctuation, tracking parameters): the first supported URL must be extracted and sanitized to the same canonical form every time. Pinned by `test_share_text_with_chinese_prose_extracts_sanitized_url` (Task 4).
3. **The same video entered through two URL forms** (short link vs canonical URL, or a local file imported twice under two paths): no second source file is downloaded/kept, and the later row reports `DUPLICATE_SOURCE` with the existing ID. Pinned by `test_short_link_duplicate_detected_after_inspect_without_downloading` and `test_duplicate_file_hash_detected_after_download` (Task 8).
4. **A tampered or broken yt-dlp release**: a checksum mismatch or a binary that fails `--version` must leave the old version active and installed. Pinned by `test_checksum_mismatch_keeps_active_version_and_installs_nothing` and `test_smoke_test_failure_keeps_old_version` (Task 5).
5. **Cancel while yt-dlp/FFmpeg has spawned its own children** (yt-dlp runs ffmpeg for merging): cancellation must kill the whole process tree, not leave an orphan writing into the project. Pinned by `test_cancel_kills_process_tree_including_grandchild` (Task 1).

---

## File Structure

Paths relative to the repo root. "M1" marks files created by M1 and modified here.

**Job handler contract (Task 1)**
- `engine/frameflow/jobs/handlers.py` — `CancelToken`, `JobCancelled`, `HandlerOutcome`, `HandlerResult`, `JobContext`, `JobHandler`, `register_handler`, `get_handler`, `clear_handlers`, `run_handler`.
- `engine/frameflow/jobs/subprocess_runner.py` — `run_cancellable_subprocess`, `kill_process_tree`.
- `tests/engine/jobs_fakes.py` — `FakeJobContext`.

**Shared-contract additions (Task 2)**
- `engine/frameflow/db/migrations/0004_sources.sql` — new `source_videos` columns and index.
- `engine/frameflow/security/keystore.py` — `KeyStore`, `KeyringKeyStore`, `MemoryKeyStore`.
- M1 `errors.py`, `domain/source.py`, `config.py`, `api/context.py`, `db/migrate.py`, `db/repositories/{sources,artifacts,extractions,tool_installs}.py`, `pyproject.toml`, `tests/conftest.py`, `tests/engine/conftest.py`.

**Media utilities (Task 3)**
- `engine/frameflow/media/tools.py` — `FfmpegTools`, `resolve_ffmpeg_tools`.
- `engine/frameflow/media/probe.py` — `MediaProbe`, `parse_ffprobe_json`, `probe_media`.

**Sources (Tasks 4, 6–9)**
- `engine/frameflow/media/sources/base.py` — `SourceInput`, `SourceReference`, `SourceMetadata`, `DownloadedSource`, `SourceAdapter`, `parse_source_input`, `reference_from_source`.
- `engine/frameflow/media/sources/bilibili.py`, `douyin.py` — URL recognition/sanitization and the platform adapters.
- `engine/frameflow/media/sources/local.py` — local-file reference and adapter.
- `engine/frameflow/media/sources/errors.py` — `classify_ytdlp_failure`.
- `engine/frameflow/media/sources/ytdlp_adapter.py` — `YtDlpAdapter`.
- `engine/frameflow/media/sources/credentials.py` — `parse_cookies_txt`, `CredentialStore`, `scrub_credential_tmp`.
- `engine/frameflow/media/sources/placement.py` — `place_project_file`.
- `engine/frameflow/media/sources/download_job.py` — `handle_download`, `fail_interrupted_downloads`, `mark_interrupted_downloads` (recovery hook).
- `engine/frameflow/media/sources/proxy_job.py` — `proxy_required`, `proxy_argv`, `handle_proxy`.
- `engine/frameflow/media/sources/services.py` — `SourceServices` (Task 7), `get_source_services`, `adapter_for`, startup/recovery hooks, `register_source_handlers`.

**Tooling (Task 5)**
- `engine/frameflow/tools/__init__.py`, `tools/ytdlp.py` (`YtDlpTool`), `tools/releases.py` (`ReleaseSource`, `GitHubReleaseSource`), `tools/update.py` (`handle_tool_update`, `rollback_ytdlp`).

**Assets, presets, intake, API (Tasks 10–13)**
- `engine/frameflow/media/assets.py` — upload receiving and validation.
- `engine/frameflow/services/intake.py` — `create_batch_from_inputs`.
- `engine/frameflow/services/source_view.py` — `SourceReview`, `compute_source_review`, `SourceSummary`, `build_source_summary`.
- `engine/frameflow/api/schemas/{presets,batches,sources,tools}.py`.
- M1 empty routers filled: `api/routes/presets.py`, `batches.py` (two of its four routes), `sources.py` (two GET routes; M3 adds its routes to the same module), `assets.py`, `settings.py` (source-credential routes; M4 adds provider routes), `tools.py` (yt-dlp routes; M3 adds model routes).
- M1 `api/app.py` — `STARTUP_HOOKS` gains only non-destructive M2 setup hooks; credential scrub and interrupted-download recovery go into `RECOVERY_HOOKS` (R18/R22).

**Tests and fixtures**
- `tests/fixtures/tools/fake_ytdlp.py` — scenario-driven fake yt-dlp.
- `tests/engine/test_job_handlers.py`, `test_m2_contract.py`, `test_media_probe.py`, `test_source_references.py`, `test_tools.py`, `test_source_credentials.py`, `test_sources.py`, `test_download_job.py`, `test_proxy_job.py`, `test_asset_validation.py`, `test_api_presets.py`, `test_intake.py`, `test_api_batches.py`, `test_api_sources.py`, `test_api_assets.py`, `test_api_source_credentials.py`, `test_api_tools.py`.

---

## Task 1: Job handler contract, cancellable subprocess runner and FakeJobContext

**Files:**
- Create: `engine/frameflow/jobs/handlers.py`, `engine/frameflow/jobs/subprocess_runner.py`, `tests/engine/jobs_fakes.py`
- Modify: `tests/engine/conftest.py` (fixture `job_context`)
- Test: `tests/engine/test_job_handlers.py`

**Interfaces:**
- Consumes (M1): `Database`, `Job`, `JobAttempt`, `JobKind`, `ErrorCode`, `FrameFlowError`, `start_attempt(tx, job_id)`, `enqueue_job(tx, job_id)`, `get_job`, `get_project`, `redact`.
- Produces (canonical contract, verbatim, plus marked additions):

```python
# engine/frameflow/jobs/handlers.py
class JobCancelled(Exception): ...                                   # addition (canonical names it)
class CancelToken:
    def __init__(self) -> None: ...                                  # threading.Event inside
    def cancel(self) -> None: ...                                    # addition: called by the worker
    def is_cancelled(self) -> bool: ...
    def raise_if_cancelled(self) -> None: ...                        # raises JobCancelled

@dataclass(frozen=True)
class HandlerOutcome:
    state: Literal["completed", "waiting_review", "failed"]
    error_code: ErrorCode | None = None
    output_artifact_id: str | None = None
    error_detail: str | None = None                                  # addition: safe, redacted text
    # __post_init__: failed/waiting_review require error_code; completed requires error_code None -> ValueError

class JobContext(Protocol):
    db: Database
    job: Job
    attempt: JobAttempt
    project_root: Path               # app-data dir for project-less jobs (tool_update, model_install, project-less cleanup) — R4
    app_data_dir: Path               # addition (R4)
    work_dir: Path                   # absolute attempt directory, created by the worker
    cancel: CancelToken
    def progress(self, fraction: float, message: str) -> None: ...
    def run_subprocess(self, argv: list[str], *, timeout_s: float | None = None,
                       env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]: ...

JobHandler = Callable[[JobContext], HandlerOutcome]
def register_handler(kind: JobKind, handler: JobHandler) -> None: ...   # re-registering a kind replaces it
def get_handler(kind: JobKind) -> JobHandler: ...                       # LookupError if none
def clear_handlers() -> None: ...                                       # addition, tests only
RECOVERY_HOOKS: list[Callable[[AppContext], None]] = []                 # R18: empty here; milestones append;
    # M5's acquire_worker_and_recover_hook runs them under the worker lock (AppContext imported under TYPE_CHECKING)

@dataclass(frozen=True)
class HandlerResult:                                                    # addition: what the M5 worker applies
    state: Literal["completed", "waiting_review", "failed", "cancelled"]
    error_code: ErrorCode | None
    error_detail: str | None
    output_artifact_id: str | None
def run_handler(handler: JobHandler, ctx: JobContext) -> HandlerResult: ...
    # Inside the same exception-mapping try, first ctx.cancel.raise_if_cancelled() BEFORE invoking the handler.
    # JobCancelled -> cancelled; FrameFlowError -> failed/its code, detail = redact(message);
    # any other exception -> failed/INTERNAL_ERROR, detail "Unexpected error; see diagnostic log", traceback logged

# engine/frameflow/jobs/subprocess_runner.py
def run_cancellable_subprocess(argv: list[str], *, cancel: CancelToken, timeout_s: float | None = None,
                               env: dict[str, str] | None = None, cwd: Path | None = None,
                               max_stdout_bytes: int = 64 * 1024 * 1024) -> subprocess.CompletedProcess[bytes]: ...
class ProcessOwnership(Protocol):
    # allocated before spawn; POSIX process-group ID or Windows Job Object handle, retained until drain finishes
    def terminate(self, *, grace_s: float = 3.0) -> None: ...
def kill_process_tree(pid: int, *, grace_s: float = 3.0, ownership: ProcessOwnership | None = None) -> None: ...

# tests/engine/jobs_fakes.py
@dataclass
class FakeJobContext:            # satisfies JobContext
    db: Database; job: Job; attempt: JobAttempt; project_root: Path; app_data_dir: Path; work_dir: Path; cancel: CancelToken
    progress_calls: list[tuple[float, str]]; subprocess_calls: list[list[str]]
    before_subprocess: Callable[[list[str]], None] | None = None     # test hook, runs before each spawn
    @classmethod
    def start(cls, db: Database, job_id: str, *, app_data_dir: Path) -> "FakeJobContext": ...
```

Decisions (the M5 worker must match them):
- `project_root` is the project's root for project jobs and `app_data_dir` for project-less jobs (canonical R4); `work_dir` = `project_root / attempt.work_path` (`work/<job-id>/attempt-<n>`) in both cases; created with `mkdir(parents=True, exist_ok=False)`.
- `run_cancellable_subprocess` algorithm:

```
reject argv that is not a non-empty list[str] -> TypeError
cancel.raise_if_cancelled()                                   # never spawn after cancel
allocate invocation ownership: POSIX new session/process group; Windows nested Job Object with KILL_ON_JOB_CLOSE
spawn argv shell=False, stdin=DEVNULL, stdout=PIPE, stderr=PIPE; env/cwd as supplied
Windows: create suspended, assign to invocation Job Object, then resume (never BREAKAWAY_FROM_JOB; R14)
retain ownership handle/group ID even after the direct child exits; never depend on psutil traversal of an exited parent
two reader threads drain stdout (cap max_stdout_bytes; excess sets an error flag) and stderr (last 1 MiB); readers signal EOF
loop until direct child exited AND both readers reached EOF:
    check cancellation, original absolute deadline, reader errors every <=100 ms (including drain after child exit)
    if child exited: allow at most 1 s EOF-drain grace, still bounded by original deadline
    cancel -> kill_process_tree(pid, ownership=owned); raise JobCancelled after bounded cleanup
    deadline or EOF-drain grace expired -> kill_process_tree(pid, ownership=owned); raise TimeoutExpired
    output cap/reader error -> kill_process_tree(pid, ownership=owned); raise error
finally: kill any surviving invocation descendants, bounded joins (<=1 s total), close pipe handles and ownership
return CompletedProcess(argv, returncode, stdout, stderr)   # non-zero exit does not raise
kill_process_tree with ownership: terminate/kill the saved POSIX group or Windows Job Object, even if leader is gone;
without ownership (legacy external callers), psutil traversal is best effort only. Never unbounded join/wait.
```

- `FakeJobContext.start`: job must be `queued` (the `job_context` fixture enqueues a `created` job first); runs `start_attempt` in one transaction exactly as the worker will; sets `app_data_dir` and `project_root` (the job's project root, or `app_data_dir` when `project_id` is NULL); `progress` validates `0.0 <= fraction <= 1.0` (else `ValueError`) and records every call unthrottled; `run_subprocess` appends argv, calls `before_subprocess`, then delegates to `run_cancellable_subprocess(argv, cancel=self.cancel, ...)`.
- Fixture `job_context(job: Job) -> FakeJobContext` in `tests/engine/conftest.py` (uses `app_db`, `app_data_dir`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_job_handlers.py
def test_register_get_and_replace_handler():
    clear_handlers(); h1 = lambda ctx: HandlerOutcome("completed"); h2 = lambda ctx: HandlerOutcome("completed")
    register_handler(JobKind.download, h1); register_handler(JobKind.download, h2)
    assert get_handler(JobKind.download) is h2
    with pytest.raises(LookupError): get_handler(JobKind.render)
def test_handler_outcome_validates_error_code():
    with pytest.raises(ValueError): HandlerOutcome("failed")
    with pytest.raises(ValueError): HandlerOutcome("completed", error_code=ErrorCode.INTERNAL_ERROR)
def test_run_handler_maps_job_cancelled_to_cancelled(job_context, make_job): ...      # result.state == "cancelled"
def test_run_handler_maps_frameflow_error_to_failed_with_code(job_context, make_job): ...  # NotFound("x") -> failed, NOT_FOUND
def test_run_handler_hides_unexpected_exception_message(job_context, make_job, caplog):
    register_secret("sekret-cookie-value-123")
    def boom(ctx): raise RuntimeError("sekret-cookie-value-123")
    r = run_handler(boom, job_context(make_job(state="queued")))
    assert r.state == "failed" and r.error_code == ErrorCode.INTERNAL_ERROR
    assert "sekret-cookie-value-123" not in (r.error_detail or "") and "sekret-cookie-value-123" not in caplog.text
def test_run_subprocess_returns_output_and_nonzero_exit_without_raising():
    cp = run_cancellable_subprocess([sys.executable, "-c", "import sys; print('hi'); sys.exit(3)"], cancel=CancelToken())
    assert cp.returncode == 3 and cp.stdout.strip() == b"hi"
def test_run_subprocess_rejects_string_argv():
    with pytest.raises(TypeError): run_cancellable_subprocess("echo hi", cancel=CancelToken())  # type: ignore[arg-type]
def test_run_subprocess_refuses_to_spawn_after_cancel(): ...      # token cancelled first -> JobCancelled, no process
def test_cancel_kills_process_tree_including_grandchild(tmp_path):
    # child spawns a grandchild `sleep 60` python process, writes both pids to tmp_path/"pids", then sleeps
    token = CancelToken(); threading.Timer(1.0, token.cancel).start()
    with pytest.raises(JobCancelled): run_cancellable_subprocess([sys.executable, str(SPAWNER), str(tmp_path / "pids")], cancel=token)
    pids = [int(x) for x in (tmp_path / "pids").read_text().split()]
    assert wait_until(lambda: not any(psutil.pid_exists(p) and psutil.Process(p).status() != psutil.STATUS_ZOMBIE for p in pids), 5)
def test_exited_parent_with_pipe_inheriting_descendant_is_bounded(...): ...
    # child spawns 60-s grandchild inheriting stdout/stderr then exits; drain grace kills descendant and raises TimeoutExpired in <5s
def test_cancel_and_deadline_still_checked_after_direct_child_exit(...): ...
    # cancellation during pipe drain -> JobCancelled; shorter original deadline wins over EOF grace
def test_run_subprocess_timeout_kills_child(): ...               # sleep 30 with timeout_s=0.5 -> TimeoutExpired in < 5 s
def test_fake_job_context_project_job_work_dir(job_context, make_job, project):
    ctx = job_context(make_job(kind="download", state="queued"))
    assert ctx.work_dir == Path(project.root_path) / "work" / ctx.job.id / "attempt-1" and ctx.work_dir.is_dir()
    assert ctx.job.state == "running" and ctx.job.active_attempt_id == ctx.attempt.id
def test_fake_job_context_projectless_job_uses_app_data(job_context, make_job, app_data_dir):
    ctx = job_context(make_job(kind="tool_update", project_id=None, source_video_id=None, state="queued"))
    assert ctx.project_root == app_data_dir == ctx.app_data_dir and ctx.work_dir == app_data_dir / "work" / ctx.job.id / "attempt-1"
```

`SPAWNER` is a small helper script written by the test into `tmp_path` (no committed fixture needed); `wait_until(pred, seconds)` is a local polling helper.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_job_handlers.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'frameflow.jobs.handlers'`.

- [ ] **Step 3: Implement** `handlers.py`, `subprocess_runner.py`, `jobs_fakes.py` and the `job_context` fixture as specified above. The registry is a module-level `dict[JobKind, JobHandler]` guarded by a `threading.Lock`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_job_handlers.py -v && make engine-lint engine-typecheck`
Expected: all passed; ruff and mypy clean.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/jobs/handlers.py engine/frameflow/jobs/subprocess_runner.py tests/engine/jobs_fakes.py tests/engine/conftest.py tests/engine/test_job_handlers.py
git commit -m "feat(jobs): add job handler contract, cancellable subprocess runner and FakeJobContext"
```

---

## Task 2: Shared-contract additions (schema, errors, settings, key store, repositories, dependencies)

**Files:**
- Create: `engine/frameflow/db/migrations/0004_sources.sql`, `engine/frameflow/security/keystore.py`
- Modify (M1): `engine/frameflow/db/migrate.py` (`SCHEMA_VERSION = 4`), `engine/frameflow/errors.py`, `engine/frameflow/domain/source.py`, `engine/frameflow/config.py`, `engine/frameflow/api/context.py`, `engine/frameflow/db/repositories/{sources,artifacts,extractions,tool_installs}.py`, `engine/frameflow/db/rows.py`, `pyproject.toml`, `tests/conftest.py`, `tests/engine/conftest.py`
- Test: `tests/engine/test_m2_contract.py`

**Interfaces:**
- Consumes (M1): migration runner, `SourceVideo`, `SidecarSettings.from_env`, `AppContext`, repository conventions.
- Produces — listed again in "Additions to shared contract":

```python
# migration 0004_sources.sql
#   ALTER TABLE source_videos ADD COLUMN title TEXT;
#   ALTER TABLE source_videos ADD COLUMN error_code TEXT;
#   ALTER TABLE source_videos ADD COLUMN duplicate_of_source_id TEXT;
#   CREATE INDEX source_videos_project_created ON source_videos(project_id, created_at DESC, id DESC);
#   CREATE INDEX source_videos_project_ref ON source_videos(project_id, platform, source_ref);
# SourceVideo gains: title: str | None = None; error_code: ErrorCodeField | None = None;
#                    duplicate_of_source_id: UUIDStr | None = None

# errors.py — new ErrorCode members and subclasses (status, retryable)
SOURCE_REFERENCE_INVALID   SourceReferenceInvalid(message, field: str)          422
SOURCE_NETWORK_ERROR       (raised as SourceFailureError)                       502 retryable
MEDIA_PROBE_FAILED         MediaProbeFailed(message)                            422
MEDIA_TRANSCODE_FAILED     MediaTranscodeFailed(message)                        500
TOOL_NOT_INSTALLED         ToolNotInstalled(message)                            503
TOOL_UPDATE_FAILED         ToolUpdateFailed(message)                            502 retryable
TOOL_CHECKSUM_MISMATCH     ToolChecksumMismatch(message)                        502
TOOL_SMOKE_TEST_FAILED     ToolSmokeTestFailed(message)                         502
TOOL_UPDATE_IN_PROGRESS    ToolUpdateInProgress(message, job_id: str)           409, details.job_id
TOOL_ROLLBACK_UNAVAILABLE  ToolRollbackUnavailable(message)                     409
CREDENTIAL_INVALID         CredentialInvalid(message)                           422, field_errors["file"]
CREDENTIAL_UNREADABLE      CredentialUnreadable(message)                        409
ASSET_INVALID              AssetInvalid(message)                                422, field_errors["file"]
class SourceFailureError(FrameFlowError):          # status 502; retryable iff code in {SOURCE_RATE_LIMITED, SOURCE_NETWORK_ERROR}
    def __init__(self, code: ErrorCode, message: str, *, suggestion: str | None = None,
                 existing_source_id: str | None = None) -> None: ...   # details {"suggestion", "existing_source_id"} when set
                 # allowed codes: the four SOURCE_* of M1, SOURCE_NETWORK_ERROR, DUPLICATE_SOURCE

# config.py — SidecarSettings gains
bundled_tools_dir: Path | None = None              # env FRAMEFLOW_BUNDLED_TOOLS_DIR (absolute, optional)
disabled_platforms: frozenset[Platform] = frozenset()   # env FRAMEFLOW_DISABLED_PLATFORMS="douyin,bilibili"; "local" rejected -> ConfigInvalid

# security/keystore.py
class KeyStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...
class KeyringKeyStore:  SERVICE = "FrameFlow"     # keyring.get_password/set_password/delete_password
class MemoryKeyStore:   ...                         # dict-backed, tests

# api/context.py — AppContext gains (defaults keep M1 call sites valid)
keystore: KeyStore = field(default_factory=KeyringKeyStore)
source_services: "SourceServices | None" = None    # container introduced Task 7; default construction completed Task 8

# repositories
# sources.py
def list_sources_for_project(conn, project_id: str, *, limit: int, after: tuple[str, str] | None = None,
                             batch_id: str | None = None, status: SourceStatus | None = None) -> list[SourceVideo]
    # ORDER BY created_at DESC, id DESC; `after` = (created_at, id) of the last item already returned
def find_source_by_ref(conn, project_id: str, *, platform: Platform, source_ref: str) -> SourceVideo | None
def mark_sources_status(tx, *, from_status: SourceStatus, to_status: SourceStatus,
                        error_code: ErrorCode | None, source_ids: Sequence[str] | None = None) -> list[str]
    # conditional bulk update; returns changed IDs (used by cancel reset and startup recovery)
# update_source_video additionally accepts title, error_code, duplicate_of_source_id
# artifacts.py
def get_artifact_by_path(conn, project_id: str, path: str) -> Artifact | None
# extractions.py
def set_extraction_config_source_hash(tx, source_video_id: str, source_hash: str) -> ExtractionConfig | None
    # fills source_hash only when NULL, no revision bump; None when no config row; different non-NULL hash -> ValueError
# tool_installs.py
def get_tool_install(conn, install_id: str) -> ToolInstall | None
```

- `pyproject.toml`: base dependencies add `httpx`, `cryptography`, `keyring`, `python-multipart`, `pillow`, `portalocker`; markers add `requires_ffmpeg: needs ffmpeg/ffprobe on FRAMEFLOW_FFMPEG_DIR or PATH`. `tests/conftest.py` skips `requires_ffmpeg` items when `resolve_ffmpeg_tools` (Task 3) finds neither binary — until Task 3 lands, the hook uses `shutil.which("ffmpeg")`.
- `tests/engine/conftest.py`: new fixture `keystore` → `MemoryKeyStore()`; `app_context` now passes `keystore=keystore` (no test touches the real keychain).
- Any M1 test that hard-codes schema version `3` is changed to `SCHEMA_VERSION`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_m2_contract.py
def test_migration_0004_adds_source_columns(app_db):
    cols = {r[1] for r in app_db.connection().execute("PRAGMA table_info(source_videos)")}
    assert {"title", "error_code", "duplicate_of_source_id"} <= cols and SCHEMA_VERSION == 4
def test_migration_from_schema_3_preserves_sources(tmp_path): ...   # migrate(target=3), insert source, migrate() -> row readable, title None
def test_source_video_round_trips_new_fields(app_db, make_source_video): ...   # update title "标题", error_code SOURCE_UNAVAILABLE, duplicate_of_source_id
def test_list_sources_for_project_pages_newest_first(app_db, project, make_source_video, frozen_clock):
    a = make_source_video(); frozen_clock.advance(1); b = make_source_video(); frozen_clock.advance(1); c = make_source_video()
    page1 = list_sources_for_project(conn, project.id, limit=2)
    assert [s.id for s in page1] == [c.id, b.id]
    assert [s.id for s in list_sources_for_project(conn, project.id, limit=2, after=(b.created_at, b.id))] == [a.id]
def test_list_sources_filters_by_batch_and_status(...): ...
def test_find_source_by_ref_is_project_scoped(...): ...
def test_mark_sources_status_is_conditional(...): ...               # only rows in from_status change; returns their IDs
def test_set_extraction_config_source_hash_fills_null_without_revision_bump(...):
    # config rev 1, hash None -> set H -> rev 1, hash H; set H again -> unchanged; set other -> ValueError
def test_get_artifact_by_path(...): ...
def test_settings_read_bundled_tools_dir_and_disabled_platforms(monkeypatch, tmp_path): ...  # "douyin" -> frozenset({Platform.douyin}); "local" -> ConfigInvalid
def test_memory_keystore_round_trip(): ...
@pytest.mark.parametrize("exc,status,retryable", [(SourceReferenceInvalid("x", field="body.inputs.0"), 422, False),
    (SourceFailureError(ErrorCode.SOURCE_RATE_LIMITED, "x"), 502, True), (SourceFailureError(ErrorCode.SOURCE_AUTH_REQUIRED, "x"), 502, False),
    (ToolUpdateInProgress("x", job_id="j"), 409, False), (CredentialInvalid("x"), 422, False), (AssetInvalid("x"), 422, False)])
def test_new_errors_have_fixed_status_and_retryable(exc, status, retryable): ...
def test_source_failure_error_rejects_non_source_codes(): ...       # ErrorCode.NOT_FOUND -> ValueError
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_m2_contract.py -v`
Expected: FAIL — `SCHEMA_VERSION == 3` / import errors.

- [ ] **Step 3: Implement** the migration, model fields, error codes/classes, settings fields, `keystore.py`, `AppContext` fields, repository functions, dependency and marker changes, and fixture updates. Run `uv lock` after editing dependencies.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine -v && make engine-lint engine-typecheck`
Expected: all passed (M1 suite included); ruff and mypy clean.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock engine/frameflow tests
git commit -m "feat(engine): add M2 shared-contract additions (source columns, error codes, key store)"
```

---

## Task 3: FFmpeg tool resolution, media probe and synthetic media fixtures

**Files:**
- Create: `engine/frameflow/media/__init__.py`, `engine/frameflow/media/tools.py`, `engine/frameflow/media/probe.py`
- Modify: `tests/engine/conftest.py` (fixture `synthetic_media`), `tests/conftest.py` (skip hook uses `resolve_ffmpeg_tools`)
- Test: `tests/engine/test_media_probe.py`

**Interfaces:**
- Consumes: `SidecarSettings.ffmpeg_dir`, `MediaProbeFailed`.
- Produces:

```python
# media/tools.py
@dataclass(frozen=True)
class FfmpegTools:
    ffmpeg: Path | None
    ffprobe: Path | None
    def require(self) -> tuple[Path, Path]: ...          # ToolNotInstalled("FFmpeg is not installed") if either is None
def resolve_ffmpeg_tools(settings: SidecarSettings) -> FfmpegTools: ...
    # <ffmpeg_dir>/ffmpeg[.exe] and ffprobe[.exe] when ffmpeg_dir is set (missing file -> None); else shutil.which

# media/probe.py  (M3 extends these dataclasses additively; it does not re-create them)
@dataclass(frozen=True)
class VideoStreamInfo: index: int; codec_name: str; pix_fmt: str | None; width: int; height: int; rotation: int; frame_rate: float | None
    # rotation in {0, 90, 180, 270}
@dataclass(frozen=True)
class AudioStreamInfo: index: int; codec_name: str; sample_rate: int | None; channels: int | None
@dataclass(frozen=True)
class MediaProbe:
    format_names: tuple[str, ...]; duration_ms: int; video: VideoStreamInfo | None
    audio: tuple[AudioStreamInfo, ...]; subtitle_stream_count: int
    @property
    def display_width(self) -> int | None: ...           # swapped when rotation in {90, 270}
    @property
    def display_height(self) -> int | None: ...
def parse_ffprobe_json(data: Mapping[str, object]) -> MediaProbe: ...     # MediaProbeFailed on missing/invalid duration
def probe_media(ffprobe: Path, path: Path,
                run: Callable[..., subprocess.CompletedProcess[bytes]]) -> MediaProbe: ...
    # run(argv, timeout_s=60): ctx.run_subprocess in handlers
    # argv: [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", "--", str(path)]
    # rc != 0 or invalid JSON -> MediaProbeFailed (message without the path)
```

Parsing rules: `duration_ms = int((Decimal(format.duration) * 1000).quantize(Decimal(1), ROUND_HALF_UP))`; first `codec_type == "video"` stream whose `disposition.attached_pic != 1` is the video; `rotation = (-int(display_matrix_rotation)) % 360` from `side_data_list[*].rotation`, else `int(tags.rotate) % 360`, else 0, normalized to the nearest multiple of 90; `frame_rate` from `avg_frame_rate` `"n/d"` (`d == 0` → `None`).

`synthetic_media` (session scope, `requires_ffmpeg`): generates into a session temp dir and returns `dict[str, Path]`:
- `"h264_mp4"`: `testsrc2` 320×240 25 fps 2.0 s + 440 Hz sine, `libx264 -pix_fmt yuv420p`, AAC, `-movflags +faststart`.
- `"mpeg4_mkv"`: `testsrc2` 640×480 2.0 s, `mpeg4` video, `pcm_s16le` audio, Matroska.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_media_probe.py
def test_parse_rotated_portrait_swaps_display_dims():
    p = parse_ffprobe_json(probe_json(video=dict(width=1920, height=1080, side_data_list=[{"rotation": -90}])))
    assert p.video.rotation == 90 and (p.display_width, p.display_height) == (1080, 1920)
def test_parse_duration_rounds_half_up_and_frame_rate_fraction():
    p = parse_ffprobe_json(probe_json(duration="12.3455", video=dict(avg_frame_rate="30000/1001")))
    assert p.duration_ms == 12346 and p.video.frame_rate == pytest.approx(29.97, abs=0.01)
def test_parse_ignores_attached_picture_and_counts_subtitles(): ...
def test_parse_without_video_stream_has_video_none(): ...
def test_parse_missing_duration_raises_media_probe_failed(): ...
def test_resolve_ffmpeg_tools_prefers_configured_dir(tmp_path, sidecar_settings): ...   # fake executables in dir -> those paths; missing ffprobe -> None
@pytest.mark.requires_ffmpeg
def test_probe_media_on_synthetic_clip(synthetic_media, ffmpeg_tools):
    p = probe_media(ffmpeg_tools.ffprobe, synthetic_media["h264_mp4"], run=plain_run)
    assert p.video.codec_name == "h264" and p.video.pix_fmt == "yuv420p" and (p.display_width, p.display_height) == (320, 240)
    assert abs(p.duration_ms - 2000) <= 50 and p.audio[0].codec_name == "aac"
@pytest.mark.requires_ffmpeg
def test_probe_media_on_corrupt_file_raises(tmp_path, ffmpeg_tools): ...   # b"not media" -> MediaProbeFailed
```

`probe_json(...)` builds a minimal ffprobe dict in the test module; `plain_run` wraps `run_cancellable_subprocess` with a fresh `CancelToken`; fixture `ffmpeg_tools` = `resolve_ffmpeg_tools(sidecar_settings)` (added to conftest).

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_media_probe.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.tools`.

- [ ] **Step 3: Implement** `media/tools.py`, `media/probe.py`, the fixtures and the skip hook.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_media_probe.py -v`
Expected: all passed (FFmpeg-marked tests skipped only where FFmpeg is absent).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media tests/conftest.py tests/engine/conftest.py tests/engine/test_media_probe.py
git commit -m "feat(media): add ffmpeg tool resolution and ffprobe parsing"
```

---

## Task 4: Source references — URL/share-text parsing, sanitization, platform IDs, local files

**Files:**
- Create: `engine/frameflow/media/sources/__init__.py`, `media/sources/base.py`, `media/sources/bilibili.py`, `media/sources/douyin.py`, `media/sources/local.py` (reference part only; adapters added in Task 7)
- Test: `tests/engine/test_source_references.py`

**Interfaces:**
- Consumes: `Platform`, `SourceReferenceInvalid`, `SourceVideo`.
- Produces:

```python
# base.py
class SourceInput(ApiModel):                    # also the API request item (Task 11)
    kind: Literal["url", "file"]
    value: str = Field(min_length=1, max_length=4096)
@dataclass(frozen=True)
class SourceReference:
    platform: Platform
    source_ref: str                 # sanitized https URL, or file URI for local
    platform_source_id: str | None  # known from the URL when parsable; else filled after inspect
    local_path: Path | None         # local only, resolved absolute
@dataclass(frozen=True)
class SourceMetadata: platform: Platform; platform_source_id: str | None; title: str | None; duration_ms: int | None
@dataclass(frozen=True)
class DownloadedSource: path: Path; ext: str; sha256: str; size_bytes: int
class SourceAdapter(Protocol):
    platform: Platform
    config_id: str                                                   # goes into producer_config_hash
    def inspect(self, ref: SourceReference, ctx: JobContext) -> SourceMetadata: ...
    def download(self, ref: SourceReference, ctx: JobContext, dest_dir: Path) -> DownloadedSource: ...
def parse_source_input(item: SourceInput, *, disabled: frozenset[Platform] = frozenset()) -> SourceReference: ...
def reference_from_source(source: SourceVideo) -> SourceReference: ...
# bilibili.py / douyin.py
def parse_bilibili_url(url: SplitResult) -> SourceReference | None    # None = host not Bilibili
def parse_douyin_url(url: SplitResult) -> SourceReference | None
# local.py
ALLOWED_LOCAL_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".flv", ".avi"})
def parse_local_path(value: str) -> SourceReference
```

URL rules (`parse_source_input` with `kind="url"`):

```
text = value.strip(); find the first match of r"https?://[^\s<>\"'，。！？、；：（）【】《》]+" -> else invalid ("no URL found")
strip trailing ".,;:!?)]" characters; urlsplit; scheme http is upgraded to https; userinfo present -> invalid
host = hostname.lower() (IDNA); port present -> invalid
Bilibili hosts: bilibili.com, www.bilibili.com, m.bilibili.com, b23.tv
  /video/(BV[0-9A-Za-z]{10})/?  -> id "BV…";  /video/av(\d+)/? -> id "av<digits>"
  query p (positive int) kept: p > 1 -> id "<id>_p<p>", ref keeps "?p=<p>"; every other query param and the fragment dropped
  canonical ref "https://www.bilibili.com/video/<BV|av…>[?p=N]"; b23.tv/<code> -> ref "https://b23.tv/<code>", id None
Douyin hosts: douyin.com, www.douyin.com, v.douyin.com, iesdouyin.com, www.iesdouyin.com
  /video/(\d{15,21}) or /share/video/(\d{15,21}) or query modal_id=(\d{15,21}) -> ref "https://www.douyin.com/video/<id>", id <id>
  v.douyin.com/<code>/ -> ref "https://v.douyin.com/<code>/", id None
other hosts (including look-alikes such as bilibili.com.evil.com) -> invalid ("unsupported site")
platform in disabled -> invalid ("<platform> sources are disabled")
```

Local rules (`kind="file"`): path must be absolute, exist, be a regular file (symlinks resolved), size > 0, extension (case-insensitive) in `ALLOWED_LOCAL_EXTENSIONS`, readable; `source_ref = resolved.as_uri()`; `platform_source_id = None`. `reference_from_source` reverses both (`file:` URIs → `local_path` via `Path.from_uri`-equivalent parsing; it does not re-check the filesystem). Every invalid case raises `SourceReferenceInvalid(message, field="value")` whose message never echoes cookies or query strings.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_source_references.py
@pytest.mark.parametrize("raw,ref,pid", [
    ("https://www.bilibili.com/video/BV1GJ411x7h7?spm_id_from=333.1007&vd_source=abc#reply",
     "https://www.bilibili.com/video/BV1GJ411x7h7", "BV1GJ411x7h7"),
    ("http://m.bilibili.com/video/BV1GJ411x7h7/?p=2&share_source=copy", "https://www.bilibili.com/video/BV1GJ411x7h7?p=2", "BV1GJ411x7h7_p2"),
    ("https://www.bilibili.com/video/BV1GJ411x7h7?p=1", "https://www.bilibili.com/video/BV1GJ411x7h7", "BV1GJ411x7h7"),
    ("https://www.bilibili.com/video/av170001", "https://www.bilibili.com/video/av170001", "av170001"),
    ("https://b23.tv/xYz123?share_medium=android", "https://b23.tv/xYz123", None),
    ("https://www.douyin.com/video/7301234567890123456?previous_page=app_code_link", "https://www.douyin.com/video/7301234567890123456", "7301234567890123456"),
    ("https://www.douyin.com/jingxuan?modal_id=7301234567890123456", "https://www.douyin.com/video/7301234567890123456", "7301234567890123456"),
    ("https://www.iesdouyin.com/share/video/7301234567890123456/?region=CN", "https://www.douyin.com/video/7301234567890123456", "7301234567890123456"),
    ("https://v.douyin.com/iRNBho6/", "https://v.douyin.com/iRNBho6/", None)])
def test_urls_normalize_to_canonical_ref_and_id(raw, ref, pid): ...
def test_share_text_with_chinese_prose_extracts_sanitized_url():
    dy = parse_source_input(SourceInput(kind="url", value="7.43 复制打开抖音，看看【小明的作品】好看 https://v.douyin.com/iRNBho6/ a@B.Ys 12/31 LWz:/ "))
    assert (dy.platform, dy.source_ref) == ("douyin", "https://v.douyin.com/iRNBho6/")
    bb = parse_source_input(SourceInput(kind="url", value="【超好看的视频】 https://b23.tv/xYz123?share_medium=android&bbid=X，"))
    assert (bb.platform, bb.source_ref) == ("bilibili", "https://b23.tv/xYz123")
@pytest.mark.parametrize("raw", ["just text", "https://evil.com/video/BV1GJ411x7h7", "https://bilibili.com.evil.com/video/BV1GJ411x7h7",
    "https://user:pw@www.bilibili.com/video/BV1GJ411x7h7", "https://www.bilibili.com:8443/video/BV1GJ411x7h7", "javascript:alert(1)", "ftp://b23.tv/x"])
def test_rejects_unsupported_or_unsafe_urls(raw): ...           # SourceReferenceInvalid, code SOURCE_REFERENCE_INVALID
def test_disabled_platform_rejected(): ...
def test_local_file_reference_with_unicode_path_round_trips(tmp_path):
    f = tmp_path / "Thư mục có dấu" / "video 1.MP4"; f.parent.mkdir(); f.write_bytes(b"\x00" * 8)
    ref = parse_source_input(SourceInput(kind="file", value=str(f)))
    assert ref.platform == "local" and ref.source_ref.startswith("file:") and ref.local_path == f.resolve()
    assert reference_from_source(fake_source(platform="local", source_ref=ref.source_ref)).local_path == f.resolve()
@pytest.mark.parametrize("case", ["relative", "missing", "directory", "empty", "txt_extension"])
def test_local_file_reference_rejections(tmp_path, case): ...
def test_reference_from_source_restores_url_platform_id(): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_source_references.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.media.sources`.

- [ ] **Step 3: Implement** `base.py` (types and dispatch), `bilibili.py`, `douyin.py`, `local.py` reference parsing per the rules above.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_source_references.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/sources tests/engine/test_source_references.py
git commit -m "feat(sources): parse and sanitize Bilibili, Douyin and local source references"
```

---

## Task 5: Managed yt-dlp — baseline install, verified update, rollback

**Files:**
- Create: `engine/frameflow/tools/__init__.py`, `tools/ytdlp.py`, `tools/releases.py`, `tools/update.py`, `tests/fixtures/tools/fake_ytdlp.py`
- Modify: `tests/engine/conftest.py` (fixtures `fake_ytdlp`, `ytdlp_tool`, `fake_release_source`)
- Test: `tests/engine/test_tools.py`

**Interfaces:**
- Consumes: `ToolInstall`, `insert_tool_install`, `activate_tool_install`, `get_active_tool_install`, `list_tool_installs`, `get_tool_install`, `list_jobs`, `check_attempt_fence`, `sha256_file`, `JobContext`, `HandlerOutcome`, `CancelToken`, `run_cancellable_subprocess`, Task 2 tool errors.
- Produces:

```python
# tools/ytdlp.py
YTDLP_ASSET_NAMES: Mapping[str, str] = {"darwin": "yt-dlp_macos", "win32": "yt-dlp.exe", "linux": "yt-dlp_linux"}
VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
def ytdlp_asset_name() -> str: ...                              # by sys.platform; KeyError -> ToolNotInstalled
def default_launcher(path: Path) -> list[str]: ...              # [str(path)]
@dataclass(frozen=True)
class YtDlpTool:
    app_data_dir: Path
    launcher: Callable[[Path], list[str]] = default_launcher
    def install_dir(self, version: str) -> Path: ...            # <app-data>/tools/yt-dlp/<version>; version !~ VERSION_RE -> ToolUpdateFailed
    def absolute_path(self, install: ToolInstall) -> Path: ...  # app_data_dir / normalize_rel_path(install.path)
    def require_active(self, conn: sqlite3.Connection) -> ToolInstall: ...   # ToolNotInstalled when no active row or file missing
    def argv(self, install: ToolInstall, *args: str) -> list[str]: ...       # launcher(absolute_path) + list(args)
def install_baseline_ytdlp(db: Database, tool: YtDlpTool, bundled_tools_dir: Path | None,
                           run: Callable[[list[str]], subprocess.CompletedProcess[bytes]]) -> ToolInstall | None: ...

# tools/releases.py
@dataclass(frozen=True)
class Release: version: str; assets: Mapping[str, str]          # asset name -> https download URL
class ReleaseSource(Protocol):
    def latest(self) -> Release: ...
    def fetch(self, url: str, dest: Path, *, cancel: CancelToken, max_bytes: int) -> None: ...
class GitHubReleaseSource:
    LATEST_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
    ALLOWED_HOSTS = frozenset({"api.github.com", "github.com", "objects.githubusercontent.com",
                               "release-assets.githubusercontent.com"})
    def __init__(self, *, transport: httpx.BaseTransport | None = None, timeout_s: float = 30.0) -> None: ...
def parse_sha256sums(text: str) -> dict[str, str]: ...          # "<64 hex>  <name>" lines; others ignored

# tools/update.py
SUMS_ASSET = "SHA2-256SUMS"
MAX_BINARY_BYTES = 100 * 1024 * 1024
def handle_tool_update(ctx: JobContext, *, tool: YtDlpTool, releases: ReleaseSource) -> HandlerOutcome: ...
@contextmanager
def tool_operation_lock(app_data_dir: Path) -> Iterator[None]: ...  # shared threading lock + portalocker, bounded wait
def rollback_ytdlp(db: Database, tool: YtDlpTool,
                   run: Callable[[list[str]], subprocess.CompletedProcess[bytes]]) -> ToolInstall: ...
```

Decisions:
- `ToolInstall.path` is stored relative to `<app-data>` (POSIX form, e.g. `tools/yt-dlp/2026.11.30/yt-dlp_macos`), so the app-data folder can move.
- `GitHubReleaseSource` uses `httpx.Client(follow_redirects=False)`, follows at most 5 redirects manually, requires `https` and a host in `ALLOWED_HOSTS` on every hop, sends `User-Agent: FrameFlow/<__version__>`, streams `fetch` to `dest` with a running byte count (`> max_bytes` → `ToolUpdateFailed`) and `cancel.raise_if_cancelled()` per chunk. `latest()` reads `tag_name` (must match `VERSION_RE`) and `assets[*].name/browser_download_url`. Network errors → `ToolUpdateFailed` (retryable).

Baseline install (startup):

```
if get_active_tool_install(conn, "yt-dlp") is not None or bundled_tools_dir is None: return None
src = bundled_tools_dir / ytdlp_asset_name(); missing -> log warning, return None
version = run(tool.launcher(src) + ["--version"]).stdout.strip(); rc != 0 or !VERSION_RE -> log, return None
copy src -> install_dir(version)/<asset name> (temp + os.replace), chmod 0o755; sha256_file
with tool_operation_lock(app_data_dir):
    tx: recheck no active install; insert_tool_install(is_active=False) + activate_tool_install
```

Update handler:

```
release = releases.latest(); ctx.progress(0.05, "checking for updates")
active = tool.require_active-or-None
if active and active.version == release.version: return HandlerOutcome("completed")   # progress "already up to date"
asset = ytdlp_asset_name(); asset or SUMS_ASSET missing from release -> ToolUpdateFailed
fetch SUMS_ASSET -> work_dir; expected = parse_sha256sums(...).get(asset) or ToolChecksumMismatch
fetch asset -> work_dir/asset (max MAX_BINARY_BYTES); sha256_file != expected -> delete it, ToolChecksumMismatch
dest = install_dir(release.version)/asset; if a ToolInstall row for this version exists with the same sha -> reuse it
else copy (temp + os.replace), chmod 0o755
smoke = ctx.run_subprocess(tool.argv-for(dest, "--version"), timeout_s=60)
rc != 0 or stdout.strip() != release.version -> remove dest dir if newly created; ToolSmokeTestFailed
with tool_operation_lock(ctx.app_data_dir):
    tx: check_attempt_fence(conn, job_id, attempt_id, input_snapshot_hash); recheck active version; insert_tool_install (if new); activate_tool_install
return HandlerOutcome("completed")
```

Tool-operation serialization: `tool_operation_lock(app_data_dir)` is a shared thread + portalocker file lock at `tools/yt-dlp/.operation.lock`. Update enqueue, baseline activation, update-handler activation and rollback use it (lock first, DB transaction second; bounded lock wait -> TOOL_UPDATE_IN_PROGRESS). The handler may prepare/download outside the lock but rechecks active version inside it before activation. No network/filesystem I/O in write transactions.

Rollback (synchronous, not a job):

```
with tool_operation_lock(app_data_dir):   # spans selection, smoke test and activation; enqueue cannot race
  in-progress = any tool_update job in queued/running -> ToolUpdateInProgress(job_id)
  candidates = list_tool_installs(conn, "yt-dlp") not active, newest installed_at first, whose file exists and sha256 matches
  none -> ToolRollbackUnavailable
  smoke-test the candidate (`--version` equals its version) outside any transaction -> else ToolSmokeTestFailed
  tx: recheck queued/running updates and active install ID unchanged (CAS); activate_tool_install(candidate.id)
# lock released only after commit; rolling back again returns to newer version
```

Fake yt-dlp (`tests/fixtures/tools/fake_ytdlp.py`, stdlib only): `VERSION = "2026.11.01"` constant (tests write variants by text replacement); `--version` prints `VERSION`; otherwise loads scenarios from `$FAKE_YTDLP_SCENARIOS` (JSON keyed by the URL after `--`), appends `{"argv": argv, "cookie_file_existed": bool}` to `$FAKE_YTDLP_LOG` (never cookie contents), honours `stderr`, `exit_code`, `sleep_s`, `echo_cookies_to_stderr`; with `--dump-single-json` prints `info`; with `-o <template>` copies `media` to the template with `%(ext)s` → the media file's extension and prints the final path (the `--print after_move:filepath` contract). Fixture `fake_ytdlp` returns an object with `script`, `scenario(url, **fields)`, `calls()`, `install(db, app_data_dir, version=...) -> ToolInstall` (copies the script as the active install); fixture `ytdlp_tool` = `YtDlpTool(app_data_dir, launcher=lambda p: [sys.executable, str(p)])`; fixture `fake_release_source` serves in-memory bytes for `latest()`/`fetch()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_tools.py
def test_baseline_installed_on_first_launch_and_not_reinstalled(app_db, ytdlp_tool, tmp_path, fake_ytdlp):
    bundled = tmp_path / "bundled"; bundled.mkdir(); shutil.copy(fake_ytdlp.script, bundled / ytdlp_asset_name())
    first = install_baseline_ytdlp(app_db, ytdlp_tool, bundled, run=plain_run)
    assert first.version == "2026.11.01" and first.is_active and first.path == f"tools/yt-dlp/2026.11.01/{ytdlp_asset_name()}"
    assert install_baseline_ytdlp(app_db, ytdlp_tool, bundled, run=plain_run) is None
    assert len(list_tool_installs(app_db.connection(), "yt-dlp")) == 1
def test_baseline_missing_leaves_no_install(app_db, ytdlp_tool, tmp_path): ...
def test_update_installs_verified_release_and_keeps_previous(app_db, ytdlp_tool, fake_ytdlp, fake_release_source, job_context, make_job):
    old = fake_ytdlp.install(app_db, ytdlp_tool.app_data_dir, version="2026.11.01")
    fake_release_source.publish(version="2026.12.01", binary=fake_script_bytes("2026.12.01"))     # sums computed correctly
    out = handle_tool_update(job_context(make_job(kind="tool_update", project_id=None, source_video_id=None, state="queued")),
                             tool=ytdlp_tool, releases=fake_release_source)
    assert out.state == "completed"
    assert get_active_tool_install(conn, "yt-dlp").version == "2026.12.01"
    assert ytdlp_tool.absolute_path(old).exists() and {i.version for i in list_tool_installs(conn, "yt-dlp")} == {"2026.11.01", "2026.12.01"}
def test_checksum_mismatch_keeps_active_version_and_installs_nothing(...):
    # publish with wrong digest in SHA2-256SUMS -> raises ToolChecksumMismatch; active still 2026.11.01;
    # no tools/yt-dlp/2026.12.01 dir; one install row
def test_missing_checksum_entry_is_checksum_mismatch(...): ...
def test_smoke_test_failure_keeps_old_version(...):
    # binary prints "garbage" for --version -> ToolSmokeTestFailed; active unchanged; new dir removed
def test_update_noop_when_already_latest(...): ...                    # completed, no fetch calls, one install row
def test_update_rejects_path_like_version_tag(...): ...               # tag "../../evil" -> ToolUpdateFailed, nothing written outside tools/
def test_rollback_switches_to_previous_and_back(app_db, ytdlp_tool, fake_ytdlp): ...
def test_rollback_unavailable_without_previous(...): ...              # ToolRollbackUnavailable
def test_rollback_skips_previous_with_missing_or_modified_file(...): ...
def test_rollback_refused_while_update_job_queued(...): ...           # ToolUpdateInProgress, details.job_id
def test_github_release_source_parses_latest_and_follows_allowed_redirect(): ...   # httpx.MockTransport
def test_github_release_source_rejects_foreign_redirect_and_http(): ...            # redirect to https://evil.example -> ToolUpdateFailed
def test_parse_sha256sums(): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_tools.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.tools`.

- [ ] **Step 3: Implement** `tools/ytdlp.py`, `tools/releases.py`, `tools/update.py`, the fake script and fixtures as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_tools.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/tools tests/fixtures/tools tests/engine/conftest.py tests/engine/test_tools.py
git commit -m "feat(tools): manage standalone yt-dlp with verified update and rollback"
```

---

## Task 6: Source credentials — cookies.txt validation, encrypted storage, per-invocation temp file, scrub

**Files:**
- Create: `engine/frameflow/media/sources/credentials.py`
- Test: `tests/engine/test_source_credentials.py`

**Interfaces:**
- Consumes: `KeyStore`, `SourceCredential`, `upsert_source_credential`, `get_source_credential`, `delete_source_credential`, `record_credential_result`, `register_secret`, `CredentialInvalid`, `CredentialUnreadable`, `Platform`.
- Produces:

```python
COOKIE_DOMAINS: Mapping[Platform, tuple[str, ...]] = {Platform.bilibili: ("bilibili.com",),
                                                      Platform.douyin: ("douyin.com", "iesdouyin.com")}
MAX_COOKIE_FILE_BYTES = 1_048_576
KEY_NAME = "source-cookies-key"
@dataclass(frozen=True)
class CookieJar: text: str; cookie_count: int; values: tuple[str, ...]     # text = normalized Netscape file, platform cookies only
def parse_cookies_txt(platform: Platform, data: bytes) -> CookieJar: ...
def credentials_dir(app_data_dir: Path) -> Path: ...         # <app-data>/credentials (0700)
def credential_tmp_dir(app_data_dir: Path) -> Path: ...      # <app-data>/tmp/credentials (0700)
def scrub_credential_tmp(app_data_dir: Path) -> int: ...     # deletes every entry (files and dirs), recreates 0700; returns count
class CredentialStore:
    def __init__(self, db: Database, app_data_dir: Path, keystore: KeyStore) -> None: ...
    def import_cookies(self, platform: Platform, data: bytes) -> SourceCredential: ...
    def delete(self, platform: Platform) -> bool: ...
    @contextmanager
    def temporary_cookie_file(self, platform: Platform) -> Iterator[Path | None]: ...
    def record_result(self, platform: Platform, *, success: bool, failure_code: ErrorCode | None = None) -> None: ...
```

Rules:
- `parse_cookies_txt`: `len(data) > MAX_COOKIE_FILE_BYTES` → invalid; must decode as UTF-8 (BOM stripped) without NUL bytes; blank lines and `#` comments skipped except the `#HttpOnly_` prefix, which marks a cookie line; each cookie line has exactly 7 tab-separated fields (domain, `TRUE|FALSE`, path, `TRUE|FALSE`, integer expiry, name, value); malformed lines → invalid with the 1-based line number (never the content); only cookies whose domain (leading `.` removed) equals or ends with `"." +` a `COOKIE_DOMAINS[platform]` entry are kept; zero kept → invalid ("no <platform> cookies found"). `platform == local` → invalid.
- Credential serialization: `credential_store_lock(app_data_dir)` combines a process-wide threading lock and `portalocker.Lock(app_data_dir / "credentials/.store.lock")`, in that order. Every import/delete and every read+decrypt snapshot takes this same cross-platform, cross-process lock. Import holds it from keystore get-or-create through encrypted-file publication and SourceCredential DB commit. Thus two first imports cannot create competing shared keys. No keychain/file I/O occurs in the DB transaction: prepare encrypted bytes first under the lock, atomically publish, then commit its row; readers also take the lock. Never delete/rotate the shared key during platform deletion.
- Encryption: AES-256-GCM (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`); key = 32 random bytes, base64url in `keystore[KEY_NAME]`, created on first import and reused; file `credentials/<platform>.cookies.enc` = `b"FFCK1" + nonce(12) + ciphertext`, AAD `b"frameflow-cookies:" + platform`; written via temp file (`O_CREAT|O_EXCL`, mode 0o600) + `os.replace`. `import_cookies` upserts `SourceCredential(kind="cookies_txt", encrypted_path="credentials/<platform>.cookies.enc", imported_at=now, last_success_at=None, last_failure_at=None, last_failure_code=None, status="unverified")`; `encrypted_path` is relative to `<app-data>`.
- `temporary_cookie_file`: no credential row → yields `None`; key missing, file missing, bad magic or failed authentication → `CredentialUnreadable` and `record_result(success=False, failure_code=CREDENTIAL_UNREADABLE)`; otherwise `register_secret(value)` for every non-empty cookie value, including lengths 1–5 (no length exemption); empty values are not secrets, writes `tmp/credentials/<uuid4>.txt` with `os.open(..., O_CREAT|O_EXCL|O_WRONLY, 0o600)`, yields the path and unlinks it in `finally` (missing file ignored).
- `record_result`: wraps `record_credential_result` in its own transaction (`success=True` → `working`, `last_success_at`; failure → `failing`, `last_failure_at`, `last_failure_code`).
- On Windows `chmod` modes are best-effort; the files sit in the per-user app-data directory.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_source_credentials.py
COOKIES = ("# Netscape HTTP Cookie File\n"
           ".bilibili.com\tTRUE\t/\tTRUE\t1893456000\tSESSDATA\tsess-value-abc123\n"
           "#HttpOnly_.bilibili.com\tTRUE\t/\tTRUE\t1893456000\tbili_jct\tjct-value-def456\n"
           ".example.com\tTRUE\t/\tFALSE\t1893456000\tother\tother-value-zzz999\n")
def test_parse_cookies_txt_keeps_only_platform_domains():
    jar = parse_cookies_txt(Platform.bilibili, COOKIES.encode())
    assert jar.cookie_count == 2 and "other-value-zzz999" not in jar.text and set(jar.values) == {"sess-value-abc123", "jct-value-def456"}
@pytest.mark.parametrize("data", [b"", b"\x89PNG\r\n\x1a\n", b"hello world\n", COOKIES.replace("bilibili", "youtube").encode(),
                                  b"#" * (MAX_COOKIE_FILE_BYTES + 1), ".bilibili.com\tTRUE\t/\n".encode()])
def test_parse_cookies_txt_rejections(data): ...                         # CredentialInvalid, code CREDENTIAL_INVALID
def test_import_encrypts_file_and_never_stores_plaintext(app_db, app_data_dir, keystore):
    cred = CredentialStore(app_db, app_data_dir, keystore).import_cookies(Platform.bilibili, COOKIES.encode())
    blob = (app_data_dir / cred.encrypted_path).read_bytes()
    assert blob.startswith(b"FFCK1") and b"sess-value-abc123" not in blob and cred.status == "unverified"
    assert b"sess-value-abc123" not in (app_data_dir / "frameflow.db").read_bytes()
def test_temporary_cookie_file_is_owner_only_and_deleted_after_use(app_db, app_data_dir, keystore):
    store = CredentialStore(app_db, app_data_dir, keystore); store.import_cookies(Platform.bilibili, COOKIES.encode())
    with store.temporary_cookie_file(Platform.bilibili) as p:
        assert p.parent == app_data_dir / "tmp" / "credentials" and "sess-value-abc123" in p.read_text()
        if os.name == "posix": assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert not p.exists()
    with pytest.raises(RuntimeError), store.temporary_cookie_file(Platform.bilibili) as p2: raise RuntimeError
    assert not p2.exists()
def test_temporary_cookie_file_registers_values_for_redaction(...): ...   # redact("x sess-value-abc123 y") masks the value
def test_temporary_cookie_file_none_without_credential(...): ...
def test_concurrent_first_imports_share_one_encryption_key(...): ...
    # two platform imports in threads and subprocesses -> both decrypt with surviving key; imports serialized
def test_cookie_values_of_lengths_one_to_five_are_redacted(...): ...
    # fake stderr echoes values outside header syntax; none survive logs/error_detail
def test_recovery_scrub_removes_orphaned_cookie_files(app_data_dir):
    d = app_data_dir / "tmp" / "credentials"; d.mkdir(parents=True, exist_ok=True); (d / "left.txt").write_text("SESSDATA=x"); (d / "sub").mkdir()
    assert scrub_credential_tmp(app_data_dir) == 2 and list(d.iterdir()) == []
def test_missing_key_or_tampered_file_raises_credential_unreadable_and_marks_failing(...): ...
def test_reimport_replaces_file_and_resets_status(...): ...                # failing -> re-import -> unverified, last_failure_code None
def test_record_result_updates_status(...): ...
def test_delete_removes_file_and_row(...): ...                             # returns True, then False
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_source_credentials.py -v`
Expected: FAIL — `ImportError: frameflow.media.sources.credentials`.

- [ ] **Step 3: Implement** `credentials.py` per the rules.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_source_credentials.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/sources/credentials.py tests/engine/test_source_credentials.py
git commit -m "feat(sources): store platform cookies encrypted with a keychain key"
```

---

## Task 7: Error classification and source adapters (yt-dlp for Bilibili/Douyin, local file)

**Files:**
- Create: `engine/frameflow/media/sources/errors.py`, `media/sources/ytdlp_adapter.py`
- Modify: `media/sources/bilibili.py`, `douyin.py`, `local.py` (adapter classes)
- Test: `tests/engine/test_sources.py`

**Interfaces:**
- Consumes: Task 4 types, `YtDlpTool`, `CredentialStore`, `FfmpegTools`, `JobContext`, `SourceFailureError`, `sha256` streaming, `redact`.
- Produces:

```python
# errors.py
@dataclass(frozen=True)
class SourceFailure: code: ErrorCode; message: str; suggestion: str | None; detail: str
def classify_ytdlp_failure(stderr: str, *, had_cookies: bool) -> SourceFailure: ...
# ytdlp_adapter.py
ALLOWED_DOWNLOAD_EXTENSIONS = frozenset({"mp4", "mkv", "webm", "flv", "mov", "m4v"})
class YtDlpAdapter:                                         # implements SourceAdapter
    def __init__(self, platform: Platform, *, tool: YtDlpTool, credentials: CredentialStore,
                 ffmpeg: FfmpegTools) -> None: ...
    config_id: str                                          # "ytdlp:<platform>:v1"
# bilibili.py / douyin.py
class BilibiliAdapter(YtDlpAdapter): ...                    # platform fixed; isolation point for site-specific flags
class DouyinAdapter(YtDlpAdapter): ...
# local.py
class LocalFileAdapter:                                     # implements SourceAdapter; config_id "local:v1"
    def __init__(self, *, chunk_size: int = 8 * 1024 * 1024) -> None: ...
```

Classification (case-insensitive, first matching rule wins; `detail` = `redact()` of the last line starting with `ERROR:`, query strings removed from any URL, truncated to 500 chars):

| Order | Patterns (any) | Code | Suggestion |
|---|---|---|---|
| 1 | `fresh cookies`, `--cookies`, `cookies-from-browser`, `login required`, `log in`, `sign in`, `registered users`, `需要登录`, `请先登录`, `会员` | `SOURCE_AUTH_REQUIRED` | "Import fresh cookies for this platform, or update yt-dlp." |
| 2 | `http error 429`, `too many requests`, `rate limit`, `http error 412`, `风控` | `SOURCE_RATE_LIMITED` | "Wait and retry later." |
| 3 | `video unavailable`, `has been removed`, `private video`, `not available in your country`, `geo restrict`, `http error 404`, `视频不见了`, `已删除`, `不存在` | `SOURCE_UNAVAILABLE` | None |
| 4 | `unable to download webpage` together with `urlopen error`/`timed out`/`name or service not known`/`nodename nor servname`/`connection reset`/`getaddrinfo` | `SOURCE_NETWORK_ERROR` | "Check the internet connection and retry." |
| 5 | anything else | `SOURCE_EXTRACTOR_FAILED` | "Update yt-dlp in Settings and retry." |

yt-dlp argv (every invocation; `<cookies>` = `["--cookies", str(path)]` only when a credential exists):

```
inspect:  argv(active, "--ignore-config", "--no-playlist", "--no-warnings", "--no-progress", "--no-cache-dir",
               "--dump-single-json", "--skip-download", *<cookies>, "--", ref.source_ref)          timeout 180 s
download: argv(active, "--ignore-config", "--no-playlist", "--no-warnings", "--no-progress", "--no-cache-dir",
               "--no-mtime", "-f", "bv*+ba/b", "--merge-output-format", "mp4/mkv",
               "--ffmpeg-location", str(ffmpeg.ffmpeg), "-o", str(dest_dir / "original.%(ext)s"),
               "--print", "after_move:filepath", *<cookies>, "--", ref.source_ref)                  no timeout
```

Each call opens its own `credentials.temporary_cookie_file(platform)` around the subprocess (per-invocation file). Inspect output is parsed in memory and never written to disk (yt-dlp info JSON can contain cookie headers and signed URLs). After a call that used cookies: success → `record_result(success=True)`; `SOURCE_AUTH_REQUIRED` → `record_result(success=False, failure_code=SOURCE_AUTH_REQUIRED)`; other failures leave the credential status unchanged. Inspect: `rc != 0` → `SourceFailureError(classified)`; JSON missing `id` or `_type == "playlist"` → `SOURCE_EXTRACTOR_FAILED`; `duration` seconds → ms (half-up). Download: final path = last non-empty stdout line, must resolve inside `dest_dir` with an extension in `ALLOWED_DOWNLOAD_EXTENSIONS`, else `SOURCE_EXTRACTOR_FAILED`; then streamed SHA-256. `LocalFileAdapter.inspect` re-checks the file (missing/unreadable → `SourceFailureError(SOURCE_UNAVAILABLE)`) and returns `title = path.stem`; `download` copies to `dest_dir/original<ext lowercased>` in `chunk_size` chunks, hashing and calling `ctx.cancel.raise_if_cancelled()` after each chunk.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_sources.py
@pytest.mark.parametrize("stderr,code", [
    ("ERROR: [Douyin] 7301234567890123456: Fresh cookies (not necessarily logged in) are needed", "SOURCE_AUTH_REQUIRED"),
    ("ERROR: [BiliBili] BV1xx: This video is only available for registered users. Use --cookies-from-browser or --cookies", "SOURCE_AUTH_REQUIRED"),
    ("ERROR: [BiliBili] BV1xx: 需要登录", "SOURCE_AUTH_REQUIRED"),
    ("ERROR: Unable to download JSON metadata: HTTP Error 412: Precondition Failed", "SOURCE_RATE_LIMITED"),
    ("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", "SOURCE_RATE_LIMITED"),
    ("ERROR: [BiliBili] BV1xx: 啊叻？视频不见了？", "SOURCE_UNAVAILABLE"),
    ("ERROR: [Douyin] 7301234567890123456: HTTP Error 404: Not Found", "SOURCE_UNAVAILABLE"),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 8] nodename nor servname provided, or not known>", "SOURCE_NETWORK_ERROR"),
    ("ERROR: [Douyin] 7301234567890123456: Unable to extract render data", "SOURCE_EXTRACTOR_FAILED"),
    ("Traceback (most recent call last): KeyError: 'aweme_detail'", "SOURCE_EXTRACTOR_FAILED")])
def test_classify_ytdlp_failures(stderr, code): assert classify_ytdlp_failure(stderr, had_cookies=False).code == code
def test_fresh_cookies_message_is_auth_required_with_update_suggestion():
    f = classify_ytdlp_failure("ERROR: [Douyin] x: Fresh cookies (not necessarily logged in) are needed", had_cookies=True)
    assert f.code == "SOURCE_AUTH_REQUIRED" and "update yt-dlp" in f.suggestion
def test_classification_detail_strips_signed_query_strings(): ...    # "…https://cdn.example/v.mp4?sign=abc&expires=1" -> no "sign=abc"
def test_ytdlp_inspect_argv_has_double_dash_and_per_call_cookie_file(fake_ytdlp, source_services, job_context, make_job, keystore):
    # credential imported; scenario info {"id": "BV1GJ411x7h7", "title": "标题", "duration": 12.5}
    meta = BilibiliAdapter(...).inspect(ref, ctx)
    call = fake_ytdlp.calls()[-1]
    assert call["argv"][-2:] == ["--", ref.source_ref] and call["cookie_file_existed"]
    assert "--ignore-config" in call["argv"] and meta == SourceMetadata("bilibili", "BV1GJ411x7h7", "标题", 12500)
    assert list((app_data_dir / "tmp" / "credentials").iterdir()) == []
def test_ytdlp_inspect_without_credential_has_no_cookie_args(...): ...
def test_ytdlp_inspect_playlist_or_missing_id_is_extractor_failed(...): ...
def test_ytdlp_download_returns_hashed_file_inside_dest(...): ...          # sha256 equals fixture file's sha256
def test_ytdlp_download_rejects_output_path_outside_dest(...): ...         # fake prints /tmp/elsewhere.mp4 -> SOURCE_EXTRACTOR_FAILED
def test_auth_failure_with_cookies_marks_credential_failing_and_success_marks_working(...): ...
def test_local_adapter_copies_with_hash_and_honours_cancel(tmp_path, job_context, make_job):
    # 3-chunk file, chunk_size=4; ctx.cancel.cancel() set by a wrapper after the first chunk -> JobCancelled
def test_local_adapter_missing_file_is_source_unavailable(...): ...
```

Create the `SourceServices` dataclass in `media/sources/services.py` in this task (fields/signature below in Task 8, no adapter imports at module top level); it has no startup/registration side effects yet. Task 8 extends this existing module with factories/hooks, it does not create the type again.

Fixture `source_services` (fully runnable here in `tests/engine/conftest.py`) builds `SourceServices` with `ytdlp_tool`, `CredentialStore(app_db, app_data_dir, keystore)`, `resolve_ffmpeg_tools(sidecar_settings)`, `fake_release_source`, installs the fake yt-dlp as the active version, and sets `app_context.source_services`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_sources.py -v`
Expected: FAIL — `ImportError: frameflow.media.sources.errors`.

- [ ] **Step 3: Implement** `errors.py`, `ytdlp_adapter.py`, the two platform adapters, `LocalFileAdapter`, the `SourceServices` container and the complete `source_services` fixture before running Task 7 tests.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_sources.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/sources tests/engine/conftest.py tests/engine/test_sources.py
git commit -m "feat(sources): add yt-dlp and local adapters with classified failures"
```

---

## Task 8: Download job handler, placement, source services and startup hooks

**Files:**
- Create: `engine/frameflow/media/sources/placement.py`, `media/sources/download_job.py`; extend existing Task 7 `media/sources/services.py`
- Modify (M1): `engine/frameflow/api/app.py` (`STARTUP_HOOKS`)
- Test: `tests/engine/test_download_job.py`

**Interfaces:**
- Consumes: adapters (Task 7), `scrub_credential_tmp`, `probe_media`, `get_source_video_for_project`, `find_duplicate_source`, `update_source_video`, `mark_sources_status`, `insert_artifact`, `get_artifact_by_path`, `set_extraction_config_source_hash`, `check_attempt_fence`, `register_handler`, `install_baseline_ytdlp`, `AppContext`.
- Produces:

```python
# services.py
@dataclass(frozen=True)
class SourceServices:
    app_data_dir: Path; ffmpeg: FfmpegTools; tool: YtDlpTool; credentials: CredentialStore
    releases: ReleaseSource; disabled_platforms: frozenset[Platform]
def get_source_services(ctx: AppContext) -> SourceServices: ...     # builds defaults once, caches on ctx.source_services
def adapter_for(platform: Platform, services: SourceServices) -> SourceAdapter: ...
def register_source_handlers(services: SourceServices) -> None: ...  # download, proxy (Task 9), tool_update
def source_job_input_hash(kind: JobKind, source: SourceVideo) -> str: ...
    # sha256_json({"kind", "source_id", "platform", "source_ref"}); M5's chain builder uses it for download/proxy jobs
# recovery-only destructive scrub, registered in RECOVERY_HOOKS (R22), never STARTUP_HOOKS:
def scrub_credentials_hook(ctx: AppContext) -> None: ...
# startup hooks appended after M1 migrations, in this order (two hooks):
def install_baseline_ytdlp_hook(ctx: AppContext) -> None: ...
def register_source_handlers_hook(ctx: AppContext) -> None: ...
# placement.py
def place_project_file(conn: sqlite3.Connection, project: Project, src: Path, rel: str) -> Path: ...
# download_job.py
def handle_download(ctx: JobContext, *, services: SourceServices) -> HandlerOutcome: ...
def fail_interrupted_downloads(db: Database) -> list[str]: ...      # downloading -> failed / SIDECAR_INTERRUPTED; returns IDs
def mark_interrupted_downloads(ctx: AppContext) -> None: ...        # recovery hook: fail_interrupted_downloads(ctx.db);
    # appended to frameflow.jobs.handlers.RECOVERY_HOOKS when services.py is imported (R18), never to STARTUP_HOOKS
THUMBNAIL_PROFILE = {"max_side": 640, "quality": 3, "version": 1}
```

`place_project_file`: `dest = resolve_project_path(project.root_path, normalize_rel_path(rel))`; if `dest` exists and `get_artifact_by_path(conn, project.id, rel)` returns a row → `FrameFlowError(INTERNAL_ERROR, "refusing to overwrite a registered artifact")`; if it exists unregistered (left by a crashed or fenced attempt) → unlink; `mkdir(parents)`; `os.replace(src, dest)`; return `dest`.

`handle_download` algorithm:

```
ctx.cancel.raise_if_cancelled()
# orphan scrub already ran under the worker lock in RECOVERY_HOOKS; do not scrub shared temp files per invocation
source = get_source_video_for_project(conn, ctx.job.source_video_id, ctx.job.project_id) or NotFound
existing = source_path artifact (get_artifact_by_path) if source.source_status == downloaded
if existing and existing.status == ready and its file exists with expected size/hash: return completed(output_artifact_id=existing.id)
# missing/stale original -> regenerate into this attempt
# artifact rows and registered paths are immutable; never insert a second row under an old path
tx: check_attempt_fence; update_source_video(source_status=downloading, error_code=None, duplicate_of_source_id=None)
ref = reference_from_source(source); adapter = adapter_for(source.platform, services); placed = []
try:
    meta = adapter.inspect(ref, ctx); ctx.progress(0.15, "Inspected source")
    ctx.cancel.raise_if_cancelled()
    pid = meta.platform_source_id or source.platform_source_id
    dup = pid and find_duplicate_source(conn, project, platform, platform_source_id=pid, source_hash=None) not source
    dup -> fail(DUPLICATE_SOURCE, existing=dup.id)                                  # nothing downloaded
    dl = adapter.download(ref, ctx, ctx.work_dir / "download"); ctx.progress(0.7, "Downloaded")
    ctx.cancel.raise_if_cancelled()
    dup = find_duplicate_source(..., source_hash=dl.sha256) not source -> unlink dl.path; fail(DUPLICATE_SOURCE, existing)
    probe = probe_media(ffprobe, dl.path, run=ctx.run_subprocess); probe.video is None -> MediaProbeFailed
    ctx.cancel.raise_if_cancelled()
    thumb = ffmpeg argv [ffmpeg, -hide_banner, -nostdin, -ss, f"{min(1.0, duration_s/2):.3f}", -i, dl.path, -frames:v, 1,
                         -vf, "scale='min(640,iw)':'min(640,ih)':force_original_aspect_ratio=decrease", -q:v, 3, -n, work_dir/thumbnail.jpg]
            (autorotation stays on); rc != 0 -> MediaTranscodeFailed
    placed = [place_project_file(conn, project, dl.path, f"sources/{id}/generations/{ctx.attempt.id}/original.{dl.ext}"),
              place_project_file(conn, project, thumb, f"sources/{id}/generations/{ctx.attempt.id}/thumbnail.jpg")]
    tx: check_attempt_fence
        insert_artifact(kind=source, producer_step="download", producer_config_hash=sha256_json({"input_hash": ctx.job.input_snapshot_hash, "adapter": adapter.config_id,
                        "ytdlp_version": active version or None}))
        insert_artifact(kind=thumbnail, producer_step="thumbnail", producer_config_hash=sha256_json(THUMBNAIL_PROFILE))
        update_source_video(platform_source_id=pid, title=meta.title, source_hash, source_path, thumbnail_path,
                            duration_ms=probe.duration_ms, width=probe.display_width, height=probe.display_height,
                            frame_rate=probe.video.frame_rate, source_status=downloaded, error_code=None)
        set_extraction_config_source_hash(tx, source.id, dl.sha256)
      (DuplicateSource raised by the unique index inside this tx -> after rollback: fail(DUPLICATE_SOURCE, existing))
    return completed(output_artifact_id=source artifact id)
except SourceFailureError | MediaProbeFailed | MediaTranscodeFailed as e:
    unlink placed; fail(e.code, detail=e redacted)
except JobCancelled:
    unlink placed; tx: mark_sources_status(from downloading -> queued, error_code=None, source_ids=[id]); raise
except BaseException: unlink placed; raise                      # includes AttemptFenceRejected from the promotion tx
fail(code, existing=None, detail=None):
    tx: check_attempt_fence; update_source_video(source_status=failed, error_code=code, duplicate_of_source_id=existing)
    return HandlerOutcome("failed", error_code=code, error_detail=detail)
```

Batch counters, batch status and next-job enqueueing are not touched here (M5).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_download_job.py   (helpers: url_source(...) inserts a queued source; download_job(source) -> queued download job)
@pytest.mark.requires_ffmpeg
def test_missing_or_stale_download_retry_creates_new_immutable_generation(...): ...
    # old artifact row/path retained, unique path is attempt qualified; current source/thumbnail pointers advance together
def test_retry_after_download_commit_reuses_registered_result(...): ...
    # crash after promotion before apply_result -> next attempt returns same artifact, no second copy or row
def test_local_download_registers_source_and_thumbnail_and_updates_facts(app_db, project, synthetic_media, source_services, job_context, ...):
    src = local_source_in_preset_batch(synthetic_media["h264_mp4"])          # seeded ExtractionConfig with source_hash None
    ctx = job_context(download_job(src)); out = handle_download(ctx, services=source_services)
    s = get_source_video(conn, src.id)
    assert out.state == "completed" and s.source_status == "downloaded" and s.source_path == f"sources/{src.id}/generations/{ctx.attempt.id}/original.mp4"
    assert s.source_hash == sha256_file(synthetic_media["h264_mp4"]) and (s.width, s.height) == (320, 240) and abs(s.duration_ms - 2000) <= 50
    assert get_artifact(conn, out.output_artifact_id).kind == "source" and s.thumbnail_path == f"sources/{src.id}/generations/{ctx.attempt.id}/thumbnail.jpg"
    assert get_extraction_config(conn, src.id).source_hash == s.source_hash
@pytest.mark.requires_ffmpeg
def test_bilibili_download_with_fake_ytdlp_sets_platform_id_and_title(...): ...
@pytest.mark.requires_ffmpeg
def test_cancel_between_inspect_and_download_downloads_nothing(...):
    ctx.before_subprocess = lambda argv: ctx.cancel.cancel() if "-o" in argv else None
    with pytest.raises(JobCancelled): handle_download(ctx, services=source_services)
    assert get_source_video(conn, src.id).source_status == "queued" and not (project_root / "sources" / src.id).exists()
    assert all("-o" not in c["argv"] for c in fake_ytdlp.calls())
@pytest.mark.requires_ffmpeg
def test_cookie_file_deleted_when_job_cancelled_mid_download(...):
    # credential imported; download scenario sleep_s=30; threading.Timer(1.0, ctx.cancel.cancel)
    # -> JobCancelled within 10 s; tmp/credentials empty; no fake_ytdlp process alive
@pytest.mark.requires_ffmpeg
def test_cookie_values_absent_from_logs_and_error_detail(..., caplog):
    # inspect scenario exit 1, echo_cookies_to_stderr, stderr "ERROR: … Fresh cookies (not necessarily logged in) are needed"
    out = handle_download(ctx, services=source_services)
    assert out.state == "failed" and out.error_code == "SOURCE_AUTH_REQUIRED"
    assert "sess-value-abc123" not in caplog.text and "sess-value-abc123" not in (out.error_detail or "")
    assert get_source_credential(conn, Platform.douyin).status == "failing"
def test_short_link_duplicate_detected_after_inspect_without_downloading(...):
    existing = url_source("https://www.douyin.com/video/7301234567890123456")       # platform_source_id from URL
    short = url_source("https://v.douyin.com/iRNBho6/"); fake_ytdlp.scenario(short.source_ref, info={"id": "7301234567890123456", ...})
    out = handle_download(job_context(download_job(short)), services=source_services)
    s = get_source_video(conn, short.id)
    assert out.error_code == "DUPLICATE_SOURCE" and s.source_status == "failed" and s.duplicate_of_source_id == existing.id
    assert [("-o" in c["argv"]) for c in fake_ytdlp.calls()] == [False]
@pytest.mark.requires_ffmpeg
def test_duplicate_file_hash_detected_after_download(...):           # same bytes under two local paths -> second DUPLICATE_SOURCE, no sources/<id2>/ dir
@pytest.mark.requires_ffmpeg
def test_late_result_after_cancel_registers_nothing(...):
    # monkeypatch place_project_file wrapper: after placing, cancel_job(tx, job.id) in a separate tx
    # -> AttemptFenceRejected; no artifacts for the source; sources/<id>/ files removed
@pytest.mark.requires_ffmpeg
def test_retry_after_unregistered_partial_file_replaces_it(...):    # garbage in this attempt generation without row -> replaced; earlier attempt generations untouched, hash == fixture
def test_already_downloaded_source_is_idempotent(...): ...           # completed with the existing artifact id; no subprocess call
def test_unavailable_source_marks_source_failed_with_code(...): ...  # SOURCE_UNAVAILABLE, source failed, error_code stored
@pytest.mark.requires_ffmpeg
def test_failed_source_does_not_affect_sibling_in_same_batch(...): ...  # two sources, one fails, other downloads; batch row unchanged by M2
def test_recovery_hook_marks_interrupted_downloads_failed(app_context, make_source_video): ...  # mark_interrupted_downloads(app_context): downloading -> failed/SIDECAR_INTERRUPTED; downloaded untouched
def test_mark_interrupted_downloads_in_recovery_hooks_not_startup_hooks():
    from frameflow.api.app import STARTUP_HOOKS; from frameflow.jobs.handlers import RECOVERY_HOOKS
    assert mark_interrupted_downloads in RECOVERY_HOOKS and mark_interrupted_downloads not in STARTUP_HOOKS
    assert scrub_credentials_hook in RECOVERY_HOOKS and scrub_credentials_hook not in STARTUP_HOOKS

def test_second_cli_start_does_not_scrub_live_cookie_file(...): ...
    # lock held by desktop, active invocation cookie exists; CLI startup hooks leave it unchanged then refuse worker lock
def test_startup_hooks_register_source_handlers(app):                # after TestClient lifespan: get_handler(download/proxy/tool_update) callable
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_download_job.py -v`
Expected: FAIL — `ImportError: frameflow.media.sources.download_job`.

- [ ] **Step 3: Implement** `placement.py`, `download_job.py`, `services.py`, append only baseline-install and registration setup to `STARTUP_HOOKS`, and append `scrub_credentials_hook` then `mark_interrupted_downloads` to `RECOVERY_HOOKS` (it runs only under M5's worker lock, so a second process such as the CLI never fails a live download). `get_source_services` defaults: `ffmpeg=resolve_ffmpeg_tools(settings)`, `tool=YtDlpTool(settings.app_data_dir)`, `credentials=CredentialStore(ctx.db, settings.app_data_dir, ctx.keystore)`, `releases=GitHubReleaseSource()`, `disabled_platforms=settings.disabled_platforms`. `register_source_handlers` registers closures (`lambda c: handle_download(c, services=services)` etc.) via `register_handler`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_download_job.py tests/engine/test_sources.py -v && make engine-lint engine-typecheck`
Expected: all passed; clean.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/sources engine/frameflow/api/app.py tests/engine/test_download_job.py
git commit -m "feat(sources): add fenced download job with dedupe, thumbnail and startup hooks"
```

---

## Task 9: Proxy generation job

**Files:**
- Create: `engine/frameflow/media/sources/proxy_job.py`
- Modify: `media/sources/services.py` (register `JobKind.proxy`)
- Test: `tests/engine/test_proxy_job.py`

**Interfaces:**
- Consumes: `probe_media`, `place_project_file`, `insert_artifact`, `update_source_video`, `get_artifact_by_path`, `check_attempt_fence`, `MediaTranscodeFailed`, `ArtifactMissing`.
- Produces:

```python
PROXY_PROFILE = {"vcodec": "libx264", "preset": "veryfast", "crf": 23, "pix_fmt": "yuv420p", "max_side": 1280,
                 "acodec": "aac", "audio_bitrate": "128k", "faststart": True, "version": 1}
PLAYABLE_CONTAINER_EXTS = frozenset({"mp4", "m4v", "mov"})
def proxy_required(probe: MediaProbe, ext: str) -> bool: ...
def proxy_argv(ffmpeg: Path, src: Path, dest: Path, *, video_stream_index: int, audio_stream_index: int | None) -> list[str]: ...
def handle_proxy(ctx: JobContext, *, services: SourceServices) -> HandlerOutcome: ...
```

`proxy_required` is `False` only when all hold: `ext` in `PLAYABLE_CONTAINER_EXTS`; video `codec_name == "h264"` and `pix_fmt == "yuv420p"`; `rotation == 0`; every audio stream `codec_name == "aac"` (or no audio); `max(display_width, display_height) <= 1920`. M5 always chains `proxy` after `download`; this handler decides.

`proxy_argv`: `[ffmpeg, "-hide_banner", "-nostdin", "-n", "-i", src, "-map", f"0:{video_stream_index}", *(["-map", f"0:{audio_stream_index}"] if audio_stream_index is not None else []), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-vf", "scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2", "-fps_mode", "passthrough", *(["-c:a", "aac", "-b:a", "128k", "-ac", "2"] if audio_stream_index is not None else []), "-movflags", "+faststart", "-map_metadata", "-1", dest]` — autorotation applies orientation; no crop, mirror, speed or trim.

`handle_proxy` algorithm:

```
source must be downloaded with a ready source artifact -> else ArtifactMissing
probe = probe_media(original); expected_proxy_hash = sha256_json({"profile": PROXY_PROFILE, "source_artifact_id": source_artifact.id, "source_hash": source_artifact.sha256, "video_stream_index": probe.video.index, "audio_stream_index": probe.audio[0].index if probe.audio else None})
existing proxy_path with a ready artifact whose file exists and matches expected size/hash AND producer_config_hash == expected_proxy_hash -> completed(output_artifact_id=existing.id)
not proxy_required -> ctx.progress(1.0, "Proxy not needed"); completed(output_artifact_id=None)
ctx.run_subprocess(proxy_argv(ffmpeg, original, work_dir/"proxy.mp4", video_stream_index=probe.video.index,
                               audio_stream_index=probe.audio[0].index if probe.audio else None)) ; rc != 0 -> MediaTranscodeFailed(redacted last stderr line)
out = probe_media(proxy): video h264 + yuv420p, max(display dims) <= 1280,
      |out.duration_ms - probe.duration_ms| <= max(100, round(2000 / frame_rate)) -> else MediaTranscodeFailed
sha = sha256_file; dest = place_project_file(..., f"sources/{id}/generations/{ctx.attempt.id}/proxy.mp4")
tx: check_attempt_fence; insert_artifact(kind=proxy, producer_step="proxy", producer_config_hash=sha256_json({"profile": PROXY_PROFILE, "source_artifact_id": source_artifact.id, "source_hash": source_artifact.sha256, "video_stream_index": probe.video.index, "audio_stream_index": probe.audio[0].index if probe.audio else None}));
    update_source_video(proxy_path=...)
failure after placing -> unlink dest; re-raise
return completed(output_artifact_id=proxy artifact id)
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_proxy_job.py
@pytest.mark.parametrize("codec,pix,ext,rot,dims,audio,expected", [
    ("h264", "yuv420p", "mp4", 0, (1920, 1080), "aac", False), ("hevc", "yuv420p", "mp4", 0, (1920, 1080), "aac", True),
    ("mpeg4", "yuv420p", "mkv", 0, (640, 480), "pcm_s16le", True), ("h264", "yuv420p", "mp4", 90, (1080, 1920), "aac", True),
    ("h264", "yuv444p", "mp4", 0, (1280, 720), "aac", True), ("h264", "yuv420p", "mp4", 0, (3840, 2160), "aac", True),
    ("h264", "yuv420p", "webm", 0, (1280, 720), "aac", True), ("h264", "yuv420p", "mp4", 0, (1280, 720), "opus", True)])
def test_proxy_required_rules(codec, pix, ext, rot, dims, audio, expected): ...
def test_proxy_argv_has_faststart_scale_and_no_crop_or_speed(tmp_path):
    argv = proxy_argv(Path("ffmpeg"), tmp_path / "in.mkv", tmp_path / "out.mp4", video_stream_index=2, audio_stream_index=1)
    assert argv[argv.index("-movflags") + 1] == "+faststart" and "-n" in argv and "-y" not in argv
    vf = argv[argv.index("-vf") + 1]; assert "min(1280" in vf and not any(k in vf for k in ("crop", "setpts", "hflip", "atempo"))
@pytest.mark.requires_ffmpeg
def test_proxy_job_creates_h264_faststart_proxy_with_source_duration(downloaded_source_factory, synthetic_media, job_context, source_services):
    src = downloaded_source_factory(synthetic_media["mpeg4_mkv"])
    out = handle_proxy(job_context(proxy_job(src)), services=source_services)
    s = get_source_video(conn, src.id); p = probe_media(ffprobe, project_root / s.proxy_path, run=plain_run)
    assert out.state == "completed" and get_artifact(conn, out.output_artifact_id).kind == "proxy"
    assert p.video.codec_name == "h264" and p.video.pix_fmt == "yuv420p" and abs(p.duration_ms - src.duration_ms) <= 100
    assert moov_before_mdat(project_root / s.proxy_path)                    # faststart
@pytest.mark.requires_ffmpeg
def test_proxy_uses_probed_video_when_first_video_is_attached_art(...): ...
    # video stream0 attached_pic, actual stream2; argv maps 0:2 and decoded proxy has moving frames
def test_missing_or_stale_proxy_retry_creates_new_artifact_generation(...): ...
    # old path/row preserved; new attempt path registered; source.proxy_path points to new artifact
def test_proxy_job_skips_when_source_is_playable(...): ...                 # h264_mp4 -> completed, output None, proxy_path None
@pytest.mark.requires_ffmpeg
def test_proxy_job_cancel_kills_ffmpeg_and_registers_nothing(...): ...     # cancel after 0.3 s on a 30 s mpeg4 clip -> JobCancelled, no proxy artifact, no proxy.mp4
def test_proxy_job_without_downloaded_source_is_artifact_missing(...): ...
```

`downloaded_source_factory(path)` (conftest) runs the Task 8 download handler for a local source and returns the refreshed `SourceVideo`; `moov_before_mdat` scans top-level MP4 boxes.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_proxy_job.py -v`
Expected: FAIL — `ImportError: frameflow.media.sources.proxy_job`.

- [ ] **Step 3: Implement** `proxy_job.py` and register it in `register_source_handlers`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_proxy_job.py tests/engine/test_download_job.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/sources tests/engine/conftest.py tests/engine/test_proxy_job.py
git commit -m "feat(sources): add source-time H.264 proxy job"
```

---

## Task 10: Asset validation, preset CRUD and preset assets API

**Files:**
- Create: `engine/frameflow/media/assets.py`, `engine/frameflow/api/schemas/presets.py`
- Modify (M1): `engine/frameflow/api/routes/presets.py`
- Test: `tests/engine/test_asset_validation.py`, `tests/engine/test_api_presets.py`

**Interfaces:**
- Consumes: `PresetValue`, `Preset`, `PresetAsset`, `insert_preset`, `get_preset`, `list_presets`, `update_preset`, `delete_preset`, `insert_preset_asset`, `get_preset_asset`, `preset_asset_file`, `DbDep`, `SettingsDep`, `ERROR_RESPONSES`, `AssetInvalid`.
- Produces:

```python
# media/assets.py
MAX_ASSET_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
AssetKind = Literal["watermark", "font"]
@dataclass(frozen=True)
class ValidatedAsset: kind: AssetKind; ext: str; size_bytes: int; sha256: str; width: int | None; height: int | None
def receive_upload(upload: BinaryIO, dest_dir: Path) -> tuple[Path, int, str]: ...
    # streams to dest_dir/.upload-<uuid> (O_CREAT|O_EXCL, 1 MiB chunks, running sha256);
    # > MAX_ASSET_BYTES -> unlink, AssetInvalid("File exceeds 20 MB"); returns (temp_path, size, sha256)
def validate_asset_file(kind: AssetKind, path: Path) -> ValidatedAsset: ...
def store_validated_upload(upload: BinaryIO, kind: AssetKind, dest_dir: Path, asset_id: str) -> tuple[Path, ValidatedAsset]: ...
    # receive + validate + rename to dest_dir/<asset_id><ext>; temp removed on any failure
# api/schemas/presets.py
class PresetUpdate(ApiModel): expected_revision: int = Field(ge=1); value: PresetValue
# routes (presets.py, tag "presets"; no project header — presets are application-wide)
GET    /presets                      -> 200 list[Preset]
POST   /presets        PresetValue   -> 201 Preset (revision 1)
GET    /presets/{preset_id}          -> 200 Preset | 404
PUT    /presets/{preset_id} PresetUpdate -> 200 Preset | 404 | 409 REVISION_CONFLICT (details.current_revision) | 422
DELETE /presets/{preset_id}          -> 204 | 404
POST   /presets/{preset_id}/assets   multipart: kind ("watermark"|"font"), file -> 201 PresetAsset | 404 | 422 ASSET_INVALID
GET    /presets/{preset_id}/assets/{asset_id}/content -> 200 bytes | 404 NOT_FOUND / ARTIFACT_MISSING   (R15, preset editor preview)
```

Validation (`validate_asset_file`):
- watermark: magic bytes decide the format — PNG `\x89PNG\r\n\x1a\n` → `.png`, JPEG `\xff\xd8\xff` → `.jpg`, WebP `RIFF????WEBP` → `.webp`; anything else (SVG, HTML, GIF, text) → `AssetInvalid("Watermarks must be PNG, JPEG or WebP")`. Open with Pillow (`Image.open`, header only), `width * height > MAX_IMAGE_PIXELS` → `AssetInvalid` **before** decoding; then `img.verify()` (failure → `AssetInvalid`); Pillow's format must agree with the magic.
- font: magic `\x00\x01\x00\x00` or `true` → `.ttf`; `OTTO` → `.otf`; `ttcf` → `.ttc`; else `AssetInvalid("Fonts must be TTF, OTF or TTC")`.

Preset rules: every `render_spec_defaults.subtitle_style.font_artifact_id` and `watermarks[*].image_artifact_id` in a POST/PUT body must be an existing `PresetAsset` of the matching kind (`font` / `watermark`), else 422 `VALIDATION_FAILED` with `field_errors["body.render_spec_defaults.watermarks.<i>.image_artifact_id"]` (or `...subtitle_style.font_artifact_id`). DELETE runs `delete_preset` and registers `tx.after_commit` to unlink each returned asset file (`preset_asset_file`), ignoring missing files; frozen batches are untouched. Asset content (R15): API-token auth like every route; 404 `NOT_FOUND` unless the asset exists and is referenced by that preset's current value or owned by it (`owner_preset_id == preset_id`); file resolved with `preset_asset_file` (must stay inside `<app-data>/presets/`), missing file or size mismatch with `size_bytes` → 404 `ARTIFACT_MISSING`; `FileResponse` with media type from the extension (`image/png`, `image/jpeg`, `image/webp`, `font/ttf`, `font/otf`, `font/collection`), `ETag: "<sha256>"`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`. Asset upload: preset must exist; file stored at `<app-data>/presets/<preset_id>/assets/<asset_id><ext>` via `store_validated_upload`; then one transaction `insert_preset_asset(PresetAsset(id, owner_preset_id=preset_id, kind, rel_path="presets/<preset_id>/assets/<asset_id><ext>", sha256, size_bytes, created_at))`; transaction failure unlinks the file.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_asset_validation.py   (images generated with Pillow in-test)
@pytest.mark.parametrize("fmt,ext", [("PNG", ".png"), ("JPEG", ".jpg"), ("WEBP", ".webp")])
def test_watermark_accepts_png_jpeg_webp(tmp_path, fmt, ext): ...       # ValidatedAsset.ext == ext, width/height set
@pytest.mark.parametrize("content", [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<!doctype html><html></html>", b"GIF89a....", b"plain text"])
def test_watermark_rejects_svg_html_gif_and_text(tmp_path, content): ...  # AssetInvalid, code ASSET_INVALID
def test_watermark_over_40_megapixels_rejected_without_full_decode(tmp_path, monkeypatch):
    Image.new("1", (8000, 6000)).save(tmp_path / "big.png")
    monkeypatch.setattr(Image.Image, "load", lambda self: pytest.fail("decoded"))
    with pytest.raises(AssetInvalid): validate_asset_file("watermark", tmp_path / "big.png")
def test_truncated_png_rejected(tmp_path): ...
def test_upload_over_20_mb_rejected_and_temp_removed(tmp_path):
    with pytest.raises(AssetInvalid): receive_upload(io.BytesIO(b"\0" * (MAX_ASSET_BYTES + 1)), tmp_path)
    assert list(tmp_path.iterdir()) == []
@pytest.mark.parametrize("magic,ext", [(b"\x00\x01\x00\x00", ".ttf"), (b"OTTO", ".otf"), (b"ttcf", ".ttc")])
def test_font_magic_accepted(tmp_path, magic, ext): ...
def test_font_rejects_woff_and_text(tmp_path): ...

# tests/engine/test_api_presets.py
def test_create_get_and_list_preset(api_client):
    r = api_client.post("/presets", json=preset_value_json(name="Douyin 9:16"))
    assert r.status_code == 201 and r.json()["revision"] == 1
    assert api_client.get(f"/presets/{r.json()['id']}").json()["name"] == "Douyin 9:16"
def test_put_preset_requires_expected_revision(api_client): ...          # stale expected -> 409 REVISION_CONFLICT, details.current_revision == 2
def test_preset_value_validation_matches_render_spec(api_client): ...     # mask rect x=0.9,width=0.2 -> 422 VALIDATION_FAILED
def test_preset_referencing_unknown_or_wrong_kind_asset_is_422(api_client, make_preset_asset): ...
def test_upload_preset_asset_stores_under_app_data_and_returns_hash(api_client, app_data_dir, make_preset):
    p = make_preset(); r = api_client.post(f"/presets/{p.id}/assets", data={"kind": "watermark"}, files={"file": ("w.png", PNG, "image/png")})
    a = r.json(); assert r.status_code == 201 and a["sha256"] == sha256_bytes(PNG) and a["owner_preset_id"] == p.id
    assert (app_data_dir / a["rel_path"]).read_bytes() == PNG and a["rel_path"].startswith(f"presets/{p.id}/assets/")
def test_upload_preset_asset_rejects_svg_and_leaves_no_file(api_client, app_data_dir, make_preset): ...
def test_upload_to_unknown_preset_404(api_client): ...
def test_preset_asset_content_returns_bytes_for_owning_preset(api_client, make_preset):
    p = make_preset(); a = api_client.post(f"/presets/{p.id}/assets", data={"kind": "watermark"}, files={"file": ("w.png", PNG, "image/png")}).json()
    r = api_client.get(f"/presets/{p.id}/assets/{a['id']}/content")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png" and r.headers["etag"] == f'"{a["sha256"]}"'
def test_preset_asset_content_404_for_other_preset_unknown_or_missing_file(api_client, app_data_dir, make_preset): ...
    # asset of preset A requested under preset B -> 404 NOT_FOUND; unknown id -> 404; file deleted -> 404 ARTIFACT_MISSING
def test_preset_asset_content_requires_token(unauthenticated_client, make_preset, make_preset_asset): ...   # 401
def test_delete_preset_keeps_frozen_batch_and_removes_unreferenced_asset_files(api_client, app_db, project, app_data_dir, ...):
    # preset with watermark asset frozen into a batch; DELETE -> 204; batch.applied_preset unchanged;
    # preset asset file gone; project artifact copy still exists
def test_delete_unknown_preset_404(api_client): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_asset_validation.py tests/engine/test_api_presets.py -v`
Expected: FAIL — import error / 405 on `/presets`.

- [ ] **Step 3: Implement** `media/assets.py`, `api/schemas/presets.py` and the routes (sync `def`, `responses=ERROR_RESPONSES`). Regenerate TS types: `pnpm --filter desktop api:types`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_asset_validation.py tests/engine/test_api_presets.py -v && git status --short apps/desktop/src/lib/api`
Expected: all passed; `openapi.json` and `schema.d.ts` modified.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/media/assets.py engine/frameflow/api tests/engine/test_asset_validation.py tests/engine/test_api_presets.py apps/desktop/src/lib/api
git commit -m "feat(api): add preset CRUD and validated preset assets"
```

---

## Task 11: Batch intake with frozen preset, per-input independence and GET /batches

**Files:**
- Create: `engine/frameflow/services/intake.py`, `engine/frameflow/services/source_view.py`, `engine/frameflow/api/schemas/batches.py`
- Modify (M1): `engine/frameflow/api/routes/batches.py`
- Test: `tests/engine/test_intake.py`, `tests/engine/test_api_batches.py`

**Interfaces:**
- Consumes: `parse_source_input`, `prepare_preset_freeze`, `create_batch`, `seed_source_from_batch`, `insert_source_video`, `find_duplicate_source`, `find_source_by_ref`, `get_batch_for_project`, `list_sources_by_batch`, `list_jobs`, `get_extraction`, `list_active_segments`, `ProjectDep`, `ContextDep`.
- Produces:

```python
# services/intake.py
@dataclass(frozen=True)
class IntakeItemResult:
    index: int; outcome: Literal["created", "duplicate", "rejected"]
    source_id: str | None; existing_source_id: str | None; error_code: ErrorCode | None; message: str | None
@dataclass(frozen=True)
class IntakeResult: batch: Batch; items: list[IntakeItemResult]
def create_batch_from_inputs(db: Database, *, project: Project, inputs: Sequence[SourceInput], preset_id: str | None,
                             app_data_dir: Path, disabled_platforms: frozenset[Platform]) -> IntakeResult: ...
# services/source_view.py  (M5's render-ready reuses compute_source_review)
ReviewState = Literal["pending", "processing", "ready", "needs_attention", "failed"]
@dataclass(frozen=True)
class SourceReview:
    state: ReviewState; reasons: list[str]
    job_id: str | None; job_kind: JobKind | None; job_state: JobState | None; job_revision: int | None
def compute_source_review(conn: sqlite3.Connection, source: SourceVideo) -> SourceReview: ...
# api/schemas/batches.py
class BatchCreate(ApiModel): inputs: list[SourceInput] = Field(min_length=1, max_length=500); preset_id: UUIDStr | None = None
class IntakeItem(ApiModel): index: int; outcome: Literal["created", "duplicate", "rejected"]; source_id: str | None
                            existing_source_id: str | None; error_code: ErrorCode | None; message: str | None
class BatchCreateResponse(ApiModel): batch: Batch; items: list[IntakeItem]
class BatchSourceItem(ApiModel): source: SourceVideo; review: SourceReviewModel     # SourceReviewModel mirrors SourceReview
class BatchView(ApiModel): batch: Batch; sources: list[BatchSourceItem]
# routes (batches.py)
POST /projects/{project_id}/batches  BatchCreate -> 201 BatchCreateResponse | 404 | 422
GET  /batches/{batch_id}                          -> 200 BatchView | 404
```

Intake algorithm:

```
1 parse every input independently (no DB): SourceReferenceInvalid -> item rejected (code SOURCE_REFERENCE_INVALID, message)
2 in-request dedupe: key (platform, platform_source_id) if known else (platform, source_ref); later repeat -> duplicate of the first
3 with (prepare_preset_freeze(db, preset_id=..., project=..., app_data_dir=...) if preset_id else nullcontext(None)) as prepared:
      with db.transaction() as tx:
          for each accepted ref: existing = find_duplicate_source(platform_source_id=...) (when id known)
                                            or find_source_by_ref(platform, source_ref) -> duplicate(existing.id)
          n = count still accepted; n == 0 -> FrameFlowError(VALIDATION_FAILED, 422, "No new sources to import",
                field_errors={f"body.inputs.{i}": [message]} for rejected, details={"items": [...]})   # rollback; copied preset files unlinked
          batch = create_batch(tx, project=project, input_count=n, prepared=prepared)
          for ref: insert_source_video(SourceVideo(id=new_id(), batch_id=batch.id, project_id, platform, source_ref,
                       platform_source_id, source_status="queued", editor_revision=1, nullable facts None,
                       created_at=updated_at=tx.now_iso)); seed_source_from_batch(tx, source=..., batch=batch)
4 in-request duplicates of a created source get that source's id as existing_source_id
```

`compute_source_review` is the only derivation of review state and attention reasons (canonical R7); M5's render-ready calls it, and M5's worker owns batch counters, status and revision. Route: path `project_id` must equal the `X-FrameFlow-Project` project, else 404 `NOT_FOUND`; unknown `preset_id` → 404 (from `prepare_preset_freeze`). Intake never creates jobs; `POST /batches/{batch_id}/start` (M5) enqueues downloads/chains.

Review derivation (`compute_source_review`):

```
jobs = list_jobs(conn, source_video_id=source.id)
no jobs: source_status == failed -> failed [error_code]; else pending
chains: heads = jobs whose id is nobody's next_job_id; latest head = max(created_at, id); walk next_job_id
frontier = last job in that chain whose state != created (head when all are created)
frontier.state created/queued/running -> processing
               waiting_review -> needs_attention [frontier.error_code or "waiting_review"]
               failed -> failed [frontier.error_code]; cancelled -> needs_attention ["cancelled"]
               completed -> next_job_id set -> processing; else ready
ready and the active extraction has an active segment with review_status needs_review -> needs_attention ["segments_need_review"]
job_* fields describe the frontier
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_intake.py
def test_batch_intake_creates_queued_sources_seeded_from_frozen_preset(app_db, project, make_preset, app_data_dir, tmp_path):
    p = make_preset(fitting={"max_speed": 1.3, "allow_gap_borrow": True, "auto_shorten": True})
    clip = tmp_path / "a.mp4"; clip.write_bytes(b"\0" * 16)
    res = create_batch_from_inputs(app_db, project=project, preset_id=p.id, app_data_dir=app_data_dir, disabled_platforms=frozenset(),
          inputs=[SourceInput(kind="url", value="https://www.bilibili.com/video/BV1GJ411x7h7"),
                  SourceInput(kind="url", value="https://v.douyin.com/iRNBho6/"), SourceInput(kind="file", value=str(clip))])
    assert res.batch.input_count == 3 and res.batch.applied_preset.fitting.max_speed == 1.3 and [i.outcome for i in res.items] == ["created"] * 3
    s = get_source_video(conn, res.items[0].source_id)
    assert s.source_status == "queued" and s.platform_source_id == "BV1GJ411x7h7" and s.localization_settings.fitting.max_speed == 1.3
    cfg = get_extraction_config(conn, s.id); assert cfg.revision == 1 and cfg.source_hash is None
    assert get_render_spec(conn, s.id).revision == 1
def test_batch_intake_is_independent_per_input(...):
    # ["not a url", "https://evil.com/x", valid] -> input_count 1; outcomes [rejected, rejected, created]; codes SOURCE_REFERENCE_INVALID
def test_duplicate_urls_in_same_request_and_existing_project(...):
    # existing source BV1GJ411x7h7 in project; inputs [BV…?spm=1, BV… plain, BV1Q…] -> [duplicate(existing), duplicate(existing), created]
    # and a fresh project: [BV1Q… , BV1Q…?x=1] -> [created, duplicate(first)]
def test_same_local_path_twice_is_duplicate(...): ...
def test_all_inputs_rejected_creates_no_batch_and_no_asset_files(app_db, project, project_root, make_preset, make_preset_asset, app_data_dir):
    # preset with a watermark asset; inputs all invalid -> FrameFlowError VALIDATION_FAILED, details["items"] has 2 entries;
    # no batches rows for project; list((project_root / "assets").iterdir()) == []
def test_intake_without_preset_has_null_applied_preset_and_no_seed(...): ...
# compute_source_review
def test_review_pending_processing_ready_failed_needs_attention(app_db, make_source_video, make_job): ...
    # chain download(completed)->extract(running) => processing; tail completed => ready; extract waiting_review/X => needs_attention [X];
    # download failed => failed [SOURCE_UNAVAILABLE]; no jobs => pending; source failed w/o jobs => failed
def test_review_needs_attention_for_segments_needing_review(source_with_active_set, make_job): ...
def test_review_uses_latest_chain(...): ...                     # older completed chain + newer running translate job -> processing

# tests/engine/test_api_batches.py
def test_post_batch_returns_201_with_items(api_client, project, project_headers): ...
def test_post_batch_path_project_must_match_header(api_client, project, make_project, project_headers): ...  # 404 NOT_FOUND
def test_post_batch_unknown_preset_404(api_client, project, project_headers): ...
def test_post_batch_all_rejected_422(api_client, project, project_headers): ...   # code VALIDATION_FAILED, details.items
def test_post_batch_rejects_more_than_500_inputs(api_client, project, project_headers): ...   # 422
def test_get_batch_returns_counts_sources_and_review_states(api_client, project_headers, ...): ...
    # body.batch.revision present; sources[*].review.state in the expected mix; job_revision of the frontier
def test_get_batch_other_project_404(api_client, make_project, make_batch, project_headers): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_intake.py tests/engine/test_api_batches.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.services.intake`.

- [ ] **Step 3: Implement** the services, schemas and the two routes; regenerate TS types.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_intake.py tests/engine/test_api_batches.py tests/engine/test_preset_freeze.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services engine/frameflow/api tests/engine/test_intake.py tests/engine/test_api_batches.py apps/desktop/src/lib/api
git commit -m "feat(api): add batch intake with frozen preset and batch review view"
```

---

## Task 12: Source list/detail, project asset import and artifact download

**Files:**
- Create: `engine/frameflow/api/schemas/sources.py`
- Modify (M1): `engine/frameflow/api/routes/sources.py` (two GET routes), `engine/frameflow/api/routes/assets.py`, `engine/frameflow/services/source_view.py` (`SourceSummary`)
- Test: `tests/engine/test_api_sources.py`, `tests/engine/test_api_assets.py`

**Interfaces:**
- Consumes: `list_sources_for_project`, `get_source_video_for_project`, `get_artifact_by_path`, `get_extraction`, `list_jobs`, `compute_source_review`, `store_validated_upload`, `insert_artifact`, `get_artifact_for_project`, `resolve_existing_project_file`, `ProjectDep`; M3's `get_job_input(conn, job_id)` (R3) once M3 is merged.
- Produces:

```python
# services/source_view.py
@dataclass(frozen=True)
class SourceSummary:
    source: SourceVideo; review: SourceReview
    source_artifact_id: str | None; proxy_artifact_id: str | None; thumbnail_artifact_id: str | None
    active_extraction_status: ExtractionStatus | None
    current_job: Job | None                    # R16: latest non-terminal job (created/queued/running/waiting_review)
    latest_render: LatestRender | None         # R16: latest final `render` job of the source
@dataclass(frozen=True)
class LatestRender: job_id: str; state: JobState; revision: int; snapshot_id: str | None
def build_source_summary(conn: sqlite3.Connection, source: SourceVideo) -> SourceSummary: ...
def encode_cursor(created_at: str, source_id: str) -> str: ...     # base64url(JSON [created_at, id]), no padding
def decode_cursor(cursor: str) -> tuple[str, str]: ...             # ValidationFailed(field "query.cursor") on any error
# api/schemas/sources.py
class LatestRenderModel(ApiModel): job_id: str; state: JobStateField; revision: int; snapshot_id: str | None
class SourceSummaryModel(ApiModel): ...                            # same fields; review as SourceReviewModel;
                                                                   # current_job: Job | None; latest_render: LatestRenderModel | None
class SourcePage(ApiModel): items: list[SourceSummaryModel]; next_cursor: str | None
class SourceDetail(SourceSummaryModel): jobs: list[Job]            # newest first
# routes
GET  /projects/{project_id}/sources?limit=50&cursor=&batch_id=&status=  -> 200 SourcePage   (limit 1..200)
GET  /sources/{source_id}                                              -> 200 SourceDetail | 404
POST /projects/{project_id}/assets   multipart kind ("watermark"|"font"), file -> 201 Artifact | 404 | 422 ASSET_INVALID
GET  /artifacts/{artifact_id}/download                                 -> 200 file | 404 NOT_FOUND / ARTIFACT_MISSING | 403
```

Decisions:
- Every route requires `X-FrameFlow-Project`; path `project_id` must equal it (else 404); a source or artifact of another project → 404 `NOT_FOUND`.
- `current_job` (R16): among `list_jobs(conn, source_video_id=...)`, the job in `created`, `queued`, `running` or `waiting_review` with the greatest `(created_at, id)`, preferring a non-`created` job when one exists (so a pending chain tail does not hide the running job); `None` when every job is terminal.
- `latest_render` (R16): the source's `kind == render` job with the greatest `(created_at, id)`; `snapshot_id` comes from its job input `{"snapshot_id", "purpose"}` via M3's `get_job_input` (canonical R3/R13: `jobs.input_json`, migration 0005). Until M3 is merged, `snapshot_id` is `None` and the snapshot-id test below is marked `pending_milestone("M3")`. Preview renders are not reported here.
- Review state comes only from `compute_source_review` (canonical R7).
- Paging: `list_sources_for_project(limit=limit + 1, after=decode_cursor(cursor))`; when `limit + 1` rows return, drop the extra and set `next_cursor = encode_cursor(last.created_at, last.id)`.
- Project asset import: `store_validated_upload(file, kind, P/assets, artifact_id)` → `P/assets/<artifact_id><ext>`; one transaction `insert_artifact(Artifact(id, project_id, source_video_id=None, kind, path="assets/<id><ext>", sha256, size_bytes, producer_step="asset_import", producer_config_hash=sha256_json({"kind": kind, "validator_version": 1}), status="ready", created_at))`; failure unlinks the file.
- Download: `get_artifact_for_project` (None → 404 `NOT_FOUND`); `status == "stale"` → 404 `ARTIFACT_MISSING`; `resolve_existing_project_file` (403 `PATH_OUTSIDE_PROJECT` / 404 `ARTIFACT_MISSING`); size mismatch → 404 `ARTIFACT_MISSING`; `FileResponse` with `Content-Disposition: attachment; filename="<kind>-<artifact_id><suffix>"`, `ETag: "<sha256>"`, `Cache-Control: no-store`, media type from the suffix (`application/octet-stream` fallback).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_api_sources.py
def test_list_sources_pages_newest_first(api_client, project, project_headers, make_source_video, frozen_clock):
    ids = []; [ids.append(make_source_video().id) or frozen_clock.advance(1) for _ in range(3)]
    r1 = api_client.get(f"/projects/{project.id}/sources?limit=2", headers=project_headers).json()
    assert [i["source"]["id"] for i in r1["items"]] == ids[:0:-1] and r1["next_cursor"]
    r2 = api_client.get(f"/projects/{project.id}/sources?limit=2&cursor={r1['next_cursor']}", headers=project_headers).json()
    assert [i["source"]["id"] for i in r2["items"]] == [ids[0]] and r2["next_cursor"] is None
def test_list_sources_filters_by_batch_and_status(...): ...
@pytest.mark.parametrize("query", ["limit=0", "limit=201", "cursor=%%%", "status=bogus"])
def test_list_sources_invalid_query_422(api_client, project, project_headers, query): ...
def test_list_sources_path_project_must_match_header(...): ...                  # 404
def test_get_source_includes_artifact_ids_review_and_jobs(api_client, project_headers, make_source_video, make_artifact, make_job): ...
def test_get_source_other_project_404(...): ...
def test_summary_current_job_is_latest_non_terminal_job(api_client, project_headers, make_source_video, make_job):
    s = make_source_video(); make_job(kind="download", source_video_id=s.id, state="completed")
    run = make_job(kind="extract", source_video_id=s.id, state="running"); make_job(kind="translate", source_video_id=s.id, state="created")
    body = api_client.get(f"/sources/{s.id}", headers=project_headers).json()
    assert body["current_job"]["id"] == run.id
    # all jobs terminal -> current_job is None
def test_summary_latest_render_reports_job_state_and_revision(api_client, project_headers, make_source_video, make_job):
    s = make_source_video(); make_job(kind="render", source_video_id=s.id, state="completed"); newer = make_job(kind="render", source_video_id=s.id, state="queued")
    lr = api_client.get(f"/sources/{s.id}", headers=project_headers).json()["latest_render"]
    assert (lr["job_id"], lr["state"], lr["revision"]) == (newer.id, "queued", newer.revision)
    # no render job -> latest_render is None; preview_render jobs are ignored
@pytest.mark.pending_milestone("M3")
def test_summary_latest_render_reads_snapshot_id_from_job_input(api_client, app_db, project_headers, make_source_video, make_job):
    # set_job_input(tx, job.id, {"snapshot_id": SID, "purpose": "final"}) -> latest_render.snapshot_id == SID (also in the list endpoint)

# tests/engine/test_api_assets.py
def test_import_project_asset_png_returns_immutable_artifact(api_client, project, project_root, project_headers):
    r = api_client.post(f"/projects/{project.id}/assets", headers=project_headers, data={"kind": "watermark"}, files={"file": ("w.png", PNG, "image/png")})
    a = r.json(); assert r.status_code == 201 and a["path"] == f"assets/{a['id']}.png" and a["source_video_id"] is None
    assert (project_root / a["path"]).read_bytes() == PNG and a["sha256"] == sha256_bytes(PNG) and a["kind"] == "watermark"
def test_import_project_asset_rejects_svg_and_oversized(api_client, project, project_root, project_headers): ...   # 422 ASSET_INVALID; assets/ empty
def test_import_font_asset(api_client, ...): ...                                # kind font, .ttf
def test_download_artifact_streams_file_after_ownership_check(api_client, project_headers, make_artifact):
    art = make_artifact(kind="render", rel_path="outputs/s/x/video.mp4", content=b"\x00\x01video")
    r = api_client.get(f"/artifacts/{art.id}/download", headers=project_headers)
    assert r.status_code == 200 and r.content == b"\x00\x01video" and r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["etag"] == f'"{art.sha256}"'
def test_download_cross_project_404(...): ...
def test_download_missing_or_stale_file_is_artifact_missing(...): ...
def test_download_symlink_escape_403(...): ...                                  # skip if symlinks unsupported
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_sources.py tests/engine/test_api_assets.py -v`
Expected: FAIL — 404/405 on the new paths.

- [ ] **Step 3: Implement** the summary builder, cursor helpers, schemas and routes; regenerate TS types.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_sources.py tests/engine/test_api_assets.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services engine/frameflow/api tests/engine/test_api_sources.py tests/engine/test_api_assets.py apps/desktop/src/lib/api
git commit -m "feat(api): add source library routes, project asset import and artifact download"
```

---

## Task 13: Source-credential and tools API routes

**Files:**
- Create: `engine/frameflow/api/schemas/tools.py`
- Modify (M1): `engine/frameflow/api/routes/settings.py` (source-credential routes only), `engine/frameflow/api/routes/tools.py` (yt-dlp routes only), `engine/frameflow/api/schemas/sources.py` (`SourceCredentialView`)
- Test: `tests/engine/test_api_source_credentials.py`, `tests/engine/test_api_tools.py`

**Interfaces:**
- Consumes: `get_source_services`, `CredentialStore`, `list_source_credentials`, `YtDlpTool`, `rollback_ytdlp`, `create_job`, `enqueue_job`, `list_jobs`, `list_tool_installs`, `get_active_tool_install`.
- Produces:

```python
class SourceCredentialView(ApiModel):
    platform: Literal["bilibili", "douyin"]; present: bool; kind: CredentialKind | None; status: CredentialStatus | None
    imported_at: UtcTimestamp | None; last_success_at: UtcTimestamp | None
    last_failure_at: UtcTimestamp | None; last_failure_code: str | None
class ToolInstallView(ApiModel): id: str; version: str; sha256: Sha256Hex; installed_at: UtcTimestamp; is_active: bool
class YtDlpState(ApiModel): active: ToolInstallView | None; previous: ToolInstallView | None
                            installs: list[ToolInstallView]; update_job: Job | None      # queued/running tool_update, else None
class ToolsState(ApiModel): ytdlp: YtDlpState
class JobAccepted(ApiModel): job_id: str
# routes (no project header; application-wide)
GET    /settings/source-credentials             -> 200 list[SourceCredentialView]   # always bilibili then douyin
PUT    /settings/source-credentials/{platform}  multipart file -> 200 SourceCredentialView | 422 CREDENTIAL_INVALID / VALIDATION_FAILED
DELETE /settings/source-credentials/{platform}  -> 204 (idempotent)
GET    /tools                                   -> 200 ToolsState
POST   /tools/yt-dlp/update                     -> 202 JobAccepted
POST   /tools/yt-dlp/rollback                   -> 200 ToolsState | 409 TOOL_UPDATE_IN_PROGRESS / TOOL_ROLLBACK_UNAVAILABLE | 502 TOOL_SMOKE_TEST_FAILED
```

Decisions: `{platform}` outside `bilibili|douyin` → 422 `VALIDATION_FAILED`. Uploads read at most `MAX_COOKIE_FILE_BYTES + 1` bytes. `previous` = the install `rollback_ytdlp` would pick. Update: acquire `tool_operation_lock`; in **one BEGIN IMMEDIATE transaction**, query for `tool_update` jobs in `created`/`queued`/`running`; if found return its ID, else `create_job(kind=tool_update, project_id=None, source_video_id=None, input_snapshot_hash=sha256_json({"tool": "yt-dlp", "requested_at": tx.now_iso}))` then `enqueue_job`, commit, release operation lock (the M5 worker runs it). Rollback runs its smoke test via `run_cancellable_subprocess` with a fresh `CancelToken`, outside any transaction.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_api_source_credentials.py
def test_list_shows_both_platforms_absent(api_client):
    assert [(c["platform"], c["present"]) for c in api_client.get("/settings/source-credentials").json()] == [("bilibili", False), ("douyin", False)]
def test_put_cookies_returns_status_without_values(api_client, source_services):
    r = api_client.put("/settings/source-credentials/bilibili", files={"file": ("cookies.txt", COOKIES.encode(), "text/plain")})
    assert r.status_code == 200 and r.json()["status"] == "unverified" and r.json()["present"] is True
    assert "sess-value-abc123" not in r.text and "sess-value-abc123" not in api_client.get("/settings/source-credentials").text
def test_put_invalid_cookies_422(api_client, source_services): ...              # code CREDENTIAL_INVALID, field_errors["file"]
def test_put_cookies_for_local_platform_422(api_client, source_services): ...
def test_delete_credential_removes_file_and_is_idempotent(api_client, app_data_dir, source_services): ...

# tests/engine/test_api_tools.py
def test_get_tools_reports_active_and_previous(api_client, app_db, fake_ytdlp, source_services): ...
def test_post_update_enqueues_single_tool_update_job(api_client, app_db, source_services):
    a = api_client.post("/tools/yt-dlp/update"); b = api_client.post("/tools/yt-dlp/update")
    assert a.status_code == b.status_code == 202 and a.json()["job_id"] == b.json()["job_id"]
    j = get_job(app_db.connection(), a.json()["job_id"]); assert (j.kind, j.project_id, j.state) == ("tool_update", None, "queued")
def test_concurrent_update_posts_return_same_job_id(...): ...
    # barrier two request threads -> one created/enqueued row and same returned ID
def test_update_enqueue_during_rollback_cannot_race_activation(...): ...
    # hold smoke barrier; update waits on operation lock; no duplicate/interleaved activation
def test_post_rollback_switches_active(api_client, app_db, fake_ytdlp, source_services): ...
def test_post_rollback_without_previous_409(api_client, source_services): ...    # TOOL_ROLLBACK_UNAVAILABLE
def test_post_rollback_while_update_queued_409(api_client, source_services): ... # TOOL_UPDATE_IN_PROGRESS, details.job_id
def test_health_reports_version_after_rollback(api_client, ...): ...             # GET /health ytdlp_version == previous version
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_source_credentials.py tests/engine/test_api_tools.py -v`
Expected: FAIL — 404/405.

- [ ] **Step 3: Implement** the schemas and routes; regenerate TS types.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_source_credentials.py tests/engine/test_api_tools.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api tests/engine/test_api_source_credentials.py tests/engine/test_api_tools.py apps/desktop/src/lib/api
git commit -m "feat(api): add source-credential and yt-dlp tool routes"
```

---

## Final verification

- [ ] Run: `make check`
  Expected: ruff, mypy, all engine tests (FFmpeg-marked ones run where FFmpeg is installed), tsc, eslint, vitest, cargo test pass; `git diff --exit-code apps/desktop/src/lib/api` clean; no network beyond loopback.
- [ ] Run: `uv run pytest tests/engine -m requires_ffmpeg -v` on a machine with the pinned FFmpeg.
  Expected: all FFmpeg-marked tests pass (none skipped).
- [ ] Run: `rg -n "shell=True" engine/frameflow` — Expected: no matches.
- [ ] Live Bilibili/Douyin downloads, real cookie import, a real yt-dlp update/rollback and Windows runs are acceptance items (Task 0 / canonical Task 13), recorded there as observed or unverified — not claimed by this milestone.

---

## Additions to shared contract

Later milestones may rely on these; nothing from M1 is renamed or re-signatured.

- **Migration** `0004_sources.sql`, `SCHEMA_VERSION = 4`: `source_videos.title`, `source_videos.error_code`, `source_videos.duplicate_of_source_id`; indexes `(project_id, created_at DESC, id DESC)` and `(project_id, platform, source_ref)`. Model `SourceVideo` gains the three optional fields.
- **ErrorCode** (+ exception classes, Task 2): `SOURCE_REFERENCE_INVALID`, `SOURCE_NETWORK_ERROR`, `MEDIA_PROBE_FAILED`, `MEDIA_TRANSCODE_FAILED`, `TOOL_NOT_INSTALLED`, `TOOL_UPDATE_FAILED`, `TOOL_CHECKSUM_MISMATCH`, `TOOL_SMOKE_TEST_FAILED`, `TOOL_UPDATE_IN_PROGRESS`, `TOOL_ROLLBACK_UNAVAILABLE`, `CREDENTIAL_INVALID`, `CREDENTIAL_UNREADABLE`, `ASSET_INVALID`; `SourceFailureError` for the source codes (retryable: `SOURCE_RATE_LIMITED`, `SOURCE_NETWORK_ERROR`).
- **Settings**: `SidecarSettings.bundled_tools_dir` (`FRAMEFLOW_BUNDLED_TOOLS_DIR`; M8 points it at the shipped baseline yt-dlp named per `YTDLP_ASSET_NAMES`), `SidecarSettings.disabled_platforms` (`FRAMEFLOW_DISABLED_PLATFORMS`).
- **AppContext**: `keystore: KeyStore` (default `KeyringKeyStore`; M4 stores provider keys through the same protocol), `source_services: SourceServices | None`.
- **Key store** `frameflow/security/keystore.py`: `KeyStore`, `KeyringKeyStore` (service `FrameFlow`), `MemoryKeyStore`; test fixture `keystore`.
- **Routes added by reconciliation**: `GET /presets/{preset_id}/assets/{asset_id}/content` (R15); `SourceSummaryModel.current_job`, `SourceSummaryModel.latest_render` (`LatestRenderModel`) (R16).
- **Repositories**: `list_sources_for_project`, `find_source_by_ref`, `mark_sources_status`, `get_artifact_by_path`, `set_extraction_config_source_hash`, `get_tool_install`; `update_source_video` accepts the new columns.
- **Job handler contract** (canonical, plus): `JobCancelled`, `CancelToken.cancel()`, `HandlerOutcome.error_detail`, `HandlerResult`, `run_handler`, `clear_handlers`, `run_cancellable_subprocess`, `kill_process_tree`; `JobContext.project_root: Path` (app-data dir for project-less jobs) and `JobContext.app_data_dir: Path` (R4); work dir rule `project_root / attempt.work_path`; `kill_process_tree` is the only process-tree killer (R14).
- **Media**: `frameflow/media/tools.py` (`FfmpegTools`, `resolve_ffmpeg_tools`), `frameflow/media/probe.py` (`MediaProbe`, `VideoStreamInfo`, `AudioStreamInfo`, `parse_ffprobe_json`, `probe_media`) — M3 extends additively; `frameflow/media/assets.py` (`validate_asset_file`, `store_validated_upload`, limits).
- **Sources**: `SourceInput`, `SourceReference`, `SourceMetadata`, `DownloadedSource`, `SourceAdapter`, `parse_source_input`, `reference_from_source`, `SourceServices`, `get_source_services`, `source_job_input_hash(kind, source)` (M5 chain builder), `compute_source_review` (M5 render-ready), `place_project_file`.
- **Startup hooks** appended after `run_migrations`: `install_baseline_ytdlp_hook`, `register_source_handlers_hook`. Destructive credential scrub is recovery-only.
- **Recovery hooks** (R18): `frameflow.jobs.handlers.RECOVERY_HOOKS: list[Callable[[AppContext], None]]` (defined by M2, empty by default, run by M5 under the worker lock); M2 appends `scrub_credentials_hook` then `frameflow.media.sources.download_job.mark_interrupted_downloads` (wrapper over `fail_interrupted_downloads(db) -> list[str]`).
- **Test fixtures**: `job_context`, `keystore`, `synthetic_media`, `ffmpeg_tools`, `fake_ytdlp`, `ytdlp_tool`, `fake_release_source`, `source_services`, `downloaded_source_factory`; marker `requires_ffmpeg`.
- **Dependencies**: `httpx`, `cryptography`, `keyring`, `python-multipart`, `pillow` (base).

## Produces for other milestones (summary)

- M3/M4/M5: `frameflow.jobs.handlers` (`register_handler`, `get_handler`, `run_handler`, `HandlerOutcome`, `HandlerResult`, `JobContext`, `CancelToken`, `JobCancelled`), `frameflow.jobs.subprocess_runner.run_cancellable_subprocess`, `tests/engine/jobs_fakes.FakeJobContext` + `job_context` fixture.
- M3: `probe_media`/`MediaProbe` to extend; `SourceVideo.source_hash/width/height/duration_ms` filled after download; `ExtractionConfig.source_hash` filled by `set_extraction_config_source_hash`; routes in `sources.py`/`tools.py` modules shared with M3.
- M5: handlers registered for `download`, `proxy`, `tool_update`; `source_job_input_hash`; `compute_source_review`; proxy always chained after download (handler no-ops when not needed); M5 owns batch counters/status and SIDECAR_INTERRUPTED job recovery.
- M6: routes `/presets*`, `POST /presets/{id}/assets`, `GET /presets/{id}/assets/{asset_id}/content` (R15), `SourceSummaryModel.current_job`/`latest_render` (R16), `POST /projects/{id}/batches`, `GET /batches/{id}`, `GET /projects/{id}/sources`, `GET /sources/{id}`, `POST /projects/{id}/assets`, `GET /artifacts/{id}/download`, `/settings/source-credentials*`, `/tools*` with the schemas above.
- M8: baseline yt-dlp at `FRAMEFLOW_BUNDLED_TOOLS_DIR/<YTDLP_ASSET_NAMES[platform]>`.

## Self-review

1. **Spec coverage (canonical Task 4 + assignment):** SourceAdapter/SourceMetadata/DownloadedSource → T4/T7; local adapter first → T4/T7/T8 (local tests are the deterministic path, live sites stay acceptance); managed yt-dlp baseline/update/checksum/smoke/atomic switch/rollback → T5, routes T13; SourceCredential import/validation/encryption/temp file/deletion on exit and cancel/status → T6/T7/T8, routes T13; private tmp scrub only during recovery under the worker lock (R22) → T6/T8; Bilibili/Douyin adapters behind flags with safe argv and classification → T4 (flags), T7; platform IDs, hashes, duration, orientation-correct dims, thumbnail, sanitized ref → T4/T8; proxy job → T9; per-input independent intake applying the preset → T11; cancellation between inspect, download and probe → T8; tests for duplicate URLs/IDs/file hashes, malformed refs, auth vs extractor, cookie redaction, orphaned cookie file, failed update keeps old, rollback, partial batch → T4/T5/T6/T7/T8/T11. Handler contract + FakeJobContext first → T1. Preset CRUD + assets → T10; batch freezing via M1 service → T11; project assets and artifact download → T12; sources list/detail → T12; `/settings/source-credentials*`, `/tools*` → T13.
2. **Step scan:** every code step names files, signatures and pinned values; algorithm blocks only where tests do not determine order (subprocess runner, update, download promotion, proxy, intake, review derivation).
3. **Type consistency:** `handle_download(ctx, *, services)`, `handle_proxy(ctx, *, services)`, `handle_tool_update(ctx, *, tool, releases)`, `SourceServices` field names (`releases`, not `release_source`), `CredentialStore.temporary_cookie_file`, `place_project_file(conn, project, src, rel)` and `compute_source_review(conn, source)` are used identically across tasks.
4. **Review Focus:** five items, each pinned by named tests in Tasks 1, 4, 5, 6, 8.
5. **Proportion:** code blocks are tests, signatures and algorithm sketches; no function bodies.

## Contradictions and gaps found (decision taken)

1. `full-implementation.md:465` types `JobContext.project_root: Path` ("None-free for project jobs") while `:238` allows project-less `tool_update`/`model_install` jobs. Resolved by canonical R4: `project_root` is the app-data dir for project-less jobs, `JobContext.app_data_dir` added; work dir `project_root / attempt.work_path`.
2. `full-implementation.md:461-473` gives handlers no route to settings, app-data, key store or FFmpeg paths. Decision: dependencies are bound at registration (`SourceServices` closure); registry signatures unchanged.
3. `full-implementation.md:455-459` `HandlerOutcome` has no detail text, yet jobs store `error_detail`. Decision: additive optional `error_detail`.
4. Canonical Task 4 needs a post-download ffprobe for orientation-correct facts (`:563`, `:565`) while ffprobe parsing is listed under Task 5 (`:572`). Decision: M2 creates `media/probe.py` with the minimal parse; M3 extends it additively.
5. Chain "proxy (only if needed)" (`:346`) cannot be decided when the chain is built, before download. Decision: M5 always chains proxy after download; the proxy handler completes with no artifact when the source is playable.
6. `/tools/yt-dlp/rollback` is described as a job (`:383`) but `Job` has no parameter column and rollback downloads nothing. Decision: synchronous rollback with a smoke test; refused (409) while an update job is queued/running.
7. `SourceVideo` has no title or failure fields although the design's adapters return a title (`frame-flow-phase-1-design.md:80`) and "one failure produces one failed row" (`full-implementation.md:564`). Decision: migration 0004 adds `title`, `error_code`, `duplicate_of_source_id`.
8. A malformed or unsupported input has no valid `platform`, so it cannot become a `source_videos` row (`:134`, `:564`). Decision: per-input `rejected` result with no row; if nothing is accepted, 422 and nothing is persisted (copied preset files are removed).
9. Review states ready/needs_attention/failed (`:346`, `:359`) have no derivation rule. Resolved by canonical R7: `compute_source_review` (frontier of the latest chain + segments needing review) is the only derivation; M5's render-ready uses it; M3/M4 feed reasons through extraction warnings and segment review_status.
10. M2 does not update batch counters/status; the amendment at `:440` assigns no owner. Resolved by canonical R7: M5's worker owns batch counters, status and revision; M2 only reads them.
11. `POST /projects/{project_id}/batches` mentions "import options" (`:358`) with no definition. Decision: none implemented; body is `inputs` + optional `preset_id`.
12. Migration numbering: M1 ends at `SCHEMA_VERSION = 3` (`m1-foundation.md:1605`); parallel milestones may also add migrations. Decision: M2 takes `0004`; later milestones renumber at merge in milestone order.
13. M1's route table assigns `assets.py` to "render/editor milestone" and credentials/tools to "sources milestone" (`m1-foundation.md:1849-1851`). Decision: canonical ownership (`full-implementation.md:485`) wins; M2 implements them.
14. Preset assets are not reachable through `/media-access` (project artifacts only, `m1-foundation.md:1246`), but the preset editor (canonical Task 9, `:645`) shows watermark placement. Resolved by canonical R15: M2 adds `GET /presets/{preset_id}/assets/{asset_id}/content` (Task 10).
15. `ToolInstall.path` is "application-data path" (`full-implementation.md:288`), absolute or relative unspecified. Decision: relative to `<app-data>`.
16. Preset-less batches leave sources without `ExtractionConfig`/`RenderSpec` (`m1-foundation.md:895`, seed is a no-op). Not resolved here: M3/M7 must create defaults on first use.
17. M1 resolves FFmpeg inside capabilities without an exported function (`m1-foundation.md:1065`). Decision: `media/tools.resolve_ffmpeg_tools` uses the same rule; M1's capability probe may switch to it.
18. `ExtractionConfig.source_hash` is nullable until download (amendment, `:427`) but M1's only writer bumps the revision. Decision: `set_extraction_config_source_hash` fills NULL once without a revision bump.
19. Owner-only permissions on the cookie temp file (`:295`) are POSIX semantics. Decision: `0o600`/`0o700` on POSIX; on Windows rely on the per-user app-data ACL (flag for M8 verification).
20. The OS-keychain wrapper is needed by both M2 (cookie key) and M4 (provider keys) with no owner. Decision: M2 defines `security/keystore.py`; M4 should reuse it.
