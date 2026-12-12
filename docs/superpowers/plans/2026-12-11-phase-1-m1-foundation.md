# FrameFlow Phase 1 — M1 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stand up the FrameFlow repository, the single application-wide SQLite domain layer (models, migrations, repositories, editor-revision CAS, attempt fence, spend reservation, preset freezing) and the authenticated loopback sidecar API skeleton with its Rust launch/readiness/termination and per-file media scope, so every later milestone only adds feature code on top of fixed interfaces.

**Architecture:** One repository with three runtime parts. `engine/frameflow` (Python 3.12) owns SQLite through plain `sqlite3` repository functions that run inside one `Database.transaction()` helper; that helper publishes JobEvents only after COMMIT. A FastAPI app built by `create_app()` binds a pre-bound 127.0.0.1 socket, guards every HTTP request with token/origin middleware, and exposes health, capabilities, projects, `/media-access` and the `/events` WebSocket; feature routers are empty modules registered now and filled by later milestones. `apps/desktop/src-tauri` (Rust) spawns the sidecar with the token in its environment, reads a one-line readiness handshake, polls `/health`, kills the process tree on exit, and grants exactly one file at a time to the Tauri asset-protocol scope.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, Pydantic v2, `sqlite3` (WAL), psutil, pytest (+ pytest-socket, pytest-timeout, httpx), ruff, mypy; Tauri 2, Rust stable, tokio, reqwest (rustls, no proxy); React + TypeScript + Vite, Vitest, openapi-typescript; uv and pnpm.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` (canonical contract: "Domain model and database contract", "Job state machine", "API contract", "Preview, media transport and events", Tasks 1–3), with `docs/frame-flow-phase-1-design.md` as background. Task 0 (`docs/superpowers/plans/2026-12-11-phase-1-feasibility.md`) is a prerequisite and is not re-planned here; M1 reads its result only for the media-transport decision (Task 18).

**Milestone mapping:** full-plan Task 1 → M1 Task 1; full-plan Task 2 → M1 Tasks 2–9; full-plan Task 3 → M1 Tasks 10–18.

## Global Constraints

- Platforms: macOS ARM64 and Windows x64, one codebase.
- Python 3.12 pinned by `pyproject.toml` (`requires-python = "==3.12.*"`); Rust stable pinned by `rust-toolchain.toml`; Node and pnpm pinned (`.node-version`, `packageManager`).
- Persistence: one application-wide SQLite database at `<app-data>/frameflow.db`, WAL mode, foreign keys enabled, busy timeout, explicit SQL migrations, repository functions. A project is a user-selected folder plus a `projects` row; it holds media files, not its own database.
- Media positions and durations are integer milliseconds in source time. Lifecycle timestamps are UTC ISO-8601 strings ending in Z; SQLite and API use the same serialized representation (M1 fixes the format `YYYY-MM-DDTHH:MM:SS.fffZ`).
- Mask/crop rectangles are normalized to the orientation-correct source display frame; watermark rectangles to the final output frame; top-left origin, (x, y, width, height), finite values, positive area, frame containment.
- All media paths are relative to a project root and normalized before filesystem access.
- Every artifact has a SHA-256 hash, producer step, producer configuration hash and creation time.
- A retry never overwrites an existing artifact; it creates a new attempt.
- Attempt fence: a result is promoted only if its JobAttempt is still the job's active attempt, the job is `running`, and its input hash still matches.
- Durable Job/Batch rows are authoritative; events are published after the corresponding transaction commits; no durable event replay.
- Sidecar binds 127.0.0.1 to an OS-assigned port. JSON API requires `Authorization: Bearer <token>`; the random per-launch token reaches the child only through its inherited environment, is never persisted or logged. WebSocket authenticates its first message (`{token}`) within 5 seconds before any events. Only configured Tauri production origins and the explicit local Vite origin; no wildcard CORS.
- Error envelope: `{ code, message, retryable, field_errors, diagnostic_id }` (M1 adds optional `details`, see Shared interfaces).
- Asset scope starts empty; Rust adds only the exact resolved file for one registered artifact; no directory-wide or user-home scope.
- Logs redact cookies, authorization headers, API keys, signed URLs and raw provider response bodies.
- Do not commit real videos, cookies, credentials or model files. Local check commands never download model weights.
- Use the entity, field, state, error-code and endpoint names of the full plan exactly.

## Review Focus

1. **Event published for work that never committed** (exception inside a transaction, or a commit failure): a subscriber must never see an event for state that is not in SQLite. Pinned by `test_rollback_publishes_no_events_and_runs_rollback_hooks` (Task 4).
2. **Two writers at once** (the future worker thread and an API request thread both writing): must serialize through `BEGIN IMMEDIATE` + a 15 s busy timeout with no filesystem I/O or subprocess inside a write transaction, so normal contention never surfaces "database is locked"; a lock held past the timeout surfaces as a retryable 503 `DATABASE_BUSY`, never a raw `sqlite3.OperationalError`. Pinned by `test_concurrent_writers_serialize_without_lock_errors` and `test_lock_held_past_timeout_raises_database_busy` (Task 4).
3. **Hostile or platform-odd relative paths** (`..`, absolute paths, Windows drive letters, backslashes, symlinks out of the project root, Unicode/space roots): must be rejected before any filesystem access. Pinned by `test_normalize_rel_path_rejects_escapes` and `test_resolve_project_path_rejects_symlinked_parent` (Task 2), `test_freeze_refuses_symlinked_assets_dir` (Task 9), `test_media_access_rejects_symlink_escape` (Task 14) and Rust `rejects_symlink_escape` (Task 16).
4. **Sidecar orphaned when the Tauri process dies or the user closes the app**: the sidecar must exit on its own when its stdin closes, and the Rust manager must kill the process tree after a grace period. Pinned by `test_sidecar_exits_when_stdin_closes` (Task 11) and Rust `forced_kill_when_graceful_shutdown_ignored` (Task 15).
5. **API token leaking** into child processes (yt-dlp/FFmpeg inherit env), logs, error bodies or argv: the sidecar pops the token from `os.environ` at startup, the redaction filter masks it, Rust passes it only in env. Pinned by `test_from_env_pops_token_and_children_do_not_inherit_it` (Task 10), `test_token_absent_from_logs_and_argv` (Task 11) and Rust `token_not_in_child_argv` (Task 15).

---

## File Structure

Responsibilities, one per file. Paths relative to the repository root `/Users/buibatruong/Documents/Projects/frame-flow`.

**Root (Task 1)**
- `pyproject.toml` — Python package `frameflow` (src under `engine/`), extras, pytest/ruff/mypy config.
- `package.json`, `pnpm-workspace.yaml`, `.node-version` — Node/pnpm pins, workspace with `apps/desktop`.
- `rust-toolchain.toml` — exact Rust version.
- `Makefile` — engine/ui/rust/check targets.
- `.gitignore` — environments, build output, media, models, credentials, `work/`.
- `scripts/make_placeholder_icon.py` — stdlib-only 1024×1024 PNG for `tauri icon`.

**Engine (`engine/frameflow/`)**
- `__init__.py` (`__version__`), `__main__.py` (`python -m frameflow doctor|migrate`).
- `errors.py` — `ErrorCode`, `FrameFlowError` hierarchy.
- `config.py` — `SidecarSettings.from_env()`.
- `domain/types.py` — annotated scalar types, `NormalizedRect`, `new_id()`.
- `domain/time.py` — `Clock`, `SystemClock`, `FrozenClock`, `format_utc`, `parse_utc`, `local_day_start_utc`.
- `domain/hashing.py` — `canonical_json`, `sha256_json`, `sha256_bytes`, `sha256_file`.
- `domain/enums.py` — every state/kind enum.
- `domain/project.py`, `domain/preset.py`, `domain/batch.py`, `domain/source.py`, `domain/extraction.py`, `domain/segment.py`, `domain/render.py`, `domain/artifact.py`, `domain/job.py`, `domain/provider.py`, `domain/credentials.py`, `domain/tools.py` — Pydantic entity models.
- `security/paths.py` — `normalize_rel_path`, `resolve_project_path`, `resolve_existing_project_file`.
- `security/session.py` — token comparison and origin allow-list helpers.
- `logging/redaction.py` — `redact`, `register_secret`, `RedactingFilter`, `configure_logging`.
- `db/connection.py` — `Database`, `Transaction`.
- `db/migrate.py` + `db/migrations/0001_core.sql`, `0002_media.sql`, `0003_providers_tools.sql`.
- `db/rows.py` — row → model mappers (JSON decode, 0/1 → bool).
- `db/repositories/{projects,presets,batches,sources,artifacts,extractions,segments,voice,render_specs,snapshots,jobs,provider_requests,spend_limits,source_credentials,tool_installs}.py`.
- `db/editor_revision.py` — editor_revision CAS helper and result attachment.
- `db/reconcile.py` — artifact reconciliation.
- `jobs/events.py` — `EventPublisher`, `EventSubscription`.
- `jobs/state_machine.py` — `ALLOWED_TRANSITIONS`, `assert_transition`.
- `jobs/service.py` — job create/enqueue/start/transition/checkpoint/cancel/retry.
- `services/presets.py` — preset freezing, batch creation, source seeding.
- `api/app.py` — `create_app`, lifespan, startup hooks.
- `api/context.py` — `AppContext`.
- `api/deps.py` — FastAPI dependencies.
- `api/middleware.py` — `RequestIdMiddleware`, `OriginGuardMiddleware`, `TokenAuthMiddleware`.
- `api/errors.py` — exception handlers, `ErrorEnvelope`, `ERROR_RESPONSES`.
- `api/version.py` — `API_VERSION`.
- `api/capabilities.py` — `CapabilityProbes`.
- `api/schemas/common.py` — `ApiModel`.
- `api/routes/__init__.py` — `ROUTERS`, `register_routers`.
- `api/routes/system.py` (health, capabilities, shutdown), `api/routes/events.py` (WebSocket), `api/routes/projects.py`, `api/routes/media.py` — implemented in M1.
- `api/routes/presets.py`, `batches.py`, `jobs.py`, `sources.py`, `editor.py`, `localization.py`, `render.py`, `assets.py`, `settings.py`, `tools.py` — empty `router` modules owned by later milestones.
- `api/export_openapi.py` — writes OpenAPI JSON for TS type generation.
- `sidecar.py` — process entry: settings, socket, uvicorn, readiness line, stdin watchdog.

**Desktop (`apps/desktop/`)**
- `package.json`, `vite.config.ts`, `vitest.config.ts`, `tsconfig.json`, `eslint.config.js`, `index.html`, `src/main.tsx`, `src/app/App.tsx`.
- `src/lib/sidecar.ts`, `src/lib/api/client.ts`, `src/lib/api/errors.ts`, `src/lib/api/events.ts`, `src/lib/api/media.ts`, `src/lib/api/schema.d.ts` (generated).
- `src-tauri/Cargo.toml`, `build.rs`, `tauri.conf.json`, `capabilities/default.json`, `src/main.rs`, `src/lib.rs`, `src/sidecar.rs`, `src/process_tree.rs`, `src/media_scope.rs`, `src/commands.rs`, `tests/sidecar_lifecycle.rs`.

**Tests**
- `tests/conftest.py` — `pending_milestone` → strict xfail hook.
- `tests/engine/conftest.py` — shared fixtures (see Shared interfaces).
- `tests/engine/test_bootstrap.py`, `test_domain_types.py`, `test_domain_models.py`, `test_db_transaction.py`, `test_db_migrations.py`, `test_repo_core.py`, `test_repo_media.py`, `test_editor_revision.py`, `test_jobs_service.py`, `test_provider_requests.py`, `test_preset_freeze.py`, `test_redaction.py`, `test_config.py`, `test_api_security.py`, `test_sidecar_process.py`, `test_api_system.py`, `test_api_events.py`, `test_api_projects.py`, `test_api_media_access.py`. (The full plan names `test_domain.py`, `test_db.py`, `test_api.py`; M1 splits them by responsibility.)
- `tests/fixtures/sidecars/stubborn_sidecar.py`, `tests/fixtures/sidecars/crashing_sidecar.py` — fake sidecars for Rust lifecycle edge cases.
- `tests/ui/lib/api/client.test.ts`, `tests/ui/lib/api/events.test.ts`, `tests/ui/smoke.test.ts`.

---

## Task 1: Repository bootstrap

**Files:**
- Create: `.gitignore`, `pyproject.toml`, `package.json`, `pnpm-workspace.yaml`, `.node-version`, `rust-toolchain.toml`, `Makefile`, `scripts/make_placeholder_icon.py`
- Create: `engine/frameflow/__init__.py`, `engine/frameflow/__main__.py`
- Create: `apps/desktop/` skeleton (files listed in File Structure except `src/lib/**`, `src-tauri/src/{sidecar,process_tree,media_scope,commands}.rs`)
- Create: `tests/conftest.py` (marker hook), `tests/engine/__init__.py`, `tests/engine/conftest.py` (empty fixtures section for now), `tests/engine/test_bootstrap.py`, `tests/ui/smoke.test.ts`

**Interfaces:**
- Consumes: nothing.
- Produces: `frameflow.__version__ == "0.1.0"`; Make targets `engine-test`, `engine-lint`, `engine-format`, `engine-typecheck`, `doctor`, `migrate`, `ui-dev`, `ui-typecheck`, `ui-test`, `ui-lint`, `ui-build`, `api-types`, `rust-test`, `check`; pytest marker `pending_milestone(name)`; `uv run pytest` runs `tests/engine` with outbound connections blocked except 127.0.0.1/::1; marker `pending_milestone` translated to strict xfail by a conftest hook.

- [ ] **Step 1: Initialize git**

Run: `cd /Users/buibatruong/Documents/Projects/frame-flow && git rev-parse --is-inside-work-tree 2>/dev/null || git init -b main`
Expected: `Initialized empty Git repository` (or `true` if it already exists).

- [ ] **Step 2: Write the toolchain pins and Python project**

- `rust-toolchain.toml`: `[toolchain] channel = "<exact X.Y.Z printed by rustc --version on the bootstrap machine>"`, `components = ["rustfmt", "clippy"]`, `targets = ["aarch64-apple-darwin", "x86_64-pc-windows-msvc"]`.
- `.node-version`: the exact current Node LTS version installed (`node --version` without `v`); root `package.json` sets `"packageManager": "pnpm@<exact version>"`, `"engines": {"node": "<same major>.x"}`, `"private": true`, and scripts that delegate to the desktop workspace: `dev`, `typecheck`, `test`, `lint`, `build`, `api:types`.
- `pyproject.toml`: build backend hatchling with `[tool.hatch.build.targets.wheel] packages = ["engine/frameflow"]`; `requires-python = "==3.12.*"`; base dependencies `fastapi`, `uvicorn`, `websockets`, `pydantic>=2`, `psutil`; optional-dependencies `ocr = []`, `asr = []`, `separation = []`, `providers = []` (filled by later milestones after Task 0 pins), `dev = ["pytest", "pytest-socket", "pytest-timeout", "httpx", "ruff", "mypy", "tzdata"]`; `[tool.pytest.ini_options] testpaths = ["tests/engine"]`, `addopts = "--allow-hosts=127.0.0.1,::1 --timeout=60 -p no:cacheprovider"` (no `--disable-socket`: asyncio event loops need socketpairs and sidecar tests need loopback), `markers = ["pending_milestone(name): feature test owned by a later milestone; xfail(strict=True)"]`; `tests/conftest.py` implements `pytest_collection_modifyitems` adding `pytest.mark.xfail(strict=True, reason=f"pending {name}")` to every item carrying `pending_milestone`; ruff line-length 100, target py312; mypy `strict = true`, `files = ["engine/frameflow"]`.
- Generate `uv.lock` with `uv lock`; commit it.

- [ ] **Step 3: Write the failing bootstrap tests**

```python
# tests/engine/test_bootstrap.py
import subprocess, socket, pytest
from pathlib import Path
pytest_plugins = ["pytester"]
from pytest_socket import SocketConnectBlockedError
import frameflow

def test_package_imports_and_reports_version():
    assert frameflow.__version__ == "0.1.0"

def test_pytest_blocks_non_loopback_network():
    with pytest.raises(SocketConnectBlockedError):
        socket.create_connection(("1.1.1.1", 443), timeout=1)

def test_pytest_allows_loopback_connections():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0)); srv.listen()
        socket.create_connection(srv.getsockname(), timeout=1).close()

def test_pending_milestone_marker_is_strict_xfail(pytester):
    pytester.makeconftest((Path(__file__).parents[1] / "conftest.py").read_text())
    pytester.makepyfile("""
        import pytest
        @pytest.mark.pending_milestone("M5")
        def test_fails(): assert False
        @pytest.mark.pending_milestone("M5")
        def test_passes(): assert True
    """)
    r = pytester.runpytest("-p", "no:socket")
    r.assert_outcomes(xfailed=1, failed=1)   # unexpected pass is a strict-xfail failure

@pytest.mark.parametrize("path", [
    "work/feasibility/x.mp4", "cookies.txt", "bilibili.cookies", ".env",
    "models/asr/model.bin", "fixtures/media/generated/clip.mp4", "some/real.mov",
    "apps/desktop/node_modules/x", "apps/desktop/src-tauri/target/x", ".venv/x",
])
def test_gitignore_excludes_secrets_and_media(path):
    assert subprocess.run(["git", "check-ignore", "-q", path]).returncode == 0

def test_gitignore_keeps_synthetic_fixtures():
    assert subprocess.run(["git", "check-ignore", "-q", "fixtures/media/synthetic/grid.mp4"]).returncode == 1
```

`tests/ui/smoke.test.ts`: `expect(1 + 1).toBe(2)` inside `describe("vitest wiring")` — proves the UI runner finds `tests/ui`.

- [ ] **Step 4: Run to verify failure**

Run: `uv sync --extra dev && uv run pytest tests/engine/test_bootstrap.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow` and gitignore cases fail.

- [ ] **Step 5: Implement**

- `engine/frameflow/__init__.py`: `__version__ = "0.1.0"`. `__main__.py`: argparse with subcommands `doctor` and `migrate` that print `not implemented yet` and exit 2 (Tasks 4 and 11 replace them).
- `.gitignore`: `.venv/`, `__pycache__/`, `node_modules/`, `dist/`, `apps/desktop/src-tauri/target/`, `work/`, `models/`, `*.mp4`, `*.mkv`, `*.mov`, `*.flv`, `*.webm`, `*.wav`, `*.m4a`, `*.onnx`, `*.pt`, `*.bin`, `*.safetensors`, `*.ckpt`, `*cookies*.txt`, `*.cookies`, `.env`, `.env.*`, `fixtures/media/generated/`, then `!fixtures/media/synthetic/` and `!fixtures/media/synthetic/**`.
- `apps/desktop`: Vite React TS app (`src/main.tsx` renders `<App/>` showing "FrameFlow"); `vitest.config.ts` with `environment: "jsdom"`, `include: ["../../tests/ui/**/*.test.{ts,tsx}"]`, alias `@` → `apps/desktop/src`; package scripts `dev`, `typecheck` (`tsc --noEmit`), `test` (`vitest run`), `lint` (`eslint .`), `build` (`tsc --noEmit && vite build`), `tauri`, `api:types` (see Task 13). Vite dev server port 1420, `strictPort: true`.
- `src-tauri`: `Cargo.toml` with `tauri = { version = "2", features = ["protocol-asset"] }`, `tauri-plugin-dialog = "2"`, `serde`, `serde_json`, `tokio` (`process`, `io-util`, `time`, `macros`, `rt-multi-thread`, `sync`), `reqwest` (`default-features = false`, `features = ["json", "rustls-tls"]`), `getrandom`, `base64`, `thiserror`, `log`; `[target.'cfg(unix)'.dependencies] libc`; `[target.'cfg(windows)'.dependencies] windows-sys` (features `Win32_System_JobObjects`, `Win32_Foundation`, `Win32_System_Threading`, `Win32_Security`); dev-dependencies `tempfile` and `tauri = { version = "2", features = ["test"] }` (enables `tauri::test::mock_app`). `tauri.conf.json`: `identifier = "app.frameflow.desktop"`, `build.devUrl = "http://localhost:1420"`, `app.security.assetProtocol = {"enable": true, "scope": []}`, CSP `default-src 'self'; connect-src 'self' http://127.0.0.1:* ws://127.0.0.1:*; media-src 'self' asset: http://asset.localhost; img-src 'self' asset: http://asset.localhost data: blob:; script-src 'self' 'wasm-unsafe-eval'`. If Task 0 selects the ticket-stream fallback, add only its loopback sidecar origin (`http://127.0.0.1:<bound-port>`, or the Tauri-supported loopback-port pattern when a dynamic port cannot be injected) to `media-src`; the normal asset transport build does not allow loopback media. Task 14 must verify blob watermark previews and, conditionally, video/audio seek through the ticket stream in the actual WebView. `capabilities/default.json` grants `core:default`, `dialog:default` and the app's own commands only.
- `scripts/make_placeholder_icon.py`: writes `packaging/icons/app-icon.png` (solid `#1F6FEB`, stdlib `zlib`/`struct`); then `pnpm --filter desktop tauri icon ../../packaging/icons/app-icon.png`.
- `Makefile` targets (each a single command line):
  - `engine-test`: `uv run pytest`
  - `engine-lint`: `uv run ruff check engine tests/engine`
  - `engine-format`: `uv run ruff format engine tests/engine`
  - `engine-typecheck`: `uv run mypy`
  - `doctor`: `uv run python -m frameflow doctor`
  - `migrate`: `uv run python -m frameflow migrate --app-data "$(APP_DATA)"`
  - `ui-dev` / `ui-typecheck` / `ui-test` / `ui-lint` / `ui-build`: `pnpm --filter desktop <script>`
  - `api-types`: `pnpm --filter desktop api:types`
  - `rust-test`: `cd apps/desktop/src-tauri && FRAMEFLOW_SIDECAR_CMD='["uv","run","--project","../../..","python","-m","frameflow.sidecar"]' cargo test`
  - `check`: `engine-lint engine-typecheck engine-test ui-typecheck ui-lint ui-test rust-test` (no model downloads; no network beyond loopback).

- [ ] **Step 6: Run to verify pass**

Run: `uv run pytest tests/engine/test_bootstrap.py -v && pnpm install && pnpm --filter desktop test && (cd apps/desktop/src-tauri && cargo build)`
Expected: 15 passed; Vitest `1 passed`; cargo build finishes.

- [ ] **Step 7: Commit**

```bash
git add .gitignore pyproject.toml uv.lock package.json pnpm-lock.yaml pnpm-workspace.yaml .node-version rust-toolchain.toml Makefile scripts packaging/icons engine tests apps/desktop
git commit -m "chore: bootstrap FrameFlow repository and toolchains"
```

---

## Task 2: Scalar types, time, hashing, path safety, errors

**Files:**
- Create: `engine/frameflow/errors.py`, `engine/frameflow/domain/__init__.py`, `domain/types.py`, `domain/time.py`, `domain/hashing.py`, `engine/frameflow/security/__init__.py`, `security/paths.py`
- Test: `tests/engine/test_domain_types.py`

**Interfaces:**
- Consumes: nothing.
- Produces (exact):
  - `errors.ErrorCode(StrEnum)` and `FrameFlowError(code: ErrorCode, message: str, *, status_code: int, retryable: bool = False, field_errors: dict[str, list[str]] | None = None, details: dict[str, object] | None = None, diagnostic: str | None = None)` plus the subclasses in Shared interfaces.
  - `types.UUIDStr`, `UtcTimestamp`, `Ms`, `PositiveMs`, `Sha256Hex`, `RelPath`, `NormalizedRect`, `new_id() -> str`.
  - `time.Clock` (Protocol: `now() -> datetime` aware UTC), `SystemClock`, `FrozenClock(start: datetime)` with `advance(ms: int) -> None`, `format_utc(dt: datetime) -> str`, `parse_utc(s: str) -> datetime`, `local_day_start_utc(now_utc: datetime, tz: tzinfo | None = None) -> str`.
  - `hashing.canonical_json(value: object) -> bytes`, `sha256_json(value: object) -> str`, `sha256_bytes(data: bytes) -> str`, `sha256_file(path: Path) -> str`.
  - `paths.normalize_rel_path(rel: str) -> str`, `resolve_project_path(project_root: Path, rel: str) -> Path`, `resolve_existing_project_file(project_root: Path, rel: str) -> Path`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_domain_types.py
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pytest
from pydantic import TypeAdapter, ValidationError
from frameflow.domain.types import Ms, NormalizedRect, UtcTimestamp, UUIDStr, new_id
from frameflow.domain.time import FrozenClock, format_utc, parse_utc, local_day_start_utc
from frameflow.domain.hashing import canonical_json, sha256_json
from frameflow.security.paths import normalize_rel_path, resolve_project_path, resolve_existing_project_file
from frameflow.errors import PathOutsideProject, ErrorCode

def test_format_utc_ends_with_z_and_millis():
    assert format_utc(datetime(2026, 12, 11, 8, 0, 0, 123456, tzinfo=timezone.utc)) == "2026-12-11T08:00:00.123Z"

def test_format_utc_rejects_naive_datetime():
    with pytest.raises(ValueError):
        format_utc(datetime(2026, 12, 11))

def test_utc_timestamp_type_rejects_offsets():
    ta = TypeAdapter(UtcTimestamp)
    assert ta.validate_python("2026-12-11T08:00:00.000Z")
    for bad in ["2026-12-11T08:00:00+00:00", "2026-12-11 08:00:00.000Z", "2026-12-11T08:00:00Z"]:
        with pytest.raises(ValidationError):
            ta.validate_python(bad)

def test_ms_rejects_float_bool_negative_and_numeric_string():
    ta = TypeAdapter(Ms)
    assert ta.validate_python(0) == 0
    for bad in [1.5, 1.0, True, -1, "10"]:
        with pytest.raises(ValidationError):
            ta.validate_python(bad)

def test_normalized_rect_requires_positive_area_and_containment():
    ok = NormalizedRect(x=0.1, y=0.8, width=0.8, height=0.2)
    assert ok.width == 0.8
    for bad in [dict(x=0, y=0, width=0, height=0.1), dict(x=0.5, y=0, width=0.6, height=0.1),
                dict(x=-0.01, y=0, width=0.5, height=0.5), dict(x=float("nan"), y=0, width=0.5, height=0.5),
                dict(x=0, y=0, width=float("inf"), height=0.5)]:
        with pytest.raises(ValidationError):
            NormalizedRect(**bad)

def test_uuid_str_accepts_lowercase_uuid4_only():
    ta = TypeAdapter(UUIDStr)
    assert ta.validate_python(new_id())
    with pytest.raises(ValidationError):
        ta.validate_python("not-a-uuid")

def test_canonical_json_is_key_order_independent_and_unicode_preserving():
    assert canonical_json({"b": 1, "a": "Tiếng Việt"}) == '{"a":"Tiếng Việt","b":1}'.encode()
    assert sha256_json({"a": 1, "b": 2}) == sha256_json({"b": 2, "a": 1})

def test_local_day_start_utc_handles_dst_day():
    now = datetime(2026, 3, 8, 15, 0, tzinfo=timezone.utc)  # US DST starts 2026-03-08
    assert local_day_start_utc(now, ZoneInfo("America/New_York")) == "2026-03-08T05:00:00.000Z"

def test_frozen_clock_advances_in_ms():
    c = FrozenClock(datetime(2026, 12, 11, tzinfo=timezone.utc)); c.advance(1500)
    assert format_utc(c.now()) == "2026-12-11T00:00:01.500Z"

@pytest.mark.parametrize("rel", ["../x", "a/../../x", "/etc/passwd", "C:\\x", "C:/x", "\\\\server\\share\\x", "", ".", "a/./b/..", "a\x00b"])
def test_normalize_rel_path_rejects_escapes(rel):
    with pytest.raises(PathOutsideProject) as e:
        normalize_rel_path(rel)
    assert e.value.code == ErrorCode.PATH_OUTSIDE_PROJECT

def test_normalize_rel_path_converts_backslashes_and_keeps_unicode():
    assert normalize_rel_path("sources\\abc\\bản gốc.mp4") == "sources/abc/bản gốc.mp4"

def test_resolve_existing_project_file_rejects_symlink_escape(tmp_path):
    root = tmp_path / "dự án"; (root / "sources").mkdir(parents=True)
    outside = tmp_path / "outside.mp4"; outside.write_bytes(b"x")
    try:
        (root / "sources" / "link.mp4").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not permitted on this host")
    with pytest.raises(PathOutsideProject):
        resolve_existing_project_file(root, "sources/link.mp4")
    assert resolve_project_path(root, "sources/new.mp4") == root.resolve() / "sources" / "new.mp4"

def test_resolve_project_path_rejects_symlinked_parent(tmp_path):
    root = tmp_path / "p"; root.mkdir(); outside = tmp_path / "elsewhere"; outside.mkdir()
    try:
        (root / "assets").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted on this host")
    with pytest.raises(PathOutsideProject):
        resolve_project_path(root, "assets/x.png")
    with pytest.raises(PathOutsideProject):
        resolve_project_path(root, "assets/new/dir/x.png")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_domain_types.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.domain`.

- [ ] **Step 3: Implement**

- `Ms = Annotated[StrictInt, Field(ge=0)]`; `PositiveMs = Annotated[StrictInt, Field(gt=0)]`; `UtcTimestamp = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")]` plus an `AfterValidator` that round-trips through `parse_utc`; `Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]`; `UUIDStr` validates with `uuid.UUID(s)` and `str(UUID(s)) == s`; `RelPath = Annotated[str, AfterValidator(normalize_rel_path)]`.
- `NormalizedRect(BaseModel, frozen, extra="forbid")`: `x, y, width, height: float`; model validator: all `math.isfinite`, `x >= 0`, `y >= 0`, `width > 0`, `height > 0`, `x + width <= 1 + 1e-9`, `y + height <= 1 + 1e-9`.
- `canonical_json`: `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`; Pydantic models are dumped with `model_dump(mode="json")` first.
- `local_day_start_utc`: convert `now_utc` to `tz` (or system local when `None` via naive `datetime.combine(local_date, time.min).astimezone()`), take local midnight of that date, convert to UTC, `format_utc`.
- `normalize_rel_path`: reject empty, NUL, leading `/` or `\`, drive letters (`^[A-Za-z]:`), UNC; replace `\` with `/`; split on `/`; reject any `..` and any `.` segment or empty segment; return the joined string (NFC-normalized with `unicodedata.normalize("NFC", ...)`).
- `resolve_project_path` (used for every write): `root = project_root.resolve(strict=True)`, `p = root.joinpath(*normalize_rel_path(rel).split("/"))`; walk from `p.parent` up to the deepest existing ancestor, `resolve(strict=True)` it and require `is_relative_to(root)`; if `p` itself exists, require `p.resolve(strict=True).is_relative_to(root)`; return `p`. Writers then create missing parents with `mkdir(parents=True, exist_ok=True)` and re-check the resolved parent before opening the file with `O_CREAT | O_EXCL`. `resolve_existing_project_file`: `p.resolve(strict=True)` must `is_relative_to(root)` and `is_file()`, else `PathOutsideProject` (escape) or `ArtifactMissing` (missing / not a file).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_domain_types.py -v`
Expected: all passed (symlink test may be SKIPPED on Windows without privilege).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/errors.py engine/frameflow/domain engine/frameflow/security tests/engine/test_domain_types.py
git commit -m "feat(engine): add scalar domain types, UTC time, hashing and path safety"
```

---

## Task 3: Entity models and enums

**Files:**
- Create: `domain/enums.py`, `domain/project.py`, `domain/preset.py`, `domain/batch.py`, `domain/source.py`, `domain/extraction.py`, `domain/segment.py`, `domain/render.py`, `domain/artifact.py`, `domain/job.py`, `domain/provider.py`, `domain/credentials.py`, `domain/tools.py`
- Test: `tests/engine/test_domain_models.py`

**Interfaces:**
- Consumes: Task 2 types.
- Produces: every model and enum listed under "Shared interfaces → Domain models"; `segment_content_hash(source_text: str, translated_text: str | None, start_ms: int, end_ms: int, voice_enabled: bool) -> str`; `validate_active_segments(segments: Sequence[Segment], duration_ms: int | None) -> None`; `default_render_spec_value() -> RenderSpecValue`; `default_preset_value() -> PresetValue`.

Model rules (all domain models inherit `DomainModel` in `domain/types.py` with `ConfigDict(strict=True, extra="forbid", frozen=True)`; enum fields are declared through aliases in `domain/enums.py` such as `JobStateField = Annotated[JobState, Field(strict=False)]` so wire/DB string values still parse while ints, bools and strings are otherwise not coerced; row mappers convert SQLite `0/1` to `bool` explicitly; media times use `Ms`; timestamps use `UtcTimestamp`; IDs use `UUIDStr`):

- `RenderSpecValue` defaults: `SubtitleStyle(font_artifact_id=None, font_family="Noto Sans", font_size_px=48, primary_color="#FFFFFFFF", outline_color="#000000FF", outline_px=3.0, shadow_px=0.0, alignment=2, margin_left_px=40, margin_right_px=40, margin_vertical_px=60)`; `masks=[]`; `watermarks=[]`; `Transform(crop_preset="original", crop_rect=None, target_width=None, target_height=None, mirror=False, speed=1.0)`; `AudioMix(original_volume=1.0, voice_volume=1.0, music_mode="original", vocals_volume=0.15)`; `OutputSettings(container="mp4", video_codec="h264", audio_codec="aac", video_bitrate_kbps=None, quality_preset="balanced")`. The render milestone may refine these defaults; the field names are fixed here.
- Validation ranges: colors `^#[0-9A-F]{8}$` (RGBA); `font_size_px` 8–200; `alignment` 1–9 (ASS numpad); `Mask.mode="blur"` requires `blur_radius` 1–100 and `fill_rgba is None`; `mode="solid"` requires `fill_rgba` and `blur_radius is None`; `Watermark.kind="text"` requires non-empty `text` and `image_artifact_id is None`, `kind="image"` the reverse; `opacity` 0–1; `speed` 0.5–2.0; `target_width/target_height` both None or both even ints 16–4096; `crop_preset="custom"` requires `crop_rect`; volumes 0–2, `vocals_volume` 0–1; OutputSettings.quality_preset is the enum `fast|balanced|quality` (default balanced), mapped to concrete encoder presets by M5.
- `ExtractionConfig`: `sample_fps` default 2.0 range 0.5–5.0; `ocr_merge_gap_ms` default 750; `region` required when `mode in {ocr, hybrid}`; `source_hash: Sha256Hex | None` (null until the source is downloaded — see contradictions).
- `FittingOptions`: `max_speed` default 1.2 range 1.0–1.5; `allow_gap_borrow=True`; `auto_shorten=True`.
- `Segment`: `start_ms < end_ms`; `content_hash` must equal `segment_content_hash(...)` of its fields.
- `Extraction`: `status == "complete"` requires `result_artifact_id`; `no_content`/`unsupported` allow `None`.
- `Job`: `project_id is None` only for `kind in {tool_update, model_install}`; `source_video_id is None` only for `kind in {cleanup, model_install, tool_update}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_domain_models.py (names and key assertions)
def test_segment_content_hash_covers_text_timing_and_voice_enabled():
    h = segment_content_hash("你好", None, 0, 1000, True)
    assert h != segment_content_hash("你好", None, 0, 1001, True)
    assert h != segment_content_hash("你好", "xin chào", 0, 1000, True)
    assert h != segment_content_hash("你好", None, 0, 1000, False)

def test_segment_rejects_inverted_interval_and_wrong_hash(): ...
    # Segment(start_ms=1000, end_ms=1000, ...) -> ValidationError; content_hash="0"*64 -> ValidationError

def test_validate_active_segments_rejects_overlap_and_out_of_duration():
    # [0-1000, 900-2000] -> ValidationFailed with field_errors key "segments[1].start_ms"
    # [0-5001] with duration_ms=5000 -> ValidationFailed "segments[0].end_ms"
    # adjacent [0-1000, 1000-2000] -> passes

def test_mask_mode_requires_matching_parameters(): ...
def test_watermark_kind_requires_matching_payload(): ...
def test_transform_speed_bounds():  # 0.49 and 2.01 rejected; 0.5 and 2.0 accepted
def test_extraction_config_requires_region_for_ocr_and_hybrid(): ...
def test_extraction_complete_requires_result_artifact_but_no_content_does_not(): ...
def test_job_nullable_project_and_source_rules():
    # Job(kind="tool_update", project_id=None, source_video_id=None, ...) ok
    # Job(kind="cleanup", project_id=P, source_video_id=None) ok
    # Job(kind="cleanup", project_id=None, ...) -> ValidationError
    # Job(kind="download", source_video_id=None, ...) -> ValidationError
def test_fitting_defaults_and_bounds():  # FittingOptions().max_speed == 1.2; 1.6 rejected
def test_default_preset_value_round_trips_through_json():
    v = default_preset_value(); assert PresetValue.model_validate_json(v.model_dump_json()) == v
    assert v.auto_run_until == "preview_rendered" and v.separation == "off"
def test_job_event_requires_job_revision_and_allows_null_batch(): ...
def test_job_events_include_source_video_id_for_create_transition_progress_and_cancel(...): ...
    # source job -> exact source ID on every event; global tool/model job -> None; verify websocket/OpenAPI payload too
def test_domain_models_are_strict_but_parse_enum_strings():
    # Batch(..., input_count="3") -> ValidationError; Segment(..., voice_enabled=1) -> ValidationError
    # Segment(..., voice_enabled="true") -> ValidationError; Job(..., state="queued") parses to JobState.queued
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_domain_models.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement the models in the listed files** exactly as named in Shared interfaces, with the rules above. `segment_content_hash` = `sha256_json({"source_text": ..., "translated_text": ..., "start_ms": ..., "end_ms": ..., "voice_enabled": ...})`. `validate_active_segments` assumes ordinal order, collects every error into one `ValidationFailed(field_errors=...)`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_domain_models.py -v && uv run mypy`
Expected: all passed; mypy `Success`.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/domain tests/engine/test_domain_models.py
git commit -m "feat(engine): add domain entity models with validation"
```

---

## Task 4: Database, transaction helper, event publisher, migrations

**Files:**
- Create: `db/__init__.py`, `db/connection.py`, `db/migrate.py`, `db/rows.py`, `db/migrations/0001_core.sql`, `0002_media.sql`, `0003_providers_tools.sql`, `jobs/__init__.py`, `jobs/events.py`
- Modify: `engine/frameflow/__main__.py` (`migrate` subcommand), `tests/engine/conftest.py` (fixtures `app_data_dir`, `frozen_clock`, `publisher`, `app_db`)
- Test: `tests/engine/test_db_transaction.py`, `tests/engine/test_db_migrations.py`

**Interfaces:**
- Consumes: Task 3 `JobEventDraft`, `JobEvent`; Task 2 `Clock`.
- Produces: `Database`, `Transaction`, `migrate`, `SCHEMA_VERSION = 3`, `EventPublisher`, `EventSubscription` (signatures in Shared interfaces).

Schema decisions (tests do not determine them):
- Every connection: `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=15000`, `PRAGMA synchronous=NORMAL`; `isolation_level=None` (explicit `BEGIN IMMEDIATE`/`BEGIN`); one connection per thread (thread-local) opened with `check_same_thread=False` only so that `Database.close()` can close every tracked connection from the shutdown thread after all workers have stopped; a connection is never used by two threads concurrently. `sqlite3.OperationalError` "database is locked/busy" escaping `BEGIN IMMEDIATE` or a statement is converted to `DatabaseBusy` (503, `DATABASE_BUSY`, retryable). Rule for all milestones: no filesystem copy/hash, network call or subprocess inside a write transaction — prepare first, then write rows.
- Schema version is `PRAGMA user_version`. Each migration file runs in its own `BEGIN IMMEDIATE … COMMIT` with `PRAGMA user_version = N` inside it. `user_version > SCHEMA_VERSION` raises `SchemaTooNew`.
- JSON columns are `TEXT NOT NULL CHECK (json_valid(col))` (or nullable with `col IS NULL OR json_valid(col)`); timestamps `CHECK (col GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]Z')`; enums `CHECK (col IN (...))` with exactly the domain values; booleans `INTEGER CHECK (col IN (0,1))`.
- `0001_core.sql`: `projects` (`root_path UNIQUE`), `presets` (columns `extraction_defaults_json, render_spec_defaults_json, voice_json, translation_profile_json, fitting_json, separation, auto_run_until`), `preset_assets` (`owner_preset_id` nullable, `ON DELETE SET NULL`; `rel_path` relative to `<app-data>`), `batches` (`preset_id` plain TEXT without FK because presets may be deleted; `applied_preset_json` nullable), `source_videos` (partial unique indexes `UNIQUE(project_id, platform, platform_source_id) WHERE platform_source_id IS NOT NULL` and `UNIQUE(project_id, source_hash) WHERE source_hash IS NOT NULL`; `active_extraction_id` without FK — checked by the editor/extraction services), `artifacts` (`status IN ('ready','stale')` default `'ready'`, `UNIQUE(project_id, path)`), `jobs` (`queue_position INTEGER NULL`, index `(state, queue_position)`; CHECKs for nullable project/source rules), `job_attempts` (`UNIQUE(job_id, attempt_number)`, `attempt_number > 0`).
- `0002_media.sql`: `extraction_configs` (PK `source_video_id`), `extractions` (CHECK `status <> 'complete' OR result_artifact_id IS NOT NULL`), `segments` (CHECK `start_ms >= 0 AND start_ms < end_ms`, index `(extraction_id, deleted_at, ordinal)`), `voice_artifacts` (with `artifact_id` FK → artifacts), `render_specs` (PK `source_video_id`, `value_json`), `render_snapshots` (`body_json`, `canonical_sha256`; trigger `render_snapshots_immutable BEFORE UPDATE ON render_snapshots BEGIN SELECT RAISE(ABORT, 'render_snapshots are immutable'); END`).
- `0003_providers_tools.sql`: `provider_requests` (index `(provider, created_at)`, `reserved_cost REAL NOT NULL CHECK (reserved_cost >= 0)`, `acknowledged_at TEXT NULL`), `spend_limits` (PK `provider`), `source_credentials` (PK `platform`), `tool_installs` (partial unique `UNIQUE(tool) WHERE is_active = 1`).

Post-commit publication algorithm (`Transaction.__exit__` on success):

```
1. for each pending draft with batch_id: batch_revision = SELECT revision FROM batches WHERE id = draft.batch_id   (inside the tx)
2. COMMIT   (on failure: ROLLBACK, run on_rollback hooks, drop drafts, re-raise)
3. for each draft in emit order: publisher.publish(draft, batch_revision=...)   (exceptions logged, never raised)
4. run after_commit hooks in order
On exception before step 2: ROLLBACK, run on_rollback hooks (reverse order), drop drafts, re-raise.
Opening a transaction while this thread already has one raises NestedTransactionError.
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_db_transaction.py
def test_connection_pragmas(app_db):
    c = app_db.connection()
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA busy_timeout").fetchone()[0] == 15000

def test_commit_publishes_events_after_commit_with_batch_revision(app_db, publisher, project, make_batch):
    batch = make_batch()
    sub = publisher.subscribe()
    with app_db.transaction() as tx:
        tx.conn.execute("UPDATE batches SET revision = revision + 1 WHERE id = ?", (batch.id,))
        tx.emit(JobEventDraft(job_id=new_id(), project_id=project.id, source_video_id=None, job_revision=2, batch_id=batch.id,
                              event_type="state_changed", state="queued", step="queued", progress=None,
                              artifact_id=None, message="queued"))
        assert publisher.published == []          # nothing before commit
    [ev] = publisher.published
    assert ev.batch_revision == batch.revision + 1 and ev.sequence == 1 and ev.created_at.endswith("Z")

def test_rollback_publishes_no_events_and_runs_rollback_hooks(app_db, publisher, project):
    ran = []
    with pytest.raises(RuntimeError):
        with app_db.transaction() as tx:
            tx.conn.execute("UPDATE projects SET name = 'x' WHERE id = ?", (project.id,))
            tx.emit(make_draft(project.id)); tx.on_rollback(lambda: ran.append("rb")); tx.after_commit(lambda: ran.append("ac"))
            raise RuntimeError("boom")
    assert publisher.published == [] and ran == ["rb"]
    assert get_project(app_db.connection(), project.id).name == project.name

def test_nested_transaction_is_rejected(app_db):
    with app_db.transaction():
        with pytest.raises(NestedTransactionError):
            with app_db.transaction(): pass

def test_concurrent_writers_serialize_without_lock_errors(app_db, project):
    # 2 threads x 50 transactions each incrementing a counter column (projects.updated_at rewrite + a test table)
    # assert final count == 100 and no sqlite3.OperationalError raised in either thread

def test_lock_held_past_timeout_raises_database_busy(tmp_path):
    # Database(path, busy_timeout_ms=200); another raw connection holds BEGIN IMMEDIATE;
    # with pytest.raises(DatabaseBusy) as e: with db.transaction(): ...
    # assert e.value.code == "DATABASE_BUSY" and e.value.retryable is True

def test_close_closes_connections_opened_in_other_threads(tmp_path): ...  # open in 3 threads, close() from main -> no ProgrammingError

def test_publisher_sequence_increases_across_threads(publisher): ...  # 4 threads x 25 publishes -> sequences == set(range(1,101))

def test_subscription_overflow_marks_subscriber_lagging(publisher):
    sub = publisher.subscribe(maxsize=2)
    for _ in range(3): publisher.publish(make_draft(None), batch_revision=None)
    assert sub.overflowed is True
```

```python
# tests/engine/test_db_migrations.py
def test_fresh_database_migrates_to_head(tmp_path):
    db = Database(tmp_path / "frameflow.db"); assert migrate(db) == SCHEMA_VERSION
    names = {r[0] for r in db.connection().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"projects","presets","preset_assets","batches","source_videos","artifacts","jobs","job_attempts",
            "extraction_configs","extractions","segments","voice_artifacts","render_specs","render_snapshots",
            "provider_requests","spend_limits","source_credentials","tool_installs"} <= names

def test_migrate_upgrades_v1_database_preserving_rows(tmp_path):
    db = Database(tmp_path / "frameflow.db"); assert migrate(db, target=1) == 1
    insert a project row with raw SQL; assert migrate(db) == SCHEMA_VERSION; project row still present; user_version == SCHEMA_VERSION

def test_historical_v3_migration_is_explicit(tmp_path):
    db = Database(tmp_path / "v3.db"); assert migrate(db, target=3) == 3
    assert db.connection().execute("PRAGMA user_version").fetchone()[0] == 3

def test_migrate_is_idempotent(tmp_path): ...            # second migrate() returns SCHEMA_VERSION, no error
def test_newer_schema_is_refused(tmp_path):              # PRAGMA user_version=99 -> SchemaTooNew, code SCHEMA_TOO_NEW
def test_failed_migration_rolls_back_that_step(tmp_path, monkeypatch):
    # monkeypatch MIGRATIONS to [real 0001, broken SQL]; migrate raises; user_version == 1; no partial tables from step 2
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_db_transaction.py tests/engine/test_db_migrations.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.db`. (Fixtures `project`/`make_batch` come from Task 5; until then those two tests error — implement Task 5's fixtures in this step's conftest using raw SQL inserts, then switch them to repositories in Task 5.)

- [ ] **Step 3: Implement** `Database`, `Transaction`, `migrate(db, target=None)`, `EventPublisher`, `EventSubscription`, SQL files, `__main__ migrate --app-data <dir>` (prints `schema_version=<SCHEMA_VERSION>`). `EventPublisher.publish` is thread-safe: a `threading.Lock` guards the sequence counter and the subscriber list; every event is appended to `published` when `record=True`. Delivery to each subscription goes through `EventSubscription._deliver(event)`, which runs `queue.put_nowait` inside `try/except QueueFull` and on overflow sets `overflowed = True`, closes the subscription and wakes a pending `get()` (which then raises `SubscriptionClosed`). With a bound loop, `publish` schedules `loop.call_soon_threadsafe(sub._deliver, event)`; with no bound loop (unit tests) it calls `sub._deliver(event)` synchronously, so the bounded overflow behavior is identical in both contexts.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_db_transaction.py tests/engine/test_db_migrations.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db engine/frameflow/jobs engine/frameflow/__main__.py tests/engine
git commit -m "feat(engine): add SQLite database, migrations and post-commit event publication"
```

---

## Task 5: Core repositories and artifact reconciliation

**Files:**
- Create: `db/repositories/__init__.py`, `projects.py`, `presets.py`, `batches.py`, `sources.py`, `artifacts.py`, `db/reconcile.py`
- Modify: `tests/engine/conftest.py` (fixtures `project_root`, `project`, `make_project`, `make_preset`, `make_preset_asset`, `make_batch`, `make_source_video`, `make_artifact` now use repositories)
- Test: `tests/engine/test_repo_core.py`

**Interfaces:**
- Consumes: `Transaction`, domain models.
- Produces: the repository signatures listed under Shared interfaces for these modules; `reconcile_project_artifacts(db: Database, project, *, verify_hashes: bool = False) -> ReconcileReport` (scans and hashes outside any write transaction, then marks stale in one short transaction).

Rules: write functions take `tx: Transaction` and stamp `updated_at` with `tx.now_iso`; insert functions take the complete model (callers build timestamps from `tx.now_iso`); read functions take `conn: sqlite3.Connection` and return models or `None`; `*_for_project` getters return `None` when the row belongs to another project. `update_batch` increments `revision` by exactly one per call. `delete_preset` returns the `PresetAsset`s that are no longer referenced by any remaining preset value (caller deletes files after commit via `tx.after_commit`).

- [ ] **Step 1: Write the failing tests**

```python
def test_project_round_trip_and_unique_root(app_db, project_root): ...
    # insert_project then get_project equals; second project with same root_path -> DuplicateProjectRoot (409)
def test_duplicate_source_identity_rejected_within_project_only(app_db, make_project, make_source_video):
    a = make_source_video(platform="bilibili", platform_source_id="BV1xx")
    with pytest.raises(DuplicateSource) as e: make_source_video(project_id=a.project_id, platform="bilibili", platform_source_id="BV1xx")
    assert e.value.details == {"existing_source_id": a.id}
    other = make_project(); make_source_video(project_id=other.id, platform="bilibili", platform_source_id="BV1xx")  # allowed
def test_duplicate_source_hash_rejected(app_db, make_source_video): ...   # same project, same source_hash -> DuplicateSource
def test_update_batch_increments_revision_once_per_call(app_db, make_batch): ...  # counts+status in one call -> revision +1
def test_artifact_for_other_project_is_invisible(app_db, make_project, make_artifact):
    art = make_artifact(kind="watermark", rel_path="assets/a.png", content=b"png")
    assert get_artifact_for_project(app_db.connection(), art.id, make_project().id) is None
def test_missing_artifact_reconciliation_marks_stale_not_deleted(app_db, project, project_root, make_artifact):
    ok = make_artifact(kind="thumbnail", rel_path="sources/s/thumbnail.jpg", content=b"a")
    gone = make_artifact(kind="proxy", rel_path="sources/s/proxy.mp4", content=b"b")
    (project_root / "sources/s/proxy.mp4").unlink()
    report = reconcile_project_artifacts(app_db, project)
    assert report.stale_ids == [gone.id]
    assert get_artifact(app_db.connection(), gone.id).status == "stale"
    assert get_artifact(app_db.connection(), ok.id).status == "ready"
def test_reconciliation_with_hash_verification_detects_modified_file(...): ...  # same size, different bytes, verify_hashes=True -> stale
def test_reconciliation_skips_rows_changed_during_scan(...): ...  # row replaced/re-registered between scan and mark -> not marked stale
def test_reconciliation_marks_symlink_escape_stale_without_reading_target(...): ...  # artifact path replaced by symlink to outside file (skip if symlinks unsupported); monkeypatched sha256_file never called with the outside path
def test_preset_update_requires_expected_revision(app_db, make_preset):
    p = make_preset(); updated = update_preset(tx, p.id, expected_revision=1, value=...)  # revision == 2
    with pytest.raises(RevisionConflict) as e: update_preset(tx, p.id, expected_revision=1, value=...)
    assert e.value.details == {"current_revision": 2}
def test_delete_preset_returns_only_unreferenced_assets(app_db, make_preset, make_preset_asset): ...
    # asset A referenced only by deleted preset -> returned; asset B also referenced by another preset -> kept, owner_preset_id NULL
def test_insert_artifact_rejects_non_normalized_path(app_db, project): ...  # "../x" -> PathOutsideProject
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_repo_core.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.db.repositories`.

- [ ] **Step 3: Implement** the repository modules, `db/rows.py` mappers (JSON decode, `0/1 → bool`), and `reconcile_project_artifacts` (phase 1, read connection only: list `ready` artifacts; for each, call `resolve_existing_project_file(project.root_path, artifact.path)` before any `stat`/read — `PathOutsideProject` (symlink escape) or `ArtifactMissing` → candidate without touching the target; size mismatch → candidate; with `verify_hashes`, also `sha256_file != sha256` → candidate. Phase 2, one short write transaction: `UPDATE artifacts SET status='stale' WHERE id=? AND status='ready' AND sha256=? AND path=?` for each candidate; never deletes rows). `DuplicateSource` is raised by catching `sqlite3.IntegrityError` on the partial unique indexes and reading the existing ID.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_repo_core.py tests/engine/test_db_transaction.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db tests/engine
git commit -m "feat(engine): add core repositories and artifact reconciliation"
```

---

## Task 6: Media repositories, snapshots and the editor_revision CAS helper

**Files:**
- Create: `db/repositories/extractions.py`, `segments.py`, `voice.py`, `render_specs.py`, `snapshots.py`, `db/editor_revision.py`
- Test: `tests/engine/test_repo_media.py`, `tests/engine/test_editor_revision.py`

**Interfaces:**
- Consumes: Task 5 repositories and fixtures.
- Produces: repository signatures for these modules and the CAS helper (Shared interfaces): `cas_editor_revision`, `bump_editor_revision`, `attach_segment_result`.

CAS algorithm (`cas_editor_revision`), one statement then a read on failure:

```
UPDATE source_videos SET editor_revision = editor_revision + 1
 WHERE id = :sid AND editor_revision = :expected AND active_extraction_id IS :expected_active
-- rowcount == 1 -> return expected + 1
-- rowcount == 0 -> row missing: NotFound; else RevisionConflict(details={"current_revision": r, "current_active_extraction_id": a})
```

Callers run it first inside their transaction, then apply their changes; any later failure rolls back the bump. `attach_segment_result` checks, in this order: segment exists and `deleted_at IS NULL`; its `extraction_id` equals the source's `active_extraction_id`; `content_hash == expected_content_hash` — any failure raises `StaleResult`. It then writes only the fields set on `SegmentResultUpdate`, recomputes `content_hash`, sets `updated_at`, calls `bump_editor_revision`; if `review_status` changed and the source has a `batch_id`, it also calls `bump_batch_revision` in the same transaction (canonical: batch revision changes with any member review state); returns the new editor revision. RenderSpec is not rewritten: its revision identifies its last save; later rendering checks expected editor_revision by CAS, never equality with RenderSpec.revision (R19).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_editor_revision.py
def test_cas_increments_and_returns_new_revision(app_db, source_with_active_set): ...       # 1 -> 2
def test_cas_conflict_reports_current_revision(app_db, source_with_active_set): ...         # expected 5 -> RevisionConflict, details current_revision == 1
def test_cas_checks_expected_active_extraction(app_db, source_with_active_set): ...         # wrong extraction id -> RevisionConflict
def test_revision_conflict_on_save_after_job_attached_result(app_db, source_with_active_set):
    src, seg = source_with_active_set                      # editor_revision == 1, editor loaded revision 1
    with app_db.transaction() as tx:
        new_rev = attach_segment_result(tx, segment_id=seg.id, expected_content_hash=seg.content_hash,
                                        update=SegmentResultUpdate(translated_text="Xin chào", translation_status="complete"))
    assert new_rev == 2
    with pytest.raises(RevisionConflict) as e, app_db.transaction() as tx:
        cas_editor_revision(tx, src.id, expected_editor_revision=1, expected_active_extraction_id=src.active_extraction_id)
    assert e.value.details["current_revision"] == 2
    assert get_segment(app_db.connection(), seg.id).translated_text == "Xin chào"
def test_attach_review_status_change_bumps_batch_revision(app_db, source_in_batch_with_active_set): ...  # batch.revision +1; translated_text-only attach leaves it unchanged
def test_attach_rejects_changed_content_hash(app_db, source_with_active_set): ...            # editor patched text first -> StaleResult, revision unchanged
def test_attach_rejects_tombstoned_segment_and_inactive_extraction(...): ...
# Transaction-level atomicity only. The command-level EditorDraft test (create/patch/split/merge/delete + RenderSpec +
# localization_settings with one invalid command) belongs to the editor milestone that implements PUT /sources/{id}/editor.
def test_editor_transaction_with_one_invalid_command_rolls_back_everything(app_db, source_with_active_set):
    src, seg = source_with_active_set
    with pytest.raises(sqlite3.IntegrityError):
        with app_db.transaction() as tx:
            cas_editor_revision(tx, src.id, expected_editor_revision=1, expected_active_extraction_id=src.active_extraction_id)
            update_segment(tx, seg.model_copy(update={...source_text="改了", content_hash=<recomputed>}))
            tx.conn.execute("UPDATE segments SET end_ms = start_ms WHERE id = ?", (seg.id,))  # violates CHECK
    assert get_source_video(app_db.connection(), src.id).editor_revision == 1
    assert get_segment(app_db.connection(), seg.id).source_text == seg.source_text
```

```python
# tests/engine/test_repo_media.py
def test_extraction_config_upsert_uses_revision_cas(...): ...           # rev 1 -> 2; stale expected -> RevisionConflict
def test_no_content_extraction_persists_without_artifact(...): ...      # status no_content, result_artifact_id None round-trips
def test_complete_extraction_without_artifact_rejected_by_db(...): ...  # raw insert -> IntegrityError
def test_list_active_segments_excludes_tombstones_and_orders_by_ordinal(...): ...
def test_render_snapshot_is_immutable(app_db, make_snapshot_body):
    body = make_snapshot_body()
    with app_db.transaction() as tx: snap = insert_render_snapshot(tx, project_id=body.project_id, source_video_id=body.source_video_id, body=body)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"), app_db.transaction() as tx:
        tx.conn.execute("UPDATE render_snapshots SET body_json = '{}' WHERE id = ?", (snap.id,))
    assert get_render_snapshot(app_db.connection(), snap.id).canonical_sha256 == sha256_json(snap.body)
def test_get_render_snapshot_detects_tampered_hash(...): ...            # rewrite via a dropped trigger in test -> SnapshotCorrupt
def test_render_spec_revision_tracks_editor_revision(...): ...          # upsert_render_spec(tx, spec with revision=2) after CAS to 2; mismatch -> ValueError
def test_voice_artifact_links_registered_artifact(...): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_repo_media.py tests/engine/test_editor_revision.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** the modules. `insert_render_snapshot(tx, *, project_id, source_video_id, body) -> RenderSnapshot` computes `canonical_sha256 = sha256_json(body)`; `get_render_snapshot` recomputes and raises `SnapshotCorrupt` on mismatch. `upsert_render_spec` requires `spec.revision == source.editor_revision` in the same transaction.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_repo_media.py tests/engine/test_editor_revision.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db tests/engine
git commit -m "feat(engine): add media repositories, immutable snapshots and editor revision CAS"
```

---

## Task 7: Job repositories, state machine, attempt fence and job service

**Files:**
- Create: `db/repositories/jobs.py`, `jobs/state_machine.py`, `jobs/service.py`
- Modify: `tests/engine/conftest.py` (fixture `make_job`)
- Test: `tests/engine/test_jobs_service.py`

**Interfaces:**
- Consumes: `Transaction.emit`, `JobEventDraft`, job/attempt models.
- Produces: `ALLOWED_TRANSITIONS`, `assert_transition`, `check_attempt_fence`, and job service functions `create_job`, `enqueue_job`, `start_attempt`, `transition_job`, `checkpoint_job`, `cancel_job`, `retry_job` (signatures in Shared interfaces).

Decisions:
- `ALLOWED_TRANSITIONS`: `created→{queued,cancelled}`, `queued→{running,cancelled}`, `running→{waiting_review,completed,failed,cancelled}`, `waiting_review→{queued,completed,cancelled}`, `failed→{queued,cancelled}`, `cancelled→{queued}` (only via `retry_job`), `completed→{}`.
- Every state change, step change or progress checkpoint increments `Job.revision` by one and emits exactly one `JobEventDraft` with `job_revision` = new revision, `project_id`, `source_video_id` (copied from the job; nullable for global jobs), `batch_id` (looked up from the job's source, or `None`), `state`, `step`, `progress`, `artifact_id = output_artifact_id`, safe `message`. `event_type` values: `state_changed`, `progress`.
- `enqueue_job` sets `queue_position = COALESCE(MAX(queue_position), 0) + 1` (FIFO key across all projects).
- `start_attempt` (queued→running): `attempts += 1`; inserts `JobAttempt(attempt_number=attempts, state="running", input_snapshot_hash=job.input_snapshot_hash, work_path=f"work/{job.id}/attempt-{n}")`; sets `active_attempt_id`, `started_at`; clears `queue_position`. It does not create directories (the worker does).
- `transition_job` leaving `running` requires `attempt_state` (`completed`, `failed`, `cancelled` or `outcome_unknown`) and closes the active attempt with it and `finished_at`. `completed`, `failed`, `cancelled` set `finished_at`. Every exit from running clears `active_attempt_id` after closing the attempt (the attempt remains queryable by ID). When the new state is `completed` and `next_job_id` is set, the same call enqueues the next job (created→queued) in the same transaction.
- `retry_job` (failed/cancelled/waiting_review → queued): query unacknowledged ProviderRequests in `sent` or `outcome_unknown` joined through **all** JobAttempts of this job (including cancelled and finished attempts); if any exist and not `acknowledge_possible_charge` → `AcknowledgementRequired` (409), regardless of Job.error_code. With acknowledgement, set `acknowledged_at=tx.now_iso` on precisely those rows in the same transaction as the retry. A still-running provider completion must not clear this acknowledgement. `completed` → `InvalidStateTransition` (409). It clears `error_code/error_detail`, `active_attempt_id`, and `finished_at` atomically with state queued, for failed/cancelled/waiting_review alike; the new attempt is created by `start_attempt` when the worker picks it up and only then becomes active.
- Task 7 implements the retry lookup/acknowledgement with local SQL joins against the already-created provider_requests/job_attempts tables, so Task 7 does not import helpers first introduced in Task 8. Task 8 factors these same queries into the public provider helpers; regression tests pin identical behavior.
- `check_attempt_fence` raises `AttemptFenceRejected` unless all hold: `job.active_attempt_id == attempt_id`, `job.state == running`, `attempt.state == running`, `job.input_snapshot_hash == attempt.input_snapshot_hash == input_snapshot_hash`.

- [ ] **Step 1: Write the failing tests**

```python
def test_every_allowed_transition_succeeds_and_others_raise(app_db, make_job): ...  # parametrize over all 7x7 pairs
def test_transition_increments_revision_and_emits_one_event_after_commit(app_db, publisher, make_job): ...
def test_checkpoint_increments_revision_without_state_change(app_db, publisher, make_job): ...
def test_attempt_numbers_are_monotonic_and_unique(app_db, make_job):
    # start, fail, retry, start -> attempt numbers [1, 2]; raw insert of duplicate (job_id, 2) -> IntegrityError
def test_late_result_from_cancelled_attempt_rejected(app_db, make_job):
    job = make_job(state="queued", input_snapshot_hash=H)
    with app_db.transaction() as tx: job, a1 = start_attempt(tx, job.id)
    with app_db.transaction() as tx: cancel_job(tx, job.id)
    with app_db.transaction() as tx: retry_job(tx, job.id, acknowledge_possible_charge=False); job, a2 = start_attempt(tx, job.id)
    with pytest.raises(AttemptFenceRejected), app_db.transaction() as tx:
        check_attempt_fence(tx.conn, job_id=job.id, attempt_id=a1.id, input_snapshot_hash=H)
    with app_db.transaction() as tx:
        check_attempt_fence(tx.conn, job_id=job.id, attempt_id=a2.id, input_snapshot_hash=H)  # passes
    assert get_job_attempt(app_db.connection(), a1.id).state == "cancelled"
def test_fence_rejects_wrong_hash_and_non_running_job(...): ...
def test_cancel_clears_active_attempt(...): ...
def test_retry_unresolved_provider_requests_requires_acknowledgement(...):
    # parameterize job states failed/cancelled/waiting_review and request states sent/outcome_unknown;
    # Job.error_code may be None. False -> 409/no writes. True -> queued, acknowledged_at set, active_attempt_id None.
    # unresolved requests from older attempts count; acknowledged requests do not block.

def test_retry_clears_finished_attempt_pointer_for_all_retryable_states(...): ...
    # failed, cancelled, waiting_review -> queued with active_attempt_id None; only start_attempt installs a new pointer
def test_completed_job_cannot_be_retried(...): ...            # InvalidStateTransition, code INVALID_STATE_TRANSITION
def test_leaving_running_requires_attempt_state(...): ...      # ValueError
def test_completing_job_enqueues_next_job_in_same_transaction(app_db, publisher, make_job):
    nxt = make_job(state="created"); job = make_job(state="running", next_job_id=nxt.id)
    # transition_job(..., "completed", attempt_state="completed") -> nxt.state == "queued"; two events published
def test_enqueue_assigns_fifo_positions_across_projects(...): ...  # jobs from two projects enqueued alternately -> positions 1..4 in enqueue order
def test_create_job_enforces_nullable_rules(...): ...            # cleanup without source ok; tool_update without project ok; download without source -> ValidationFailed
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_jobs_service.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** `db/repositories/jobs.py`, `jobs/state_machine.py`, `jobs/service.py` as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_jobs_service.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db/repositories/jobs.py engine/frameflow/jobs tests/engine
git commit -m "feat(engine): add job state machine, attempt fence and job service"
```

---

## Task 8: Provider requests, spend reservation, credentials and tool installs repositories

**Files:**
- Create: `db/repositories/provider_requests.py`, `spend_limits.py`, `source_credentials.py`, `tool_installs.py`
- Test: `tests/engine/test_provider_requests.py`

**Interfaces:**
- Consumes: `Transaction`, `local_day_start_utc`.
- Produces: `reserve_provider_request`, `mark_provider_request_sent`, `mark_provider_request_not_sent`, `resolve_provider_request`, `mark_provider_request_outcome_unknown`, `list_unresolved_provider_requests`, `recover_provider_requests_on_startup`, `spend_usage`, `get_spend_limit`, `put_spend_limit`, source-credential and tool-install functions (Shared interfaces).

Decisions:
- `ProviderRequest.status` transitions: `prepared → {sent, not_sent}`; `sent → {not_sent, succeeded, failed, outcome_unknown}`; others terminal. Any other transition raises `InvalidStateTransition`. Callers (localization milestone) persist `sent` in its own committed transaction immediately before handing the request to the HTTP client; `sent → not_sent` is only for a DNS/TCP-connect/TLS failure before the first request byte (the HTTP wrapper must report the phase; unknown phase → `outcome_unknown`); any later error or crash → `outcome_unknown`; a provider error response → `failed` (reservation kept).
- `recover_provider_requests_on_startup(tx) -> RecoveryResult(not_sent_ids: list[str], outcome_unknown_ids: list[str])`: every `prepared` row → `not_sent` (releases reservation, since `sent` is always persisted before transmission); every `sent` row → `outcome_unknown`. Job-state consequences (waiting_review/PROVIDER_OUTCOME_UNKNOWN) are applied by the jobs milestone's recovery hook, which calls this function.
- `spend_usage(conn, provider, since_utc)` = `SUM(reserved_cost)` over status in `('prepared','sent','succeeded','failed','outcome_unknown')` with `created_at >= since_utc`. `not_sent` releases its reservation.
- `reserve_provider_request` must run in an `IMMEDIATE` transaction; order: `reserved_cost is None` → `SpendPriceUnknown`; no `spend_limits` row → `SpendLimitUnset`; `usage + reserved_cost > daily_cap` → `SpendCapReached` (details `{"provider", "daily_cap", "usage", "requested"}`); otherwise insert the `prepared` row. Refusals insert no row (the request never existed as a sendable request); `not_sent` is for a `prepared` or `sent` row that provably never transmitted a byte.
- `SpendLimit` row: `provider`, `billing_unit`, `unit_price: float | None`, `daily_cap: float`, `updated_at` — `unit_price` is where the "configured per-unit price" lives (callers compute `reserved_cost`; `None` price → they pass `reserved_cost=None`).
- `activate_tool_install(tx, tool, install_id)`: in one transaction set the previous active row `is_active=0` and the new row `is_active=1`; partial unique index guarantees one active.

- [ ] **Step 1: Write the failing tests**

```python
def test_reserve_refuses_unknown_price(app_db, attempt): ...       # reserved_cost=None -> SpendPriceUnknown, code SPEND_PRICE_UNKNOWN, no row
def test_reserve_refuses_without_spend_limit(app_db, attempt): ... # SpendLimitUnset, code SPEND_LIMIT_UNSET
def test_reserve_refuses_over_cap_and_inserts_nothing(app_db, attempt, frozen_clock):
    put_spend_limit(tx, SpendLimit(provider="tts", billing_unit="kchar", unit_price=0.5, daily_cap=10.0, updated_at=tx.now_iso))
    reserve(cost=6.0) ok; with pytest.raises(SpendCapReached): reserve(cost=5.0)
    assert spend_usage(conn, "tts", day_start) == 6.0
def test_not_sent_releases_reservation_but_post_send_failure_keeps_it(app_db, attempt):
    a = reserve(cost=4); b = reserve(cost=4)
    mark_provider_request_not_sent(tx, a.id); mark_provider_request_sent(tx, b.id); resolve_provider_request(tx, b.id, status="failed", ...)
    assert spend_usage(conn, "tts", day_start) == 4.0
def test_sent_to_not_sent_releases_reservation(app_db, attempt): ...     # sent -> not_sent (connect failure) -> usage drops by its cost
def test_startup_recovery_releases_prepared_and_flags_sent(app_db, attempt):
    p_ = reserve(cost=2); s_ = reserve(cost=3); mark_provider_request_sent(tx, s_.id)
    with app_db.transaction() as tx: res = recover_provider_requests_on_startup(tx)
    assert res.not_sent_ids == [p_.id] and res.outcome_unknown_ids == [s_.id]
    assert spend_usage(conn, "tts", day_start) == 3.0
def test_usage_resets_at_local_midnight(app_db, attempt, frozen_clock): ...  # reservation at 23:59 local yesterday not counted (tz=ZoneInfo("Asia/Ho_Chi_Minh"))
def test_reservation_is_atomic_under_concurrency(app_db, attempt):
    # cap 10, 8 threads each reserving 2 -> exactly 5 succeed, 3 SpendCapReached, usage == 10
def test_provider_request_transitions_enforced(...): ...             # succeeded->sent raises InvalidStateTransition
def test_unresolved_requests_listed_for_recovery(...): ...           # sent and outcome_unknown rows returned for an attempt
def test_tool_install_activation_switches_exactly_one(...): ...
def test_source_credential_upsert_one_per_platform(...): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_provider_requests.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** the four repository modules as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_provider_requests.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/db/repositories tests/engine/test_provider_requests.py
git commit -m "feat(engine): add provider request ledger with atomic spend reservation"
```

---

## Task 9: Preset freezing, batch creation and source seeding

**Files:**
- Create: `engine/frameflow/services/__init__.py`, `services/presets.py`
- Test: `tests/engine/test_preset_freeze.py`

**Interfaces:**
- Consumes: preset/preset-asset/artifact/batch/source/extraction-config/render-spec repositories; `resolve_project_path`; `sha256_file`.
- Produces: `prepare_preset_freeze`, `commit_preset_freeze`, `PreparedFreeze`, `create_batch`, `seed_source_from_batch`, `preset_asset_file(app_data_dir, asset) -> Path` (Shared interfaces).

Freeze runs in two phases so that no file copy or hash happens inside the write transaction (Task 4 rule):

```
prepare_preset_freeze(db, *, preset_id, project, app_data_dir) -> PreparedFreeze      # no write transaction held
  with db.read() as conn: preset = get_preset(...) or NotFound; assets = referenced PresetAssets
  refs = ordered unique ids from render_spec_defaults.subtitle_style.font_artifact_id and watermarks[*].image_artifact_id
  for asset_id in refs:
      unknown id -> ValidationFailed(field "render_spec_defaults", "unknown preset asset")
      src = preset_asset_file(app_data_dir, asset); sha256_file(src) != asset.sha256 -> PresetAssetCorrupt
      new_id = new_id(); dest = resolve_project_path(project.root_path, f"assets/{new_id}{suffix}")
      copy src -> dest via O_CREAT|O_EXCL temp + fsync + rename; sha256_file(dest) != asset.sha256 -> unlink, PresetAssetCorrupt
  return PreparedFreeze(preset_id, preset_revision, frozen: Preset (ids remapped), artifacts: list[Artifact], files: list[Path])
  on any exception: unlink every file copied so far, re-raise

PreparedFreeze is a context manager that owns the copied files from preparation until commit:
  with prepare_preset_freeze(...) as prepared:          # files copied here
      with db.transaction() as tx: create_batch(tx, ..., prepared=prepared)
  __exit__: if not prepared.committed -> unlink every file in prepared.files (covers revision conflict, insert failure,
            DatabaseBusy while acquiring the transaction, and any rollback)

commit_preset_freeze(tx, prepared) -> Preset                                             # inside the write transaction
  tx.after_commit(prepared.mark_committed)                                               # registered FIRST, before any check
  current revision != prepared.preset_revision -> RevisionConflict (caller re-prepares)
  insert_artifact for each prepared artifact (kind "font" | "watermark", source_video_id=None, producer_step="preset_freeze",
                  producer_config_hash=sha256_json({"preset_id","preset_revision","preset_asset_id"}))
  return prepared.frozen
```

`create_batch(tx, *, project, input_count, prepared: PreparedFreeze | None)` stores `preset_id`, `preset_revision`, `applied_preset` (or all three `None`), `status="created"`, `revision=1`. `seed_source_from_batch(tx, *, source, batch)` (no-op when `applied_preset is None`) writes `ExtractionConfig(revision=1, source_hash=source.source_hash, …extraction_defaults)`, `RenderSpec(revision=source.editor_revision, value=render_spec_defaults)`, and `localization_settings = LocalizationSettings(voice, translation_profile, fitting)`, `preset_id`, `preset_revision` on the source.

- [ ] **Step 1: Write the failing tests**

```python
def test_preset_frozen_into_batch_unchanged_by_later_edit_and_delete(app_db, project, make_preset, app_data_dir):
    p = make_preset(name="Douyin 9:16")
    with prepare_preset_freeze(app_db, preset_id=p.id, project=project, app_data_dir=app_data_dir) as prepared:
        with app_db.transaction() as tx: batch = create_batch(tx, project=project, input_count=1, prepared=prepared)
    with app_db.transaction() as tx: update_preset(tx, p.id, expected_revision=1, value=<max_speed 1.5>)
    with app_db.transaction() as tx: delete_preset(tx, p.id)
    b = get_batch(app_db.connection(), batch.id)
    assert b.applied_preset.fitting.max_speed == 1.2 and b.preset_revision == 1 and b.applied_preset.name == "Douyin 9:16"
def test_source_seeded_from_applied_preset_not_live_preset(...): ...
    # edit preset after batch creation, then seed source -> ExtractionConfig/RenderSpec/localization_settings equal the frozen values
def test_preset_image_assets_copied_into_second_project_with_remapped_ids(app_db, make_project, make_preset, make_preset_asset, app_data_dir):
    asset = make_preset_asset(kind="watermark", content=PNG_BYTES, ext=".png"); p = make_preset(watermark_asset_id=asset.id)
    a, b = make_project(), make_project()
    frozen = {}
    for x in (a, b):
        with prepare_preset_freeze(app_db, preset_id=p.id, project=x, app_data_dir=app_data_dir) as prepared:  # no write tx open here
            with app_db.transaction() as tx: frozen[x.id] = create_batch(tx, project=x, input_count=1, prepared=prepared).applied_preset
    frozen_a, frozen_b = frozen[a.id], frozen[b.id]
    ida = frozen_a.render_spec_defaults.watermarks[0].image_artifact_id
    idb = frozen_b.render_spec_defaults.watermarks[0].image_artifact_id
    assert len({asset.id, ida, idb}) == 3
    art_a = get_artifact_for_project(conn, ida, a.id); art_b = get_artifact_for_project(conn, idb, b.id)
    assert art_a.sha256 == art_b.sha256 == asset.sha256 and art_a.kind == "watermark" and art_a.source_video_id is None
    assert (Path(a.root_path) / art_a.path).read_bytes() == PNG_BYTES
def test_corrupt_preset_asset_aborts_batch_and_leaves_no_files(...): ...
    # overwrite asset file bytes -> PresetAssetCorrupt; no batches row; P/assets is empty
def test_batch_without_preset_has_null_applied_preset(...): ...   # create_batch(tx, ..., prepared=None)
def test_freeze_refuses_symlinked_assets_dir(...): ...           # project assets/ symlinked outside root -> PathOutsideProject, nothing written outside
def test_freeze_rolled_back_transaction_removes_copied_files(...): ...  # exception after commit_preset_freeze inside tx -> P/assets empty, no artifact rows
def test_freeze_files_removed_on_revision_conflict_insert_failure_and_busy(...): ...  # parametrized: preset edited after prepare (RevisionConflict); duplicate artifact path (IntegrityError); lock held so transaction() raises DatabaseBusy -> P/assets empty each time
def test_prepare_preset_freeze_runs_without_write_transaction(...): ...  # another connection can BEGIN IMMEDIATE while prepare runs (spy on Database.transaction not called)
def test_same_asset_referenced_twice_is_copied_once(...): ...   # font + watermark same id is invalid kind; use two watermarks with same image -> 1 artifact
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_preset_freeze.py -v`
Expected: FAIL — `ModuleNotFoundError: frameflow.services`.

- [ ] **Step 3: Implement** `services/presets.py`. `preset_asset_file(app_data_dir, asset) = app_data_dir / normalize_rel_path(asset.rel_path)` where `rel_path` is `presets/<owner_preset_id>/assets/<asset_id><ext>` at creation time.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_preset_freeze.py -v && make engine-lint engine-typecheck`
Expected: all passed; ruff and mypy clean.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services tests/engine/test_preset_freeze.py
git commit -m "feat(engine): freeze presets into batches with project-owned asset copies"
```

---

## Task 10: Sidecar settings, redaction, error envelope, security middleware and process entry

**Files:**
- Create: `config.py`, `logging/__init__.py`, `logging/redaction.py`, `security/session.py`, `api/__init__.py`, `api/app.py`, `api/context.py`, `api/errors.py`, `api/middleware.py`, `api/version.py`, `api/schemas/__init__.py`, `api/schemas/common.py`, `sidecar.py`
- Modify: `tests/engine/conftest.py` (fixtures `api_token`, `sidecar_settings`, `app_context`, `app`, `api_client`, `unauthenticated_client`; test-only `probe_router` with `GET /_probe/ok`, `POST /_probe/echo` (body `{name: str}`), `GET /_probe/boom` (raises `RuntimeError("secret-xyz")`), mounted only by the `app` fixture)
- Test: `tests/engine/test_redaction.py`, `tests/engine/test_api_security.py`, `tests/engine/test_config.py`

**Interfaces:**
- Consumes: `Database`, `migrate`, `EventPublisher`, `Clock`, `ErrorCode`.
- Produces: `SidecarSettings`, `create_app`, `AppContext`, `ErrorEnvelope`, `ERROR_RESPONSES`, `ApiModel`, middleware classes, `API_VERSION = 1`, readiness handshake, `redact`/`register_secret`.

Decisions:
- Env contract (Rust → sidecar): `FRAMEFLOW_API_TOKEN` (required, ≥ 32 chars; popped from `os.environ` immediately), `FRAMEFLOW_APP_DATA` (required, absolute), `FRAMEFLOW_ALLOWED_ORIGINS` (comma-separated exact origins; default `tauri://localhost,http://tauri.localhost,https://tauri.localhost`), `FRAMEFLOW_FFMPEG_DIR` (optional), `FRAMEFLOW_SIDECAR_PORT` (optional, default 0, used by tests), `FRAMEFLOW_LOG_LEVEL` (default `INFO`). The host is not configurable: always `127.0.0.1`.
- Startup preflight runs in `sidecar.main()` before Uvicorn starts, so failures map to exact exit codes instead of Uvicorn's own lifespan-failure path: settings (`CONFIG_INVALID`), `migrate()` (`SCHEMA_TOO_NEW`), socket bind (`SIDECAR_BIND_FAILED`). The lifespan then only runs `STARTUP_HOOKS` and binds the publisher loop.
- Readiness handshake: after lifespan startup, print exactly one stdout line `FRAMEFLOW_READY {"port":<int>,"pid":<int>,"api_version":1,"schema_version":<SCHEMA_VERSION>}` and flush. Startup failure prints `FRAMEFLOW_ERROR {"code":"<ErrorCode>","message":"<safe>"}` to stdout and exits: code 3 `SIDECAR_BIND_FAILED`, code 4 `SCHEMA_TOO_NEW`, code 5 `CONFIG_INVALID`. Nothing else is written to stdout; logs go to stderr and `<app-data>/logs/sidecar.log` (rotating 5 × 5 MB).
- Stdin watchdog: a daemon thread blocks on `sys.stdin.buffer.read()`; on EOF it triggers graceful uvicorn shutdown (`server.should_exit = True`), with a hard `os._exit(0)` after 10 s.
- ASGI layering. `create_app` returns the FastAPI app; Starlette's `ServerErrorMiddleware` is always outermost, so M1 never relies on it for responses. Order of user middleware, outermost first:
  1. `RequestIdMiddleware` — sets `X-Request-ID` (new UUID4) in a contextvar for the whole request, adds the header to every response it sends.
  2. `OriginGuardMiddleware` — HTTP only: `Origin` present and not allow-listed → direct 403 `ORIGIN_NOT_ALLOWED` envelope; `scope["client"][0]` not in `{"127.0.0.1", "::1"}` → direct 403 envelope; requests without Origin pass.
  3. Starlette `CORSMiddleware(allow_origins=<exact list>, allow_methods=["GET","POST","PUT","DELETE"], allow_headers=["Authorization","Content-Type","X-FrameFlow-Project"], expose_headers=["X-Request-ID"], allow_credentials=False)`.
  4. `TokenAuthMiddleware` — HTTP only; `hmac.compare_digest` on `Authorization: Bearer <token>`; missing/invalid → direct 401 `UNAUTHORIZED` envelope; preflight `OPTIONS` never reaches it (CORS answers); exempt only paths in `TokenAuthMiddleware.ticket_paths` (empty unless Task 18 runs).
  5. `ErrorBoundaryMiddleware` (innermost) — catches any exception escaping the router and its handlers, logs it (redacted) under the request ID, and sends a 500 `INTERNAL_ERROR` envelope itself, so layers 1–4 still add `X-Request-ID` and CORS headers. If the response already started, it re-raises.
  All are pure ASGI classes; envelopes built by middleware use the same `ErrorEnvelope` model and the contextvar request ID. WebSocket scopes pass through and are authenticated in the endpoint (Task 12).
- Error handling: `FrameFlowError` → its status and envelope; `RequestValidationError` → 422 `VALIDATION_FAILED` with `field_errors` keyed by dotted location (`"body.name"`, `"header.x-frameflow-project"`); unhandled exceptions → 500 `INTERNAL_ERROR`, message `"Unexpected error"` (via `ErrorBoundaryMiddleware`). `diagnostic_id` always equals the request's `X-Request-ID`; the full exception (redacted) is logged with it. Envelope fields: `code`, `message`, `retryable`, `field_errors` (`{}` when none), `diagnostic_id`, `details` (`null` unless set).
- Redaction (`redact(text) -> str`): registered secret literals → `[REDACTED]`; `Authorization: <anything>` and `Bearer <token>` → `Bearer [REDACTED]`; `Cookie:`/`Set-Cookie:` header values; JSON/query keys matching `(?i)(api[_-]?key|token|ticket|secret|password|cookie|signature|sig|x-amz-[a-z-]+)` values; the query string of any `http(s)://` URL → `?[REDACTED]`. `RedactingFilter` applies it to `record.msg % args` and exception text.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_api_security.py   (all requests go to the test-only /_probe routes)
def test_missing_token_returns_401_envelope(unauthenticated_client):
    r = unauthenticated_client.get("/_probe/ok")
    assert r.status_code == 401
    body = r.json()
    assert body["code"] == "UNAUTHORIZED" and body["retryable"] is False and body["field_errors"] == {}
    assert body["diagnostic_id"] == r.headers["X-Request-ID"]
def test_wrong_token_returns_401(unauthenticated_client): ...         # "Bearer " + "x"*43
def test_disallowed_origin_rejected_even_with_token(api_client):
    r = api_client.get("/_probe/ok", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "ORIGIN_NOT_ALLOWED"
def test_non_loopback_peer_rejected(app, api_token): ...              # TestClient(app, client=("192.168.1.5", 50000)) -> 403
def test_allowed_origin_gets_cors_headers(api_client):
    r = api_client.get("/_probe/ok", headers={"Origin": "tauri://localhost"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "tauri://localhost"
def test_preflight_from_allowed_origin_needs_no_token(unauthenticated_client): ...  # OPTIONS /_probe/echo, Access-Control-Request-Method: POST -> 200
def test_no_wildcard_cors(api_client): ...                              # Origin http://localhost:5173 (not configured) -> 403
def test_validation_error_envelope_has_field_errors(api_client): ...    # POST /_probe/echo {} -> 422 VALIDATION_FAILED, "body.name" in field_errors
def test_unhandled_exception_returns_500_envelope_with_cors_and_request_id(api_client):
    r = api_client.get("/_probe/boom", headers={"Origin": "tauri://localhost"})
    assert r.status_code == 500 and r.json()["code"] == "INTERNAL_ERROR" and "secret-xyz" not in r.text
    assert r.json()["diagnostic_id"] == r.headers["X-Request-ID"]
    assert r.headers["access-control-allow-origin"] == "tauri://localhost"
```

```python
# tests/engine/test_config.py
def test_settings_reject_short_token_and_relative_app_data(monkeypatch): ...   # ConfigInvalid, code CONFIG_INVALID
def test_from_env_pops_token_and_children_do_not_inherit_it(monkeypatch, app_data_dir):
    monkeypatch.setenv("FRAMEFLOW_API_TOKEN", "t" * 43); monkeypatch.setenv("FRAMEFLOW_APP_DATA", str(app_data_dir))
    s = SidecarSettings.from_env()
    assert s.api_token == "t" * 43 and "FRAMEFLOW_API_TOKEN" not in os.environ
    out = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('FRAMEFLOW_API_TOKEN'))"],
                         capture_output=True, text=True).stdout.strip()
    assert out == "None"
```

```python
# tests/engine/test_redaction.py
def test_redacts_registered_secret_bearer_cookie_and_signed_url_query(): ...
    # register_secret("tok_abc..."); redact("Authorization: Bearer tok_abc...") == "Authorization: Bearer [REDACTED]"
    # redact("GET https://cdn.example/v.mp4?sign=abc&e=1") == "GET https://cdn.example/v.mp4?[REDACTED]"
    # redact('{"api_key": "sk-123"}') does not contain "sk-123"; redact("Cookie: SESSDATA=abc") does not contain "abc"
def test_logging_filter_redacts_args_and_exceptions(caplog): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_redaction.py tests/engine/test_api_security.py tests/engine/test_config.py -v`
Expected: FAIL — import errors.

- [ ] **Step 3: Implement** the modules. `sidecar.main()`: `SidecarSettings.from_env()` (`ConfigInvalid` → exit 5) → `configure_logging` → `register_secret(token)` → `migrate(Database(settings.db_path))` (`SchemaTooNew` → exit 4) → `bind_loopback_socket(port) -> socket.socket` (`SO_REUSEADDR` off; `OSError` → exit 3) → `create_app(settings)` → `uvicorn.Server(Config(app, log_config=None, lifespan="on", ws="websockets"))` → `server.run(sockets=[sock])`. The ready line is printed from the lifespan after startup hooks, using the socket's bound port. Lifespan startup runs `STARTUP_HOOKS` in order (M1 registers only `run_migrations`, idempotent, so `TestClient` apps are migrated too); later milestones append non-destructive service/handler registration and baseline setup. M5 appends acquire_worker_and_recover_hook, which runs M2 RECOVERY_HOOKS (credential scrub, interrupted recovery) and artifact reconciliation only after worker-lock ownership; a second process never performs them. `create_app` also binds `publisher.bind_loop(asyncio.get_running_loop())` in the lifespan.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_redaction.py tests/engine/test_api_security.py tests/engine/test_config.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine
git commit -m "feat(api): add authenticated loopback sidecar with error envelope and redaction"
```

---

## Task 11: Health, capabilities, shutdown and doctor

**Files:**
- Create: `api/capabilities.py`, `api/routes/__init__.py`, `api/routes/system.py`
- Modify: `engine/frameflow/__main__.py` (`doctor`)
- Test: `tests/engine/test_api_system.py`, `tests/engine/test_sidecar_process.py` (needs `/health`, so it lives here)

**Interfaces:**
- Consumes: `AppContext`, `tool_installs.get_active_tool_install`.
- Produces: `GET /health` → `HealthResponse`, `GET /capabilities` → `CapabilitiesResponse`, `POST /shutdown` → 202; `CapabilityProbes` with `register_backend_probe(area: Literal["ocr","asr","separation"], probe: Callable[[], BackendAvailability])` and `set_selected_encoder_probe(probe: Callable[[], str | None])` for later milestones; `python -m frameflow doctor` prints capabilities JSON.

Decisions:
- `HealthResponse`: `app_version`, `api_version`, `pid`, `schema_version`, `ffmpeg_version: str | None`, `ytdlp_version: str | None` (active `tool_installs` row for `yt-dlp`, else `None`), `ocr`, `asr`, `separation: BackendAvailability(status: "available"|"unavailable"|"unverified", backend: str | None, detail: str | None)`, `selected_encoder: str | None`, `probes_complete: bool = False` (M8 sets true only after cached capability/integrity probes complete; readiness alone does not imply probes complete). Without registered probes these are `unavailable` with `detail="not installed"` and `selected_encoder=None` — health never claims an unprobed capability.
- `CapabilitiesResponse`: `platform` (`darwin`/`windows`/`linux`), `architecture` (`arm64`/`x86_64`), `cpu_count`, `ram_bytes` (psutil), `cuda`, `metal`, `videotoolbox: ProbeResult(status: "available"|"unavailable"|"unverified", detail: str | None)`, `models: list[ModelState]` (empty in M1). M1 probes: `cuda` = `nvidia-smi --query-gpu=name --format=csv,noheader` (timeout 5 s) → available/unavailable; `metal` = `unverified` on darwin-arm64 else `unavailable`; `videotoolbox` = `unverified` if `ffmpeg -hide_banner -encoders` lists `h264_videotoolbox`, else `unavailable`. A real encode probe belongs to the render milestone.
- FFmpeg resolution: `FRAMEFLOW_FFMPEG_DIR/ffmpeg[.exe]` else `shutil.which("ffmpeg")`; version = first line of `ffmpeg -version` (argv, `shell=False`, timeout 5 s). Probe results are computed once at lifespan startup in a background thread and cached; probes must be registered before the app starts (later milestones register them from `STARTUP_HOOKS`, which run before the probe thread starts); `/health` returns the cached value (or `unverified` while still probing) so it answers in < 100 ms.
- `POST /shutdown` returns 202 `{"status": "shutting_down"}` and sets `server.should_exit` after the response.

- [ ] **Step 1: Write the failing tests**

```python
def test_health_reports_versions_and_unavailable_backends(api_client):
    b = api_client.get("/health").json()
    assert b["api_version"] == 1 and b["schema_version"] == SCHEMA_VERSION and b["pid"] == os.getpid()
    assert b["asr"]["status"] == "unavailable" and b["selected_encoder"] is None
def test_health_uses_registered_probe(app_context, sidecar_settings, probe_router): ...  # app_context.probes.register_backend_probe("asr", ...) BEFORE create_app + TestClient lifespan -> status available, backend "faster-whisper"
def test_health_reports_active_ytdlp_version(app_db, api_client): ...
def test_health_without_ffmpeg_reports_none(api_client, monkeypatch): ...  # PATH without ffmpeg -> ffmpeg_version None, still 200
def test_capabilities_shape(api_client): ...                    # platform/architecture enums, cpu_count >= 1, ram_bytes > 0, models == []
def test_shutdown_requires_token(unauthenticated_client): ...   # 401
def test_doctor_prints_capabilities_json(): ...                 # subprocess `python -m frameflow doctor` -> exit 0, json.loads(stdout)["platform"]
```

```python
# tests/engine/test_sidecar_process.py   (spawns `python -m frameflow.sidecar` with env; reads stdout)
def test_sidecar_prints_ready_line_and_serves_health_on_loopback(spawn_sidecar):
    proc, ready = spawn_sidecar()
    assert ready["api_version"] == 1 and ready["schema_version"] == SCHEMA_VERSION and ready["pid"] == proc.pid
    r = httpx.get(f"http://127.0.0.1:{ready['port']}/health", headers=auth)
    assert r.status_code == 200
    assert all(c.laddr.ip == "127.0.0.1" for c in psutil.Process(proc.pid).net_connections() if c.status == "LISTEN")
def test_token_absent_from_logs_and_argv(spawn_sidecar, app_data_dir):
    # call /health with a WRONG token and with the right token; then read <app-data>/logs/sidecar.log
    # assert token not in log text; assert token not in " ".join(psutil.Process(pid).cmdline())
def test_sidecar_exits_when_stdin_closes(spawn_sidecar):
    proc, _ = spawn_sidecar(); proc.stdin.close(); assert proc.wait(timeout=12) == 0
def test_busy_port_exits_with_bind_failed(spawn_sidecar):
    with socket.socket() as s: s.bind(("127.0.0.1", 0)); s.listen(); port = s.getsockname()[1]
        proc, line = spawn_sidecar(env={"FRAMEFLOW_SIDECAR_PORT": str(port)}, expect_ready=False)
        assert proc.wait(timeout=10) == 3 and line.startswith("FRAMEFLOW_ERROR ") and '"SIDECAR_BIND_FAILED"' in line
def test_newer_schema_exits_with_code_4(spawn_sidecar, app_data_dir): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_system.py tests/engine/test_sidecar_process.py -v`
Expected: FAIL — 404 on `/health` or import errors.

- [ ] **Step 3: Implement** as specified; `api/routes/__init__.py` holds `ROUTERS` and `register_routers(app)` (Task 13 fills the list; here it has `system.router`).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_system.py tests/engine/test_sidecar_process.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine/test_api_system.py tests/engine/test_sidecar_process.py
git commit -m "feat(api): add health, capabilities, shutdown and doctor"
```

---

## Task 12: WebSocket /events with first-message authentication

**Files:**
- Create: `api/routes/events.py`
- Test: `tests/engine/test_api_events.py`

**Interfaces:**
- Consumes: `EventPublisher.subscribe`, settings token and origins.
- Produces: WebSocket protocol (Shared interfaces → Events).

Protocol: accept only if `Origin` is absent or allow-listed (else close `4403` before accept). After accept, wait ≤ 5 s for the first text frame; it must be JSON `{"token": "<token>"}` matching by `hmac.compare_digest` — otherwise close `4401` (bad token or malformed) or `4408` (deadline). On success send `{"type":"authenticated","sequence":<last published sequence>}`, then for every published event send `{"type":"job_event","event":<JobEvent JSON>}`. If the subscription overflows, close `4409` (client reconnects and refetches). No event is sent before `authenticated`.

- [ ] **Step 1: Write the failing tests**

```python
def test_events_require_token_first(api_client, api_token, publisher):
    with api_client.websocket_connect("/events") as ws:
        ws.send_json({"token": api_token})
        assert ws.receive_json()["type"] == "authenticated"
        publish_via_transaction(...)               # commit a job transition
        msg = ws.receive_json()
        assert msg["type"] == "job_event" and msg["event"]["job_revision"] == 2 and msg["event"]["project_id"]
def test_events_wrong_token_closes_4401(api_client): ...       # WebSocketDisconnect.code == 4401
def test_events_non_json_first_message_closes_4401(api_client): ...
def test_events_auth_deadline_closes_4408(api_client, monkeypatch): ...  # monkeypatch AUTH_DEADLINE_S = 0.2; send nothing
def test_events_bad_origin_closes_4403(api_client): ...        # headers={"Origin": "https://evil.example"}
def test_no_event_delivered_before_authentication(api_client, api_token): ...  # publish before sending token; first frame after auth is "authenticated"; the earlier event is not replayed
def test_rolled_back_transition_never_reaches_socket(api_client, api_token, app_db): ...
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_events.py -v`
Expected: FAIL — 403/404 on websocket connect.

- [ ] **Step 3: Implement** `api/routes/events.py` with `AUTH_DEADLINE_S = 5.0` module constant; subscribe only after successful authentication.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_events.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api/routes/events.py tests/engine/test_api_events.py
git commit -m "feat(api): add authenticated job event WebSocket"
```

---

## Task 13: Router registration pattern, dependencies, projects routes and OpenAPI export

**Files:**
- Create: `api/deps.py`, `api/routes/projects.py`, empty router modules `api/routes/{presets,batches,jobs,sources,editor,localization,render,assets,settings,tools,media}.py`, `api/export_openapi.py`
- Modify: `api/routes/__init__.py`
- Test: `tests/engine/test_api_projects.py`

**Interfaces:**
- Consumes: repositories, `AppContext`.
- Produces: `ContextDep`, `DbDep`, `ClockDep`, `PublisherDep`, `SettingsDep`, `ProjectDep` (`require_project`), `get_job_visible_to_project`; `POST /projects`, `GET /projects`, `GET /projects/{project_id}`; `python -m frameflow.api.export_openapi <out.json>`.

Decisions:
- `require_project`: header `X-FrameFlow-Project` missing or not a UUID → 422 `VALIDATION_FAILED` (`field_errors["header.x-frameflow-project"]`); unknown → 404 `NOT_FOUND`. Entities of another project are reported as 404 `NOT_FOUND` (no existence leak). Jobs with `project_id IS NULL` (`tool_update`, `model_install`) are visible under any project header via `get_job_visible_to_project`.
- `POST /projects` body `ProjectCreate(name: str 1–200 chars, root_path: str)`. `root_path` must be absolute, exist, be a directory, be writable (create and delete `.frameflow-write-probe-<uuid>`), and not be inside `<app-data>`; stored as `Path.resolve()`. Failures → 422 `PROJECT_ROOT_INVALID` with `field_errors["body.root_path"]`. Same resolved root as an existing project → 409 `DUPLICATE_PROJECT_ROOT`. On success creates `sources/ work/ assets/ snapshots/ previews/ outputs/` and returns 201 `Project` with `schema_version = SCHEMA_VERSION`.
- Route handlers are sync `def` (FastAPI runs them in the threadpool); every write uses `with db.transaction() as tx`. Response models are the domain models or `ApiModel` subclasses; every route declares `responses=ERROR_RESPONSES`.
- WebSocket message models are not emitted by FastAPI's OpenAPI generator, so `create_app` overrides `app.openapi` to add `JobEvent`, `EventAuthenticatedMessage`, `JobEventMessage` and `ErrorCode` to `components.schemas` (via `TypeAdapter(...).json_schema(ref_template="#/components/schemas/{model}")`). Later milestones register additional non-HTTP schemas with `register_openapi_schema(model: type[BaseModel]) -> None` in `api/app.py`.
- OpenAPI export writes `apps/desktop/src/lib/api/openapi.json`; `pnpm --filter desktop api:types` runs `uv run python -m frameflow.api.export_openapi src/lib/api/openapi.json && openapi-typescript src/lib/api/openapi.json -o src/lib/api/schema.d.ts`. Both generated files are committed; `make check` regenerates and fails on `git diff --exit-code apps/desktop/src/lib/api`.

- [ ] **Step 1: Write the failing tests**

```python
def test_create_project_creates_layout_and_returns_201(api_client, tmp_path):
    root = tmp_path / "Dự án 1"; root.mkdir()
    r = api_client.post("/projects", json={"name": "Thử", "root_path": str(root)})
    assert r.status_code == 201 and r.json()["root_path"] == str(root.resolve())
    assert all((root / d).is_dir() for d in ["sources", "work", "assets", "snapshots", "previews", "outputs"])
def test_create_project_rejects_relative_missing_file_and_app_data_roots(api_client, app_data_dir, tmp_path): ...  # 422 PROJECT_ROOT_INVALID each
def test_create_project_rejects_duplicate_root(api_client, tmp_path): ...  # 409 DUPLICATE_PROJECT_ROOT
def test_list_and_get_projects(api_client, tmp_path): ...
def test_get_unknown_project_404(api_client): ...
def test_require_project_dependency(app, api_client, project):
    # test-only router mounted in the fixture: GET /_probe/project returns project.id using ProjectDep
    assert api_client.get("/_probe/project").status_code == 422
    assert api_client.get("/_probe/project", headers={"X-FrameFlow-Project": new_id()}).status_code == 404
    assert api_client.get("/_probe/project", headers={"X-FrameFlow-Project": project.id}).json() == {"id": project.id}
def test_all_feature_router_modules_registered(app):
    from frameflow.api.routes import ROUTERS
    assert [r.tags[0] for r in ROUTERS] == ["system","events","projects","presets","batches","jobs","sources","editor","localization","render","media","assets","settings","tools"]
def test_openapi_export_contains_error_envelope(tmp_path): ...  # components.schemas.ErrorCode enum contains "REVISION_CONFLICT"
def test_openapi_export_contains_websocket_message_schemas(tmp_path): ...  # "JobEvent", "JobEventMessage", "EventAuthenticatedMessage" in components.schemas
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_projects.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement** as specified. Each empty module is exactly `router = APIRouter(tags=["<name>"])` plus a module docstring naming the full-plan task that owns it.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_projects.py -v && pnpm --filter desktop api:types && git status --short apps/desktop/src/lib/api`
Expected: all passed; `openapi.json` and `schema.d.ts` created.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api tests/engine/test_api_projects.py apps/desktop/src/lib/api/openapi.json apps/desktop/src/lib/api/schema.d.ts apps/desktop/package.json
git commit -m "feat(api): add router registration pattern, project routes and OpenAPI export"
```

---

## Task 14: POST /media-access (sidecar side)

**Files:**
- Modify: `api/routes/media.py`
- Test: `tests/engine/test_api_media_access.py`

**Interfaces:**
- Consumes: `ProjectDep`, `get_artifact_for_project`, `resolve_existing_project_file`, `sha256_file`.
- Produces: `POST /media-access` with `MediaAccessRequest(artifact_id: UUIDStr)` → `MediaAccessResponse(artifact_id, transport: Literal["asset","stream"], file_path: str | None, project_root: str | None, url: str | None, sha256: Sha256Hex, expires_at: UtcTimestamp | None)`.

Decisions:
- Caller is the Rust command `request_media_url` (Task 16), which holds the token. With `transport="asset"`, the sidecar returns the canonical absolute `file_path` and canonical `project_root`; Rust re-validates and grants; the UI builds the URL with `convertFileSrc(file_path)`. `url`/`expires_at` are used only by the Task 18 fallback.
- Errors: artifact of another project or unknown → 404 `NOT_FOUND`; row `status="stale"` or file missing → 404 `ARTIFACT_MISSING`; resolved path outside the project root (symlink) → 403 `PATH_OUTSIDE_PROJECT`. The sidecar does not hash the file on every call (it returns the stored `sha256`); size mismatch → 404 `ARTIFACT_MISSING`.

- [ ] **Step 1: Write the failing tests**

```python
def test_media_access_returns_canonical_file_inside_project(api_client, project, make_artifact):
    art = make_artifact(kind="proxy", rel_path="sources/s1/proxy.mp4", content=b"\x00" * 16)
    r = api_client.post("/media-access", json={"artifact_id": art.id}, headers={"X-FrameFlow-Project": project.id})
    b = r.json()
    assert r.status_code == 200 and b["transport"] == "asset" and b["sha256"] == art.sha256
    assert Path(b["file_path"]) == (Path(project.root_path) / "sources/s1/proxy.mp4").resolve()
def test_media_access_cross_project_artifact_is_404(api_client, make_project, make_artifact): ...
def test_media_access_rejects_symlink_escape(api_client, project, tmp_path, make_artifact_row): ...  # 403 PATH_OUTSIDE_PROJECT (skip if symlink not permitted)
def test_media_access_missing_file_is_artifact_missing(api_client, project, make_artifact): ...      # unlink -> 404 ARTIFACT_MISSING
def test_media_access_requires_project_header(api_client, make_artifact): ...                       # 422
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_api_media_access.py -v`
Expected: FAIL — 404/405 on `/media-access`.

- [ ] **Step 3: Implement** the handler in `api/routes/media.py`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_api_media_access.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api/routes/media.py tests/engine/test_api_media_access.py
git commit -m "feat(api): add per-artifact media access resolution"
```

---

## Task 15: Rust sidecar manager — launch, readiness, stderr, termination

**Files:**
- Create: `apps/desktop/src-tauri/src/sidecar.rs`, `src/process_tree.rs`, `tests/sidecar_lifecycle.rs`, `tests/fixtures/sidecars/stubborn_sidecar.py`, `tests/fixtures/sidecars/crashing_sidecar.py`
- Modify: `src-tauri/src/lib.rs` (manage `SidecarManager`, start on setup, shutdown on `RunEvent::ExitRequested`/`Exit`)

**Interfaces:**
- Consumes: sidecar env contract and readiness handshake (Task 10), `GET /health`, `POST /shutdown`.
- Produces (Rust): `SidecarManager::new(config: SidecarConfig) -> Self`, `async fn start(&self) -> SidecarState`, `async fn shutdown(&self)`, `fn state(&self) -> SidecarState`, `fn connection(&self) -> Option<SidecarConnection>`, `fn parse_ready_line(line: &str) -> Result<ReadyInfo, ReadyLineError>`; enum `SidecarState { Starting, Ready { port: u16 }, Unavailable { reason: String, exit_code: Option<i32>, stderr_tail: Vec<String> }, Incompatible { expected_api_version: u32, actual_api_version: u32 }, ShuttingDown }` serialized `#[serde(tag = "state", rename_all = "snake_case")]`; Tauri event `sidecar://state`; `const EXPECTED_API_VERSION: u32 = 1`.

Decisions:
- Command: debug builds use `FRAMEFLOW_SIDECAR_CMD` (JSON argv array) when set; release builds use the bundled sidecar path (Task 12 of the full plan fills `SidecarConfig::bundled()`; M1 returns an error state `Unavailable { reason: "sidecar not bundled" }` when neither exists).
- Token: 32 bytes from `getrandom`, base64url without padding (43 chars); passed only via `env("FRAMEFLOW_API_TOKEN", …)`; also `FRAMEFLOW_APP_DATA` (`app.path().app_data_dir()`), `FRAMEFLOW_ALLOWED_ORIGINS` (`tauri://localhost,http://tauri.localhost,https://tauri.localhost` plus `http://localhost:1420` in debug builds). `env_remove` for `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` is not done (providers may need them); the reqwest client uses `.no_proxy()`.
- Spawn: `stdin(Stdio::piped())` kept open for the child's lifetime (closing it is the orphan signal), stdout and stderr piped. Unix: `process_group(0)`; Windows: assign the child to a Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`.
- Readiness: read stdout lines until `FRAMEFLOW_READY {json}` (30 s deadline) or `FRAMEFLOW_ERROR {json}`; then poll `GET /health` with the token every 200 ms until 200 (30 s total deadline from spawn). `api_version != EXPECTED_API_VERSION` → `Incompatible`. Early exit before ready → retry spawn once, then `Unavailable`.
- Stderr: a task keeps the last 200 lines in memory (ring buffer) for `Unavailable.stderr_tail` and appends to `<app-data>/logs/sidecar-stderr.log`.
- Crash after ready: watcher task sets `Unavailable { exit_code }` and emits the state event; no automatic restart (UI calls `restart_sidecar`).
- Shutdown: state `ShuttingDown`; `POST /shutdown` (2 s request timeout); close stdin; wait up to 5 s; then kill the process tree (Unix `killpg(SIGKILL)`, Windows `TerminateJobObject`). `Drop for SidecarManager` performs the forced kill synchronously if the child is still alive.

- [ ] **Step 1: Write the failing tests**

```rust
// src/sidecar.rs  #[cfg(test)]
#[test] fn parses_ready_line() {
    let r = parse_ready_line(r#"FRAMEFLOW_READY {"port":51234,"pid":42,"api_version":1,"schema_version":3}"#).unwrap();
    assert_eq!((r.port, r.pid, r.api_version, r.schema_version), (51234, 42, 1, 3));
}
#[test] fn rejects_malformed_ready_line() { assert!(parse_ready_line("FRAMEFLOW_READY {}").is_err()); assert!(parse_ready_line("hello").is_err()); }
#[test] fn generated_token_is_43_url_safe_chars_and_unique() { ... }

// tests/sidecar_lifecycle.rs  (uses FRAMEFLOW_SIDECAR_CMD from the Makefile; fake sidecars via `uv run python tests/fixtures/sidecars/<name>.py`)
#[tokio::test] async fn launches_real_sidecar_and_reaches_ready() { /* state == Ready; GET /health with token == 200 */ }
#[tokio::test] async fn token_not_in_child_argv() { /* unix: `ps -o args= -p <pid>` lacks token; skip on windows */ }
#[tokio::test] async fn graceful_shutdown_stops_child() { /* after shutdown(): child pid not alive within 6 s */ }
#[tokio::test] async fn forced_kill_when_graceful_shutdown_ignored() { /* stubborn_sidecar ignores /shutdown and stdin EOF; shutdown() returns < 8 s and pid is gone */ }
#[tokio::test] async fn crash_after_ready_reports_unavailable_with_stderr_tail() { /* crashing_sidecar exits 7 after 1 s writing "boom" to stderr -> Unavailable{exit_code:Some(7)}, tail contains "boom" */ }
#[tokio::test] async fn busy_port_retries_once_then_unavailable() { /* FRAMEFLOW_SIDECAR_PORT=<held port> -> two spawns, Unavailable, reason contains SIDECAR_BIND_FAILED */ }
#[tokio::test] async fn api_version_mismatch_is_incompatible() { /* stubborn_sidecar --api-version 99 -> Incompatible{expected:1, actual:99} */ }
#[tokio::test] async fn drop_kills_child() { /* drop manager -> pid gone */ }
```

The fake sidecars (Python stdlib only): print a valid ready line, serve `GET /health` returning `{"api_version": N, ...}` on 127.0.0.1 via `http.server`, and either ignore SIGTERM/stdin EOF (`stubborn`) or exit with code 7 after writing `boom` to stderr (`crashing`).

- [ ] **Step 2: Run to verify failure**

Run: `make rust-test`
Expected: FAIL — `unresolved import crate::sidecar`.

- [ ] **Step 3: Implement** `sidecar.rs`, `process_tree.rs` and the `lib.rs` wiring as specified.

- [ ] **Step 4: Run to verify pass**

Run: `make rust-test`
Expected: all tests passed (`token_not_in_child_argv` ignored on Windows).

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src-tauri tests/fixtures/sidecars
git commit -m "feat(desktop): launch, monitor and terminate the engine sidecar"
```

---

## Task 16: Rust per-file asset scope and Tauri commands

**Files:**
- Create: `apps/desktop/src-tauri/src/media_scope.rs`, `src/commands.rs`
- Modify: `src-tauri/src/lib.rs` (register commands), `capabilities/default.json` (allow `get_sidecar_connection`, `request_media_url`, `restart_sidecar`)

**Interfaces:**
- Consumes: `SidecarManager::connection`, `POST /media-access`.
- Produces: `fn validate_grant(project_root: &Path, file_path: &Path) -> Result<PathBuf, ScopeError>`; `fn grant_file(scope: &tauri::scope::fs::Scope, project_root: &Path, file_path: &Path) -> Result<PathBuf, ScopeError>`; Tauri commands `get_sidecar_connection() -> Result<SidecarConnection, String>` (`{ base_url, ws_url, token, state }`), `request_media_url(project_id: String, artifact_id: String) -> Result<MediaGrant, String>` (`{ artifact_id, file_path, sha256 }`), `restart_sidecar() -> Result<SidecarState, String>`.

Decisions: `validate_grant` canonicalizes both paths (`std::fs::canonicalize`; on Windows strip the `\\?\` prefix with `dunce`-equivalent logic before comparing), requires `file.starts_with(root)` and `metadata.is_file()`. `grant_file` calls `scope.allow_file(&canonical)` only; never `allow_directory`. `request_media_url` POSTs `/media-access` with `Authorization` and `X-FrameFlow-Project`, validates and grants, and returns the canonical path; the UI converts it with `convertFileSrc`.

- [ ] **Step 1: Write the failing tests**

```rust
#[test] fn grants_exact_file_only() {
    // tempdir root with a.mp4 and b.mp4; build a Scope from an empty config (tauri::test::mock_app().asset_protocol_scope());
    // grant_file(a) -> Ok; scope.is_allowed(a) && !scope.is_allowed(b) && !scope.is_allowed(root)
}
#[test] fn rejects_symlink_escape() { /* root/link.mp4 -> ../outside.mp4 => Err(ScopeError::OutsideRoot); skip if symlink creation fails */ }
#[test] fn rejects_directory() { /* root/sources => Err(ScopeError::NotAFile) */ }
#[test] fn rejects_path_outside_root() { /* other tempdir file => Err(OutsideRoot) */ }
#[test] fn rejects_missing_file() { /* Err(ScopeError::Missing) */ }
```

- [ ] **Step 2: Run to verify failure**

Run: `cd apps/desktop/src-tauri && cargo test media_scope`
Expected: FAIL — unresolved module.

- [ ] **Step 3: Implement** `media_scope.rs` and `commands.rs`.

- [ ] **Step 4: Run to verify pass**

Run: `cd apps/desktop/src-tauri && cargo test media_scope && cargo clippy -- -D warnings`
Expected: 5 passed; clippy clean.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src-tauri
git commit -m "feat(desktop): grant asset-protocol access one file at a time"
```

---

## Task 17: TypeScript API client, events socket and media helper

**Files:**
- Create: `apps/desktop/src/lib/sidecar.ts`, `src/lib/api/client.ts`, `src/lib/api/errors.ts`, `src/lib/api/events.ts`, `src/lib/api/media.ts`
- Test: `tests/ui/lib/api/client.test.ts`, `tests/ui/lib/api/events.test.ts`

**Interfaces:**
- Consumes: Tauri commands (Task 16), generated `schema.d.ts` (Task 13), WebSocket protocol (Task 12).
- Produces: TS conventions listed in Shared interfaces.

- [ ] **Step 1: Write the failing tests**

```ts
// tests/ui/lib/api/client.test.ts
it("sends bearer token and project header", async () => {
  const fetchImpl = vi.fn().mockResolvedValue(new Response("{}", { status: 200, headers: { "content-type": "application/json" } }));
  const api = new ApiClient(conn, { fetchImpl });
  await api.get("/jobs/abc", { projectId: "p1" });
  const [url, init] = fetchImpl.mock.calls[0];
  expect(url).toBe("http://127.0.0.1:5000/jobs/abc");
  expect(init.headers["Authorization"]).toBe("Bearer tok");
  expect(init.headers["X-FrameFlow-Project"]).toBe("p1");
});
it("throws ApiError with envelope fields on 409", async () => {
  // body {code:"REVISION_CONFLICT", message:"m", retryable:false, field_errors:{}, diagnostic_id:"d", details:{current_revision:7}}
  await expect(api.put("/sources/s/editor", {})).rejects.toMatchObject({ status: 409, code: "REVISION_CONFLICT", diagnosticId: "d", details: { current_revision: 7 } });
  expect(isRevisionConflict(err)).toBe(true);
});
it("maps a non-JSON 500 to INTERNAL_ERROR", async () => { ... });
it("maps a network failure to SIDECAR_UNREACHABLE", async () => { ... });  // fetch rejects -> ApiError{status:0, code:"SIDECAR_UNREACHABLE", retryable:true}
it("never puts the token in the URL", async () => { ... });

// tests/ui/lib/api/events.test.ts  (mock WebSocket class)
it("sends {token} as the first frame and reports authenticated", ...);
it("delivers job_event payloads only after authenticated", ...);
it("reports close code 4401 / 4409 to onClose", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop test`
Expected: FAIL — cannot resolve `@/lib/api/client`.

- [ ] **Step 3: Implement** the modules per Shared interfaces → TypeScript conventions.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test && pnpm --filter desktop typecheck && pnpm --filter desktop lint`
Expected: all passed, no type or lint errors.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/lib tests/ui
git commit -m "feat(desktop): add typed sidecar API client and event socket"
```

---

## Task 18 (conditional): Media-only ticket stream fallback

Run only if `docs/phase-1-feasibility-results.md` records that the asset protocol failed the WKWebView or WebView2 seek test. Otherwise mark this task skipped in the execution log with that file's decision line.

**Files:** Modify `api/routes/media.py`, `api/middleware.py` (`TokenAuthMiddleware.ticket_paths`), `api/context.py` (`TicketStore`); Test `tests/engine/test_api_media_stream.py`; Modify `src-tauri/src/commands.rs` (return `url` instead of granting when `transport == "stream"`).

**Interfaces:** `TicketStore.issue(project_id: str, artifact_id: str, ttl_s: int = 600) -> tuple[str, str]` (ticket, expires_at); `TicketStore.check(ticket: str, artifact_id: str) -> str` (project_id) raising `Unauthorized`; `GET`/`HEAD /media/{artifact_id}/stream?ticket=...`.

- [ ] **Step 1: Write the failing tests** — `test_stream_full_200_with_etag_and_no_store`, `test_stream_single_range_206_with_content_range`, `test_stream_unsatisfiable_range_416`, `test_stream_multi_range_rejected_416`, `test_stream_expired_ticket_401` (FrozenClock advanced 600 001 ms), `test_ticket_for_other_artifact_401`, `test_ticket_cannot_call_json_api` (`GET /health?ticket=…` and `Authorization: Bearer <ticket>` → 401), `test_ticket_not_logged`.
- [ ] **Step 2: Run** `uv run pytest tests/engine/test_api_media_stream.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement**: tickets are `secrets.token_urlsafe(32)` held in memory, bound to (project, artifact), `ETag` = `"<sha256>"`, `Cache-Control: no-store`, `Accept-Ranges: bytes`; `/media-access` returns `transport="stream"`, `url`, `expires_at`.
- [ ] **Step 4: Run** the same command — Expected: all passed.
- [ ] **Step 5: Commit** `git commit -m "feat(api): add media-only ticket stream fallback"`.

---

## Final verification

- [ ] Run: `make check`
  Expected: ruff, mypy, pytest (all engine tests), tsc, eslint, vitest, cargo test all pass; `git diff --exit-code apps/desktop/src/lib/api` clean; no network access beyond loopback.
- [ ] Run: `make doctor`
  Expected: JSON with `platform`, `architecture`, `cpu_count`; exit 0.
- [ ] Run: `pnpm --filter desktop tauri dev` with `FRAMEFLOW_SIDECAR_CMD` set; Expected: window opens, devtools `await window.__TAURI__.core.invoke("get_sidecar_connection")` returns `state: "ready"`; closing the window leaves no `frameflow.sidecar` process (`pgrep -f frameflow.sidecar` empty).

---

## Shared interfaces for later milestones

Later milestones import these names verbatim. Python package root is `engine/frameflow` (import `frameflow.…`). Adding fields, codes or functions is allowed; renaming or changing these signatures requires updating this plan first.

### Conventions

- Write functions take `tx: Transaction` and never commit; read functions take `conn: sqlite3.Connection`. Insert functions take the complete model; update functions stamp `updated_at = tx.now_iso`.
- All timestamps: `tx.now_iso` / `format_utc(clock.now())`, format `YYYY-MM-DDTHH:MM:SS.fffZ`.
- Events: only `tx.emit(JobEventDraft)`; nobody calls `EventPublisher.publish` directly outside `Database`.
- Every promotion of a job result: `check_attempt_fence` then (for editor rows) `attach_segment_result`, in one transaction.
- Route handlers are sync `def`; one module per area under `frameflow/api/routes/`; each declares `responses=ERROR_RESPONSES`.

### Errors — `frameflow/errors.py`

```python
class ErrorCode(StrEnum):
    # generic API
    UNAUTHORIZED = "UNAUTHORIZED"                    # 401
    ORIGIN_NOT_ALLOWED = "ORIGIN_NOT_ALLOWED"        # 403
    PATH_OUTSIDE_PROJECT = "PATH_OUTSIDE_PROJECT"    # 403 (API) / 422 (validation)
    NOT_FOUND = "NOT_FOUND"                          # 404 (also cross-project IDs)
    ARTIFACT_MISSING = "ARTIFACT_MISSING"            # 404 / job error
    VALIDATION_FAILED = "VALIDATION_FAILED"          # 422
    PROJECT_ROOT_INVALID = "PROJECT_ROOT_INVALID"    # 422
    REVISION_CONFLICT = "REVISION_CONFLICT"          # 409, details.current_revision
    DEPENDENCIES_STALE = "DEPENDENCIES_STALE"        # 409, details.affected_ids
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"  # 409
    ACKNOWLEDGEMENT_REQUIRED = "ACKNOWLEDGEMENT_REQUIRED"  # 409 (retry without acknowledge_possible_charge)
    DUPLICATE_SOURCE = "DUPLICATE_SOURCE"            # 409, details.existing_source_id
    DUPLICATE_PROJECT_ROOT = "DUPLICATE_PROJECT_ROOT"  # 409
    INTERNAL_ERROR = "INTERNAL_ERROR"                # 500
    DATABASE_BUSY = "DATABASE_BUSY"                  # 503, retryable
    # internal / job error codes
    STALE_RESULT = "STALE_RESULT"
    ATTEMPT_FENCED = "ATTEMPT_FENCED"
    SNAPSHOT_CORRUPT = "SNAPSHOT_CORRUPT"
    PRESET_ASSET_CORRUPT = "PRESET_ASSET_CORRUPT"
    SCHEMA_TOO_NEW = "SCHEMA_TOO_NEW"
    CONFIG_INVALID = "CONFIG_INVALID"
    SIDECAR_BIND_FAILED = "SIDECAR_BIND_FAILED"
    SIDECAR_INTERRUPTED = "SIDECAR_INTERRUPTED"
    SPEND_PRICE_UNKNOWN = "SPEND_PRICE_UNKNOWN"
    SPEND_CAP_REACHED = "SPEND_CAP_REACHED"
    SPEND_LIMIT_UNSET = "SPEND_LIMIT_UNSET"
    PROVIDER_OUTCOME_UNKNOWN = "PROVIDER_OUTCOME_UNKNOWN"
    SOURCE_AUTH_REQUIRED = "SOURCE_AUTH_REQUIRED"
    SOURCE_EXTRACTOR_FAILED = "SOURCE_EXTRACTOR_FAILED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    SOURCE_RATE_LIMITED = "SOURCE_RATE_LIMITED"

class FrameFlowError(Exception):
    def __init__(self, code: ErrorCode, message: str, *, status_code: int, retryable: bool = False,
                 field_errors: dict[str, list[str]] | None = None, details: dict[str, object] | None = None,
                 diagnostic: str | None = None) -> None: ...
```

Subclasses (fixed code/status; constructor takes `message` plus the listed keyword):
`Unauthorized` (401), `NotFound` (404), `ArtifactMissing` (404), `PathOutsideProject` (403), `ValidationFailed(field_errors=...)` (422), `ProjectRootInvalid` (422), `RevisionConflict(current_revision: int, current_active_extraction_id: str | None = None)` (409), `DependenciesStale(affected_ids: list[str])` (409), `InvalidStateTransition` (409), `AcknowledgementRequired` (409), `DuplicateSource(existing_source_id: str)` (409), `DuplicateProjectRoot` (409), `AttemptFenceRejected` (409, `ATTEMPT_FENCED`), `StaleResult` (409), `SnapshotCorrupt` (500), `PresetAssetCorrupt` (422), `SchemaTooNew` (500), `ConfigInvalid` (500), `DatabaseBusy` (503, retryable), `SpendPriceUnknown`, `SpendCapReached`, `SpendLimitUnset` (409 each; job layers map them to `waiting_review`). Also `NestedTransactionError(RuntimeError)` and `SubscriptionClosed(Exception)` (raised by `EventSubscription.get` after close/overflow).

Error envelope (`frameflow/api/errors.py`):

```python
class ErrorEnvelope(ApiModel):
    code: ErrorCode
    message: str
    retryable: bool
    field_errors: dict[str, list[str]]
    diagnostic_id: str          # == X-Request-ID of the request; detail is in <app-data>/logs/sidecar.log
    details: dict[str, object] | None = None
ERROR_RESPONSES: dict[int | str, dict[str, object]]   # {401,403,404,409,422,500,503: {"model": ErrorEnvelope}}
```

### Domain scalar types — `frameflow/domain/types.py`, `time.py`, `hashing.py`

`DomainModel` (base: `strict=True, extra="forbid", frozen=True`), `UUIDStr`, `UtcTimestamp`, `Ms` (StrictInt ≥ 0), `PositiveMs`, `Sha256Hex`, `RelPath`, `NormalizedRect(x, y, width, height)`, `new_id() -> str`.
`Clock` (Protocol `now() -> datetime`), `SystemClock()`, `FrozenClock(start: datetime)` (`advance(ms: int)`), `format_utc(dt) -> str`, `parse_utc(s) -> datetime`, `local_day_start_utc(now_utc: datetime, tz: tzinfo | None = None) -> str`.
`canonical_json(value) -> bytes`, `sha256_json(value) -> str`, `sha256_bytes(data) -> str`, `sha256_file(path) -> str`.

### Path safety — `frameflow/security/paths.py`

`normalize_rel_path(rel: str) -> str`; `resolve_project_path(project_root: Path, rel: str) -> Path`; `resolve_existing_project_file(project_root: Path, rel: str) -> Path` (raises `PathOutsideProject` / `ArtifactMissing`).

### Domain models (Pydantic v2, subclasses of `DomainModel`; enum fields via `<Enum>Field = Annotated[<Enum>, Field(strict=False)]` aliases in `domain/enums.py`)

`frameflow/domain/enums.py` (`StrEnum`, values exactly as the full plan): `Platform` (bilibili, douyin, local), `SourceStatus` (queued, downloading, downloaded, failed), `BatchStatus` (created, running, needs_review, completed, failed, cancelled), `ExtractionMode` (embedded, ocr, asr, hybrid), `ExtractionStatus` (queued, running, complete, no_content, unsupported, failed), `TranslationStatus` (pending, complete, stale, context_stale, failed), `ReviewStatus` (untouched, edited, needs_review, approved), `VoiceArtifactStatus` (ready, failed, stale), `ArtifactKind` (source, proxy, thumbnail, vocals, background, extraction, translation, voice, voice_track, subtitle, watermark, font, snapshot, render, manifest), `ArtifactStatus` (ready, stale), `JobKind` (download, proxy, separate, extract, translate, tts, render, preview_render, model_install, tool_update, cleanup), `JobState` (created, queued, running, waiting_review, completed, failed, cancelled), `JobAttemptState` (running, completed, failed, cancelled, outcome_unknown), `ProviderRequestStatus` (prepared, not_sent, sent, succeeded, failed, outcome_unknown), `CredentialStatus` (unverified, working, failing), `CredentialKind` (cookies_txt), `SeparationPolicy` (off, auto, required), `AutoRunUntil` (none, extracted, voiced, preview_rendered), `MaskMode` (blur, solid), `WatermarkKind` (text, image), `MusicMode` (original, background_only, background_plus_vocals), `CropPreset` (original, 9:16, 16:9, 1:1, 4:5, custom), `PresetAssetKind` (watermark, font).

| Module | Models (fields as in the full plan unless noted) |
|---|---|
| `domain/project.py` | `Project(id, name, root_path, created_at, updated_at, schema_version)` |
| `domain/render.py` | `SubtitleStyle(font_artifact_id, font_family, font_size_px, primary_color, outline_color, outline_px, shadow_px, alignment, margin_left_px, margin_right_px, margin_vertical_px)`, `Mask(id, rect, mode, blur_radius, fill_rgba, enabled)`, `Watermark(id, kind, text, image_artifact_id, rect, opacity, enabled)`, `Transform(crop_preset, crop_rect, target_width, target_height, mirror, speed)`, `AudioMix(original_volume, voice_volume, music_mode, vocals_volume)`, `OutputSettings(container, video_codec, audio_codec, video_bitrate_kbps, quality_preset)`, `RenderSpecValue(subtitle_style, masks, watermarks, transform, audio, output)`, `RenderSpec(id, source_video_id, revision, value: RenderSpecValue, updated_at)`, `SnapshotSegment(id, ordinal, start_ms, end_ms, source_text, translated_text, voice_enabled, content_hash)`, `PinnedArtifact(artifact_id, sha256)`, `RenderSnapshotBody(schema_version: Literal[1], project_id, source_video_id, source_artifact: PinnedArtifact, extraction_id, extraction_config_revision, editor_revision, segments: list[SnapshotSegment], render_spec_revision, render_spec: RenderSpecValue, voice_artifacts: list[PinnedArtifact], voice_track: PinnedArtifact | None, assets: list[PinnedArtifact], separation: list[PinnedArtifact], renderer: dict[str, str])`, `RenderSnapshot(id, project_id, source_video_id, schema_version, body: RenderSnapshotBody, canonical_sha256, created_at)`, `default_render_spec_value()` |
| `domain/preset.py` | `ExtractionDefaults(mode, region, sample_fps, ocr_merge_gap_ms, asr_model_id, ocr_model_id)`, `VoiceSettings(provider, model, voice_id)`, `TranslationProfile(provider, model, prompt_revision: int, glossary: dict[str, str])`, `FittingOptions(max_speed=1.2, allow_gap_borrow=True, auto_shorten=True)`, `LocalizationSettings(voice, translation_profile, fitting)`, `PresetValue(name, extraction_defaults, render_spec_defaults: RenderSpecValue, voice, translation_profile, fitting, separation, auto_run_until)`, `Preset(id, revision, created_at, updated_at, **PresetValue fields)`, `PresetAsset(id, owner_preset_id: str | None, kind: PresetAssetKind, rel_path, sha256, size_bytes, created_at)`, `default_preset_value()` |
| `domain/batch.py` | `Batch(id, project_id, preset_id, preset_revision, applied_preset: Preset | None, input_count, completed_count, failed_count, revision, created_at, started_at, completed_at, status)` |
| `domain/source.py` | `SeparationArtifacts(vocals_artifact_id, background_artifact_id)`, `SourceVideo(id, batch_id, project_id, platform, source_ref, platform_source_id, source_hash, source_path, proxy_path, thumbnail_path, duration_ms, width, height, frame_rate: float | None, source_status, preset_id, preset_revision, localization_settings: LocalizationSettings | None, active_extraction_id, editor_revision, separation_artifact_ids: SeparationArtifacts | None, created_at, updated_at)` |
| `domain/extraction.py` | `ExtractionConfig(source_video_id, revision, mode, region, sample_fps, ocr_merge_gap_ms, asr_model_id, ocr_model_id, source_hash: Sha256Hex | None, updated_at)`, `Extraction(id, source_video_id, mode, model_name, model_version, region, config_revision, status, result_artifact_id, error_code, confidence_summary: dict[str, object], warnings: list[str], created_at)` |
| `domain/segment.py` | `Segment(id, extraction_id, source_video_id, ordinal, start_ms, end_ms, source_text, translated_text, source_confidence, translation_status, review_status, content_hash, voice_enabled, updated_at, deleted_at)`, `SegmentResultUpdate(translated_text, translation_status, review_status)` (only fields explicitly set are applied), `segment_content_hash(source_text, translated_text, start_ms, end_ms, voice_enabled) -> str`, `validate_active_segments(segments, duration_ms) -> None` |
| `domain/artifact.py` | `Artifact(id, project_id, source_video_id, kind, path: RelPath, sha256, size_bytes, producer_step, producer_config_hash, status: ArtifactStatus, created_at)`, `VoiceArtifact(id, segment_id, artifact_id, provider, model, voice, input_hash, config_hash, path, duration_ms, status, created_at)` |
| `domain/job.py` | `Job(id, project_id, source_video_id, kind, state, step, revision, active_attempt_id, next_job_id, attempts, max_attempts, input_snapshot_hash, output_artifact_id, error_code, error_detail, queue_position: int | None, created_at, started_at, finished_at, updated_at)`, `JobAttempt(id, job_id, attempt_number, input_snapshot_hash, work_path, output_artifact_id, state, started_at, finished_at, error_code)`, `JobEventDraft(job_id, project_id: str | None, source_video_id: str | None, job_revision, batch_id: str | None, event_type, state, step, progress: float | None, artifact_id, message)`, `JobEvent(sequence: int, batch_revision: int | None, created_at, **JobEventDraft fields)` |
| `domain/provider.py` | `ProviderRequest(id, job_attempt_id, segment_id, provider, operation, request_hash, idempotency_key, status, reserved_cost: float, response_artifact_id, response_hash, created_at, resolved_at, acknowledged_at: UtcTimestamp | None)`, `SpendLimit(provider, billing_unit, unit_price: float | None, daily_cap: float, updated_at)` |
| `domain/credentials.py` | `SourceCredential(platform, kind, encrypted_path, imported_at, last_success_at, last_failure_at, last_failure_code, status)` |
| `domain/tools.py` | `ToolInstall(id, tool: Literal["yt-dlp"], version, sha256, path, installed_at, is_active)` |

### Database — `frameflow/db/connection.py`, `frameflow/db/migrate.py`

```python
class Database:
    def __init__(self, path: Path, *, publisher: EventPublisher | None = None,
                 clock: Clock | None = None, busy_timeout_ms: int = 15000) -> None: ...
    def connection(self) -> sqlite3.Connection: ...                       # thread-local, configured
    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[Transaction]: ...
    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]: ...                    # BEGIN DEFERRED snapshot
    def close(self) -> None: ...

class Transaction:
    conn: sqlite3.Connection
    now: datetime          # clock reading at BEGIN, aware UTC
    now_iso: str
    def emit(self, draft: JobEventDraft) -> None: ...
    def after_commit(self, fn: Callable[[], None]) -> None: ...
    def on_rollback(self, fn: Callable[[], None]) -> None: ...

SCHEMA_VERSION: int = 3
def migrate(db: Database, target: int | None = None) -> int: ...          # returns user_version
```

New migrations are added as `engine/frameflow/db/migrations/NNNN_<name>.sql` with the next number and bump `SCHEMA_VERSION`; never edit a released migration.

### Repositories — `frameflow/db/repositories/<module>.py`

```python
# projects.py
def insert_project(tx: Transaction, project: Project) -> Project
def get_project(conn: Connection, project_id: str) -> Project | None
def list_projects(conn: Connection) -> list[Project]
# presets.py
def insert_preset(tx, preset: Preset) -> Preset
def get_preset(conn, preset_id: str) -> Preset | None
def list_presets(conn) -> list[Preset]
def update_preset(tx, preset_id: str, *, expected_revision: int, value: PresetValue) -> Preset   # RevisionConflict
def delete_preset(tx, preset_id: str) -> list[PresetAsset]          # assets no longer referenced; caller deletes files after commit
def insert_preset_asset(tx, asset: PresetAsset) -> PresetAsset
def get_preset_asset(conn, asset_id: str) -> PresetAsset | None
def list_preset_assets(conn, owner_preset_id: str) -> list[PresetAsset]
def preset_asset_referenced(conn, asset_id: str, *, excluding_preset_id: str | None = None) -> bool
# batches.py
def insert_batch(tx, batch: Batch) -> Batch
def get_batch(conn, batch_id: str) -> Batch | None
def get_batch_for_project(conn, batch_id: str, project_id: str) -> Batch | None
def update_batch(tx, batch_id: str, *, status: BatchStatus | None = None, completed_count: int | None = None,
                 failed_count: int | None = None, started_at: str | None = None,
                 completed_at: str | None = None) -> Batch                         # revision += 1
def bump_batch_revision(tx, batch_id: str) -> int                                  # review-state changes
# sources.py
def insert_source_video(tx, source: SourceVideo) -> SourceVideo                   # DuplicateSource
def get_source_video(conn, source_id: str) -> SourceVideo | None
def get_source_video_for_project(conn, source_id: str, project_id: str) -> SourceVideo | None
def list_sources_by_batch(conn, batch_id: str) -> list[SourceVideo]
def find_duplicate_source(conn, project_id: str, *, platform: Platform, platform_source_id: str | None,
                          source_hash: str | None) -> SourceVideo | None
def update_source_video(tx, source_id: str, **fields: object) -> SourceVideo        # media facts/status/paths only; never editor_revision
def set_localization_settings(tx, source_id: str, settings: LocalizationSettings) -> SourceVideo  # call only after cas_editor_revision
def set_active_extraction(tx, source_id: str, extraction_id: str | None) -> SourceVideo          # call only after cas_editor_revision
# artifacts.py
def insert_artifact(tx, artifact: Artifact) -> Artifact
def get_artifact(conn, artifact_id: str) -> Artifact | None
def get_artifact_for_project(conn, artifact_id: str, project_id: str) -> Artifact | None
def list_artifacts(conn, project_id: str, *, kind: ArtifactKind | None = None,
                   source_video_id: str | None = None) -> list[Artifact]
def mark_artifacts_stale(tx, artifact_ids: Sequence[str]) -> None
# extractions.py
def upsert_extraction_config(tx, config: ExtractionConfig, *, expected_revision: int | None) -> ExtractionConfig  # None = create rev 1
def get_extraction_config(conn, source_video_id: str) -> ExtractionConfig | None
def insert_extraction(tx, extraction: Extraction) -> Extraction
def get_extraction(conn, extraction_id: str) -> Extraction | None
def update_extraction_result(tx, extraction_id: str, *, status: ExtractionStatus, result_artifact_id: str | None,
                             error_code: str | None, confidence_summary: dict[str, object],
                             warnings: list[str], model_name: str | None, model_version: str | None) -> Extraction
# segments.py
def insert_segments(tx, segments: Sequence[Segment]) -> None
def get_segment(conn, segment_id: str) -> Segment | None
def list_active_segments(conn, extraction_id: str) -> list[Segment]               # deleted_at IS NULL, by ordinal
def update_segment(tx, segment: Segment) -> Segment                               # content_hash must be recomputed by caller
def tombstone_segments(tx, segment_ids: Sequence[str]) -> None
# voice.py
def insert_voice_artifact(tx, voice: VoiceArtifact) -> VoiceArtifact
def list_voice_artifacts(conn, segment_ids: Sequence[str], *, status: VoiceArtifactStatus | None = None) -> list[VoiceArtifact]
def set_voice_artifact_status(tx, voice_artifact_ids: Sequence[str], status: VoiceArtifactStatus) -> None
# render_specs.py
def upsert_render_spec(tx, spec: RenderSpec) -> RenderSpec                        # revision = editor_revision of this save; may lag after background results
def get_render_spec(conn, source_video_id: str) -> RenderSpec | None
# snapshots.py
def insert_render_snapshot(tx, *, project_id: str, source_video_id: str, body: RenderSnapshotBody) -> RenderSnapshot
def get_render_snapshot(conn, snapshot_id: str) -> RenderSnapshot | None           # SnapshotCorrupt on hash mismatch
def list_render_snapshots(conn, source_video_id: str) -> list[RenderSnapshot]
# jobs.py
def insert_job(tx, job: Job) -> Job
def get_job(conn, job_id: str) -> Job | None
def get_job_visible_to_project(conn, job_id: str, project_id: str) -> Job | None   # own project or project_id NULL
def list_jobs(conn, *, state: JobState | None = None, source_video_id: str | None = None) -> list[Job]
def next_queued_job(conn) -> Job | None                                            # lowest queue_position
def insert_job_attempt(tx, attempt: JobAttempt) -> JobAttempt
def get_job_attempt(conn, attempt_id: str) -> JobAttempt | None
def list_job_attempts(conn, job_id: str) -> list[JobAttempt]
def check_attempt_fence(conn, *, job_id: str, attempt_id: str, input_snapshot_hash: str) -> None   # AttemptFenceRejected
# provider_requests.py
def reserve_provider_request(tx, *, job_attempt_id: str, segment_id: str | None, provider: str, operation: str,
                             request_hash: str, idempotency_key: str | None, reserved_cost: float | None,
                             tz: tzinfo | None = None) -> ProviderRequest
        # SpendPriceUnknown | SpendLimitUnset | SpendCapReached; inserts 'prepared' atomically with the cap check
def mark_provider_request_sent(tx, request_id: str) -> ProviderRequest
def mark_provider_request_not_sent(tx, request_id: str) -> ProviderRequest        # from prepared or sent (pre-first-byte failure); releases reservation
def resolve_provider_request(tx, request_id: str, *, status: Literal["succeeded", "failed"],
                             response_artifact_id: str | None, response_hash: str | None) -> ProviderRequest
def mark_provider_request_outcome_unknown(tx, request_id: str) -> ProviderRequest
def list_unresolved_provider_requests(conn, *, job_attempt_id: str | None = None, job_id: str | None = None,
                                      request_hash: str | None = None, provider: str | None = None) -> list[ProviderRequest]
    # AND filters; join job_attempts for job_id. status IN (sent,outcome_unknown) AND acknowledged_at IS NULL.
    # With provider+request_hash, search across every job/attempt sharing that complete semantic request identity.
def acknowledge_provider_requests(tx, request_ids: Sequence[str]) -> None
    # sets acknowledged_at=tx.now_iso only for still-unacknowledged sent/outcome_unknown rows; never releases cost
@dataclass(frozen=True)
class RecoveryResult: not_sent_ids: list[str]; outcome_unknown_ids: list[str]
def recover_provider_requests_on_startup(tx) -> RecoveryResult                    # prepared -> not_sent; sent -> outcome_unknown
def spend_usage(conn, provider: str, since_utc: str) -> float
# spend_limits.py
def get_spend_limit(conn, provider: str) -> SpendLimit | None
def put_spend_limit(tx, limit: SpendLimit) -> SpendLimit
def list_spend_limits(conn) -> list[SpendLimit]
# source_credentials.py
def upsert_source_credential(tx, credential: SourceCredential) -> SourceCredential
def get_source_credential(conn, platform: Platform) -> SourceCredential | None
def list_source_credentials(conn) -> list[SourceCredential]
def delete_source_credential(tx, platform: Platform) -> SourceCredential | None
def record_credential_result(tx, platform: Platform, *, success: bool, failure_code: str | None = None) -> SourceCredential
# tool_installs.py
def insert_tool_install(tx, install: ToolInstall) -> ToolInstall
def get_active_tool_install(conn, tool: str) -> ToolInstall | None
def list_tool_installs(conn, tool: str) -> list[ToolInstall]
def activate_tool_install(tx, tool: str, install_id: str) -> ToolInstall
```

Reconciliation — `frameflow/db/reconcile.py`:
`reconcile_project_artifacts(db: Database, project: Project, *, verify_hashes: bool = False) -> ReconcileReport` (`ReconcileReport(checked: int, stale_ids: list[str])`).

### Editor revision CAS helper — `frameflow/db/editor_revision.py`

```python
def cas_editor_revision(tx: Transaction, source_video_id: str, *, expected_editor_revision: int,
                        expected_active_extraction_id: str | None) -> int      # new revision; RevisionConflict / NotFound
def bump_editor_revision(tx: Transaction, source_video_id: str) -> int         # unconditional +1 (result attachment)
def attach_segment_result(tx: Transaction, *, segment_id: str, expected_content_hash: str,
                          update: SegmentResultUpdate) -> int                  # StaleResult; returns new editor_revision
```

Users: EditorDraft save (`PUT /sources/{source_id}/editor`, including optional `localization_settings`), extraction activation, translation/voice result attachment.

### Job service — `frameflow/jobs/state_machine.py`, `frameflow/jobs/service.py`

```python
ALLOWED_TRANSITIONS: Mapping[JobState, frozenset[JobState]]
def assert_transition(from_state: JobState, to_state: JobState, *, via_user_retry: bool = False) -> None

def create_job(tx, *, kind: JobKind, project_id: str | None, source_video_id: str | None,
               input_snapshot_hash: str, max_attempts: int = 3, next_job_id: str | None = None,
               step: str = "created") -> Job
def enqueue_job(tx, job_id: str) -> Job                                          # created -> queued, queue_position
def start_attempt(tx, job_id: str) -> tuple[Job, JobAttempt]                     # queued -> running, new active attempt
def transition_job(tx, job_id: str, to_state: JobState, *, attempt_state: JobAttemptState | None = None,
                   step: str | None = None, progress: float | None = None, error_code: str | None = None,
                   error_detail: str | None = None, output_artifact_id: str | None = None,
                   message: str = "") -> Job                                     # enqueues next_job_id on completed
def checkpoint_job(tx, job_id: str, *, step: str, progress: float | None, message: str = "") -> Job
def cancel_job(tx, job_id: str) -> Job                                           # attempt cancelled, active cleared
def retry_job(tx, job_id: str, *, acknowledge_possible_charge: bool) -> Job      # -> queued; AcknowledgementRequired
```

Not in M1 (full-plan Task 8): the FIFO worker, cancellation tokens/child-process termination, startup recovery, cleanup.

### Preset freezing — `frameflow/services/presets.py`

```python
def preset_asset_file(app_data_dir: Path, asset: PresetAsset) -> Path
class PreparedFreeze:   # context manager; __exit__ unlinks files unless committed
    preset_id: str; preset_revision: int; frozen: Preset; artifacts: list[Artifact]; files: list[Path]; committed: bool
    def mark_committed(self) -> None: ...
def prepare_preset_freeze(db: Database, *, preset_id: str, project: Project, app_data_dir: Path) -> PreparedFreeze  # copies files, no write tx; use with `with`
def commit_preset_freeze(tx, prepared: PreparedFreeze) -> Preset          # registers artifacts; marks committed after COMMIT
def create_batch(tx, *, project: Project, input_count: int, prepared: PreparedFreeze | None) -> Batch
def seed_source_from_batch(tx, *, source: SourceVideo, batch: Batch) -> SourceVideo
```

Preset asset files live at `<app-data>/presets/<preset_id>/assets/<asset_id><ext>` (`PresetAsset.rel_path` relative to `<app-data>`); `POST /presets/{preset_id}/assets` (presets milestone) writes them through `insert_preset_asset`.

### Event publisher — `frameflow/jobs/events.py`

```python
class EventPublisher:
    def __init__(self, clock: Clock, *, record: bool = False) -> None: ...
    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None: ...
    def publish(self, draft: JobEventDraft, *, batch_revision: int | None) -> JobEvent: ...   # thread-safe
    def subscribe(self, maxsize: int = 1000) -> EventSubscription: ...
    @property
    def last_sequence(self) -> int: ...
    published: list[JobEvent]        # only when record=True (tests)

class EventSubscription:
    async def get(self) -> JobEvent: ...                 # raises SubscriptionClosed after close/overflow
    def close(self) -> None: ...
    overflowed: bool
```

WebSocket `/events`: client's first frame `{"token": "<token>"}` within 5 s → server `{"type":"authenticated","sequence":N}` → `{"type":"job_event","event":JobEvent}`. Close codes: 4401 bad/malformed token, 4403 origin, 4408 deadline, 4409 subscriber overflow.

### API app, routing and dependencies — `frameflow/api/…`

```python
# app.py
STARTUP_HOOKS: list[Callable[[AppContext], None]]       # non-destructive registration/setup; destructive RECOVERY_HOOKS run only under M5 worker-lock ownership
def register_openapi_schema(model: type[BaseModel]) -> None   # non-HTTP payloads (WebSocket messages) for TS generation
def create_app(settings: SidecarSettings, *, context: AppContext | None = None,
               extra_routers: Sequence[APIRouter] = ()) -> FastAPI
    # context=None: builds Database/EventPublisher/SystemClock/CapabilityProbes from settings and closes the Database at shutdown.
    # context given (tests, CLI): uses it as-is; the caller owns closing it. extra_routers: test-only probe routers.
# context.py
@dataclass
class AppContext: settings: SidecarSettings; db: Database; publisher: EventPublisher; clock: Clock; probes: CapabilityProbes
# config.py
@dataclass(frozen=True)
class SidecarSettings:
    app_data_dir: Path; api_token: str; allowed_origins: tuple[str, ...]; port: int = 0
    ffmpeg_dir: Path | None = None; log_level: str = "INFO"
    @classmethod
    def from_env(cls) -> "SidecarSettings": ...          # pops FRAMEFLOW_API_TOKEN from os.environ
    @property
    def db_path(self) -> Path: ...                       # app_data_dir / "frameflow.db"
# deps.py
def get_context(request: Request) -> AppContext
def require_project(x_frameflow_project: Annotated[str | None, Header()] = None, ctx: AppContext = Depends(get_context)) -> Project
ContextDep = Annotated[AppContext, Depends(get_context)]
DbDep = Annotated[Database, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]
PublisherDep = Annotated[EventPublisher, Depends(get_publisher)]
SettingsDep = Annotated[SidecarSettings, Depends(get_settings)]
ProjectDep = Annotated[Project, Depends(require_project)]
# schemas/common.py
class ApiModel(BaseModel): model_config = ConfigDict(strict=True, extra="forbid")   # enum fields use the Field(strict=False) aliases
# capabilities.py
class CapabilityProbes:
    def register_backend_probe(self, area: Literal["ocr", "asr", "separation"], probe: Callable[[], BackendAvailability]) -> None
    def set_selected_encoder_probe(self, probe: Callable[[], str | None]) -> None
# routes/__init__.py
ROUTERS: list[APIRouter]       # system, events, projects, presets, batches, jobs, sources, editor, localization, render, media, assets, settings, tools
def register_routers(app: FastAPI) -> None
```

Authentication is global middleware (`TokenAuthMiddleware`), not a per-route dependency: every new HTTP route is protected automatically. Route ownership (module → endpoints → owner):

| Module | Endpoints | Owner |
|---|---|---|
| `system.py` | `GET /health`, `GET /capabilities`, `POST /shutdown` | M1 |
| `events.py` | `WS /events` | M1 |
| `projects.py` | `POST/GET /projects`, `GET /projects/{project_id}` | M1 |
| `media.py` | `POST /media-access`, fallback `GET/HEAD /media/{artifact_id}/stream` | M1 |
| `presets.py` | `GET/POST /presets`, `GET/PUT/DELETE /presets/{preset_id}`, `POST /presets/{preset_id}/assets` | presets milestone |
| `batches.py` | `POST /projects/{project_id}/batches`, `GET /batches/{batch_id}`, `POST /batches/{batch_id}/start`, `POST /batches/{batch_id}/render-ready` | intake/jobs milestones |
| `jobs.py` | `GET /jobs/{job_id}`, `POST /jobs/{job_id}/cancel`, `POST /jobs/{job_id}/retry` | jobs milestone |
| `sources.py` | `PUT /sources/{id}/extraction-config`, `POST /sources/{id}/extract`, `POST /sources/{id}/separate`, `POST /sources/{id}/extractions/{extraction_id}/activate` | extraction milestone |
| `editor.py` | `GET/PUT /sources/{id}/editor` | editor milestone |
| `localization.py` | `POST /sources/{id}/translate`, `POST /sources/{id}/voice` | localization milestone |
| `render.py` | `POST /sources/{id}/render`, `GET /sources/{id}/preview`, `POST /sources/{id}/preview-render` | render milestone |
| `assets.py` | `POST /projects/{project_id}/assets`, `GET /artifacts/{artifact_id}/download` | render/editor milestone |
| `settings.py` | `GET/PUT /settings/providers`, `PUT/DELETE /settings/providers/{provider_id}/credential`, `GET /settings/source-credentials`, `PUT/DELETE /settings/source-credentials/{platform}` | localization / sources milestones |
| `tools.py` | `GET /tools`, `POST /tools/yt-dlp/update`, `POST /tools/yt-dlp/rollback`, `GET /models`, `POST /models/{model_id}/install` | sources / extraction milestones |

Sidecar process contract: env `FRAMEFLOW_API_TOKEN`, `FRAMEFLOW_APP_DATA`, `FRAMEFLOW_ALLOWED_ORIGINS`, `FRAMEFLOW_FFMPEG_DIR`, `FRAMEFLOW_SIDECAR_PORT`, `FRAMEFLOW_LOG_LEVEL`; stdout `FRAMEFLOW_READY {"port","pid","api_version","schema_version"}` or `FRAMEFLOW_ERROR {"code","message"}`; exits on stdin EOF; logs at `<app-data>/logs/sidecar.log`; `API_VERSION = 1` in `frameflow/api/version.py`. Child processes spawned by later milestones (yt-dlp, FFmpeg) never receive the token (already popped from `os.environ`) and must use argv arrays with `shell=False`.

Logging: `frameflow/logging/redaction.py` — `redact(text: str) -> str`, `register_secret(value: str) -> None`, `RedactingFilter`, `configure_logging(app_data_dir: Path, level: str) -> None`. Later milestones call `register_secret` for every decrypted cookie value/provider key they hold in memory.

### Test fixtures — `tests/engine/conftest.py`

| Fixture | Yields |
|---|---|
| `frozen_clock` | `FrozenClock` at `2026-12-11T08:00:00.000Z` |
| `app_data_dir` | `Path` temp `<app-data>` (contains `logs/`, `presets/`, `tmp/`) |
| `publisher` | `EventPublisher(frozen_clock, record=True)` |
| `app_db` | migrated `Database(app_data_dir / "frameflow.db", publisher=publisher, clock=frozen_clock)` |
| `project_root` | `Path` temp project folder whose name contains a space and Vietnamese characters (`"Dự án thử"`) |
| `project` | inserted `Project` rooted at `project_root` |
| `make_project` | `(**overrides) -> Project` (each with its own temp root) |
| `make_preset` | `(**overrides) -> Preset`; kwarg `watermark_asset_id` adds an image watermark |
| `make_preset_asset` | `(*, kind, content: bytes, ext: str, preset: Preset \| None = None) -> PresetAsset` (writes the file) |
| `make_batch` | `(**overrides) -> Batch` (default: `project`, no preset) |
| `make_source_video` | `(**overrides) -> SourceVideo` (default: `project`, platform `local`) |
| `source_with_active_set` | `(SourceVideo, Segment)` with an active extraction and one segment, `editor_revision == 1` |
| `make_artifact` | `(*, kind, rel_path, content: bytes, source_video_id=None, project=None) -> Artifact` (writes file, real sha256) |
| `make_job` | `(**overrides) -> Job` (default kind `extract`, state `created`; `state=` drives it through the service) |
| `make_snapshot_body` | `(**overrides) -> RenderSnapshotBody` |
| `api_token` | 43-char token string |
| `sidecar_settings` | `SidecarSettings` for `app_data_dir`, origins `("tauri://localhost", "http://localhost:1420")` |
| `app_context` | `AppContext(settings=sidecar_settings, db=app_db, publisher=publisher, clock=frozen_clock, probes=CapabilityProbes())` |
| `app` | `create_app(sidecar_settings, context=app_context, extra_routers=[probe_router])` |
| `api_client` | `TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False, headers={"Authorization": f"Bearer {api_token}"})`, lifespan entered |
| `unauthenticated_client` | same app and client address without the header |
| `project_headers` | `{"X-FrameFlow-Project": project.id}` |
| `spawn_sidecar` | `(env: dict \| None = None, expect_ready: bool = True) -> tuple[Popen, dict \| str]` real sidecar subprocess; killed at teardown |

Test placement: engine tests in `tests/engine/test_<area>.py`; UI tests in `tests/ui/**/*.test.ts(x)`; Rust tests in `apps/desktop/src-tauri`. Feature tests written ahead of their milestone use `@pytest.mark.pending_milestone("<name>")` (strict xfail).

### TypeScript conventions — `apps/desktop/src/lib/`

```ts
// sidecar.ts
export type SidecarState =
  | { state: "starting" } | { state: "ready"; port: number }
  | { state: "unavailable"; reason: string; exit_code: number | null; stderr_tail: string[] }
  | { state: "incompatible"; expected_api_version: number; actual_api_version: number }
  | { state: "shutting_down" };
export interface SidecarConnection { base_url: string; ws_url: string; token: string; state: SidecarState }
export function getSidecarConnection(): Promise<SidecarConnection>;            // invoke("get_sidecar_connection")
export function onSidecarState(cb: (s: SidecarState) => void): Promise<() => void>;  // listen("sidecar://state")
export function restartSidecar(): Promise<SidecarState>;

// api/errors.ts
export type ErrorCode = components["schemas"]["ErrorCode"] | "SIDECAR_UNREACHABLE";
export class ApiError extends Error {
  status: number; code: ErrorCode; retryable: boolean;
  fieldErrors: Record<string, string[]>; diagnosticId: string | null; details: Record<string, unknown> | null;
}
export function isRevisionConflict(e: unknown): e is ApiError;               // code === "REVISION_CONFLICT"
export function isApiError(e: unknown, code?: ErrorCode): e is ApiError;

// api/client.ts
export type HttpMethod = "GET" | "POST" | "PUT" | "DELETE";
export interface RequestOptions { projectId?: string; body?: unknown; signal?: AbortSignal }
export class ApiClient {
  constructor(conn: Pick<SidecarConnection, "base_url" | "token">, opts?: { fetchImpl?: typeof fetch });
  request<T>(method: HttpMethod, path: string, opts?: RequestOptions): Promise<T>;
  get<T>(path: string, opts?: Omit<RequestOptions, "body">): Promise<T>;
  post<T>(path: string, body?: unknown, opts?: Omit<RequestOptions, "body">): Promise<T>;
  put<T>(path: string, body?: unknown, opts?: Omit<RequestOptions, "body">): Promise<T>;
  delete<T>(path: string, opts?: Omit<RequestOptions, "body">): Promise<T>;
  postForm<T>(path: string, form: FormData, opts?: Omit<RequestOptions, "body">): Promise<T>;   // multipart uploads
}

// api/events.ts
export type ServerMessage = { type: "authenticated"; sequence: number } | { type: "job_event"; event: components["schemas"]["JobEvent"] };
export interface EventHandlers { onAuthenticated(sequence: number): void; onEvent(e: components["schemas"]["JobEvent"]): void; onClose(code: number): void }
export function connectEventStream(conn: Pick<SidecarConnection, "ws_url" | "token">, h: EventHandlers,
                                   opts?: { WebSocketImpl?: typeof WebSocket }): { close(): void };

// api/media.ts
export function requestMediaUrl(projectId: string, artifactId: string): Promise<string>;
// invoke("request_media_url") then convertFileSrc(file_path); stream fallback returns the ticket URL as-is
```

- Wire payloads keep the server's snake_case field names; there is no casing transform. Types come only from `src/lib/api/schema.d.ts` (`components["schemas"]["<ModelName>"]`), regenerated with `pnpm --filter desktop api:types` whenever a milestone changes the API; `make check` fails if it is stale.
- Feature code calls the API through one `ApiClient` instance per sidecar connection; it never builds `fetch` calls or headers itself, never stores the token anywhere except memory, and never puts it in a URL.
- Revision ordering (store-side "apply only if newer") is owned by the UI shell milestone (full-plan Task 9); it consumes `job_revision`/`batch_revision` from these types.

### Rust conventions — `apps/desktop/src-tauri/src/`

`SidecarManager` (managed Tauri state), `SidecarState`, `SidecarConnection`, `EXPECTED_API_VERSION`, `media_scope::{validate_grant, grant_file, ScopeError}`, commands `get_sidecar_connection`, `request_media_url`, `restart_sidecar`. New commands go in `commands.rs` and must be added to `capabilities/default.json`; the asset scope is only ever widened through `grant_file`.

---

## Self-review

1. **Spec coverage (full-plan Tasks 1–3):** git init, pins, extras, frontend/engine scripts, offline checks, synthetic-only fixtures → Task 1. Strict Pydantic/ms validators → Tasks 2–3. WAL/FK/busy-timeout migrations → Task 4. Repositories for every listed entity → Tasks 5–8. editor_revision CAS → Task 6. Attempt fence → Task 7. Spend reservation (with `not_sent`) → Task 8. Preset freezing/asset copy → Task 9. Every Task 2 test bullet maps: Z timestamps/ms (T2), nullable cleanup/tool (T3, T7), no-content extraction (T6), immutable snapshot (T6), unique attempt numbers (T7), preset frozen/assets remapped (T9), rollback (T4), duplicate source (T5), missing artifact reconciliation (T5), conflict after attached result (T6), cancelled late result (T7), atomic save with an invalid command (T6, at transaction level), fresh/older migration (T4). Task 3: token middleware + loopback (T10), health/capabilities (T11), error handling + correlation IDs (T10), WebSocket + post-commit events (T4, T12), media-access + Rust scope (T14, T16), fallback (T18 conditional), Rust lifecycle (T15); tests for crash, port collision, invalid token/origin, cross-project artifact, single-file scope, symlink escape, ticket isolation, app close. Feature routes are registered as empty modules (T13) by instruction.
2. **Step scan:** every code step names files, signatures and pinned values; algorithm blocks exist only for post-commit publication, CAS, freezing.
3. **Type consistency:** `transition_job(... attempt_state=...)`, `check_attempt_fence(conn, *, job_id, attempt_id, input_snapshot_hash)`, `attach_segment_result(tx, *, segment_id, expected_content_hash, update)` are used identically in tasks and Shared interfaces.
4. **Review Focus:** five items, each with a named test in its owning task.
5. **Proportion:** code blocks are tests and signatures; no function bodies beyond algorithm sketches.

## Spec gaps resolved by decision in this plan (to confirm in the full plan)

- Preset assets are a separate `preset_assets` table (Artifacts require a project).
- `ExtractionConfig.source_hash` is nullable until download.
- `Artifact.status` (`ready`/`stale`) added for reconciliation; `VoiceArtifact.artifact_id` added so snapshots can pin voice hashes.
- `JobEvent.project_id` added (the `/events` contract requires it).
- `Job.queue_position` added as the FIFO key.
- Error envelope gains optional `details`; new codes listed in Shared interfaces.
- Cross-project IDs → 404 `NOT_FOUND`; project-less jobs visible under any project header.
- Port reporting via the `FRAMEFLOW_READY` stdout line; Rust calls `/media-access` and the UI builds the asset URL.
- Retry re-queues; the new attempt is created when the worker starts the job; leaving `running` requires an explicit attempt state. **Open:** this departs from full plan line 344 ("Retry creates a new attempt and sets it as active"); confirm in the canonical plan before Task 7 is implemented.
- Feature routes (full plan line 474) are registered as empty modules here by coordinator instruction; the canonical Task 3 still lists them and should be re-scoped to the owning milestones.
- The command-level atomic EditorDraft test (full plan line 462) is owned by the editor milestone; M1 covers transaction-level atomicity only.
- Spend refusals insert no row; missing spend limit → `SPEND_LIMIT_UNSET`; per-unit price stored on `SpendLimit.unit_price`.
