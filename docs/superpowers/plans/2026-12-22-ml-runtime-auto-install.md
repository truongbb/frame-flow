# ML Runtime Auto-Install Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A minimal release build installs the OCR/ASR/separation/F5-TTS Python libraries on first launch (with consent), loads them on later launches, and detects missing/mismatched/damaged installs.

**Architecture:** The build ships a pinned `uv`, a hash-pinned per-target ML lock and two pre-built wheels under `resources/runtime/ml/`. A project-less `runtime_install` job runs `uv pip install --target` into a never-reused generation directory under app data, signs (macOS), smoke-tests in a fresh process, writes `inventory.json` then the `active.json` pointer. `bundle_env.configure_bundle_environment` verifies the pointer/inventory and appends the generation to `sys.path` at process start; the UI restarts the engine after install.

**Tech Stack:** Python 3.12 (FastAPI, SQLite, pytest), uv 0.11.28, React 19 + TypeScript (vitest), Tauri 2, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-22-ml-runtime-auto-install-design.md`

## Global Constraints

- Interpreter stays the bundled Python 3.12 (`requires-python = "==3.12.*"`); never a system Python.
- Every downloaded requirement is `--require-hashes --no-deps --only-binary :all:`; no source builds on the user's machine.
- Install root: macOS `~/Library/Application Support/app.frameflow.desktop/ml-runtime/`; Windows `%LOCALAPPDATA%\app.frameflow.desktop\ml-runtime\`. Never inside the app bundle; never follows a custom `models_dir`.
- Generations are never reused, renamed over, or deleted while loaded; GC only at engine start (before loading).
- Loader uses `sys.path.append` (never `site.addsitedir`); a generation containing any `.pth` file is rejected.
- No hot-loading: after install the engine restarts.
- Nothing downloads without the owner pressing **Install**; **Later** re-prompts on the next launch while the runtime is `missing`/`mismatch`/`damaged`.
- Tests never touch the network or real ML packages (existing repo rule); `uv` is faked.
- `uv` pin: version `0.11.28`, license `MIT OR Apache-2.0`, source `https://github.com/astral-sh/uv/releases/tag/0.11.28`.
- Release `v1.0.0` is tagged only after the CI install + smoke step passes on both runners and the owner's manual check passes.

## Review Focus

1. Engine started with an `active.json` written by an older build (different `lock_id`) → status `mismatch`, nothing appended to `sys.path`, dialog offers install. Test in Task 3.
2. Install cancelled or crashed mid-`uv` → no `active.json` change, half generation removed by GC at next start. Test in Task 5.
3. A file under the active generation is deleted or truncated after install → `damaged`, not loaded. Test in Task 3.
4. Owner presses **Later**, then relaunches → dialog shows again; within the same launch it stays closed. Test in Task 7.
5. Full-profile or dev build (no `runtime/ml/manifest.json`) → status `not_needed`, no dialog entry, no install endpoint effect. Tests in Tasks 3 and 6.

---

## File Structure

| File | Responsibility |
|---|---|
| `packaging/pins/uv.json` (new) | Pinned `uv` per target |
| `packaging/scripts/fetch_pinned.py`, `build_runtime.py`, `verify_bundle.py` | Stage `uv`; produce and verify `runtime/ml/` |
| `packaging/scripts/ml_lock.py` (new) | Pure functions: split base/full requirement sets, sizes from `uv.lock`, ML manifest |
| `engine/frameflow/ml_runtime/__init__.py` (new) | Package marker |
| `engine/frameflow/ml_runtime/layout.py` (new) | Bundled ML manifest model, store paths, pointer/inventory read-write, GC |
| `engine/frameflow/ml_runtime/loader.py` (new) | Verify + `sys.path.append` + Windows DLL handles; process-wide `LOAD_RESULT`; import-failure flag |
| `engine/frameflow/ml_runtime/signing.py` (new) | `adhoc_sign_unsigned_macho` (moved from build_runtime, re-exported there) |
| `engine/frameflow/ml_runtime/smoke.py` (new) | `python -m frameflow.ml_runtime.smoke` child-process import + functional smoke |
| `engine/frameflow/ml_runtime/install.py` (new) | `install_runtime(...)` — the whole install transaction |
| `engine/frameflow/ml_runtime/handler.py` (new) | `RuntimeInstallHandler`, idempotent enqueue, recovery/GC hook |
| `engine/frameflow/ml_runtime/status.py` (new) | `runtime_status(...)` state machine for the API |
| `engine/frameflow/api/routes/runtime.py` (new) | `GET /runtime/ml`, `POST /runtime/ml/install` |
| `engine/frameflow/db/migrations/0011_runtime_install_job.sql` (new) | Rebuild `jobs` with `runtime_install` |
| `engine/frameflow/bundle_env.py`, `domain/enums.py`, `domain/job.py`, `db/migrate.py`, `media/setup.py`, `diagnostics.py`, `media/extraction/backends/__init__.py`, `providers/tts_f5.py`, `__main__.py`, `api/app.py` | Wiring |
| `apps/desktop/src/features/settings/{api.ts,ModelOnboarding.tsx,ModelsSection.tsx,MlRuntimeRow.tsx}` | UI |
| `.github/workflows/release.yml`, `.github/workflows/windows-build.yml` | CI install + smoke gate |
| `README.md`, `docs/phase-1-operations.md` | Docs |

---

### Task 1: Pin and stage `uv`

**Files:**
- Create: `packaging/pins/uv.json`
- Modify: `packaging/scripts/fetch_pinned.py:95-100` (names), `packaging/scripts/build_runtime.py:238-243` (names), `packaging/scripts/verify_bundle.py:90-91` (names)
- Test: `tests/packaging/test_pins.py`, `tests/packaging/test_verify_bundle.py`

**Interfaces:**
- Produces: `resources/tools/uv` (macOS) / `resources/tools/uv.exe` (Windows); pin name `"uv"` included in every `load_pins` call that loads `"yt-dlp"`.

- [ ] **Step 1: Write failing tests**

```python
def test_uv_pin_loads_for_both_targets(repo_pins):
    for target, dest, member, sha in [
        ("aarch64-apple-darwin", "tools/uv", "uv-aarch64-apple-darwin/uv",
         "0e71bad1f36bc9762cdecef1932f68ea3db541e45495c60dd474e1c860e21edf"),
        ("x86_64-pc-windows-msvc", "tools/uv.exe", "uv.exe",
         "533fe4044bc50b05ac89f4d07925597fdb5285369724e8986ecab356818f09ee"),
    ]:
        [a] = load_pins(repo_pins, target, names=("uv",))
        assert (a.version, a.kind, a.files[0].dest, a.files[0].archive_member, a.files[0].sha256) == (
            "0.11.28", "archive", dest, member, sha)
```
In `test_verify_bundle.py`: a resources fixture missing `tools/uv` reports `"tools/uv: missing"` (macOS target).

- [ ] **Step 2: Run** `uv run --extra dev pytest tests/packaging -k "uv" -v` → FAIL (`uv: cannot read`).

- [ ] **Step 3: Create `packaging/pins/uv.json`** with archive pins:
  - macOS: url `https://github.com/astral-sh/uv/releases/download/0.11.28/uv-aarch64-apple-darwin.tar.gz`, sha256 `33540eb7c883ab857eff79bd5ac2aa31fe27b595abecb4a9c003a2c998447232`, file dest `tools/uv`, member `uv-aarch64-apple-darwin/uv`, sha `0e71bad1…21edf`.
  - Windows: url `…/uv-x86_64-pc-windows-msvc.zip`, sha256 `0a23463216d09c6a72ff80ef5dc5a795f07dc1575cb84d24596c2f124a441b7b`, dest `tools/uv.exe`, member `uv.exe`, sha `533fe404…09ee`.
  Add `"uv"` after `"yt-dlp"` in the three `names` tuples. `extract_members` already handles tar archives (`pins.py:309`).

- [ ] **Step 4: Run** `uv run --extra dev pytest tests/packaging -v` → PASS.

- [ ] **Step 5: Commit** `build: pin and bundle uv 0.11.28`

---

### Task 2: Build the per-target ML lock, wheels and manifest

**Files:**
- Create: `packaging/scripts/ml_lock.py`
- Modify: `packaging/scripts/build_runtime.py` (call it when `config.extras` lacks the ML extras), `packaging/scripts/verify_bundle.py` (check `runtime/ml/`)
- Test: `tests/packaging/test_ml_lock.py`, `tests/packaging/test_verify_bundle.py`

**Interfaces:**
- Produces (`ml_lock.py`):
  - `ML_EXTRAS = ("ocr", "asr", "separation", "tts-local")`
  - `ML_IMPORTS = ("rapidocr_onnxruntime", "onnxruntime", "faster_whisper", "ctranslate2", "torch", "torchaudio", "f5_tts")`
  - `class LockSplitError(ValueError)`
  - `parse_requirements(text: str) -> dict[str, Requirement]` where `Requirement(name: str, version: str, marker: str, hashes: frozenset[str], line: str)`; name is PEP 503-normalised.
  - `split_ml_requirements(base_text: str, full_text: str, *, exclude: Collection[str], target: str) -> str`
  - `wheel_sizes(uv_lock_text: str) -> dict[str, int]` (sha256 → size from `[[package]] wheels`)
  - `ml_manifest(*, target: str, lock_text: str, wheels: Mapping[str, str], download_bytes: int) -> dict[str, object]` (adds `installed_bytes = download_bytes * INSTALLED_PER_DOWNLOAD`, `INSTALLED_PER_DOWNLOAD = 3`, an estimate: wheels are zip-compressed)
- Files written: `resources/runtime/ml/requirements.lock.txt`, `resources/runtime/ml/wheels/*.whl`, `resources/runtime/ml/manifest.json` with keys `schema_version` (1), `target`, `python_abi` (`"cp312"`), `lock_id`, `lock_file` (`"requirements.lock.txt"`), `wheels` ({filename: sha256}), `imports` (`ML_IMPORTS`), `download_bytes`, `installed_bytes`.

- [ ] **Step 1: Write failing tests**

```python
T = "aarch64-apple-darwin"

def test_split_keeps_only_ml_lines_and_rejects_drift():
    base = 'fastapi==0.115.0 ; python_version >= "3.12" \\\n    --hash=sha256:aa\n'
    full = base + 'torch==2.15.0 \\\n    --hash=sha256:bb\n'
    assert "torch==2.15.0" in split_ml_requirements(base, full, exclude=(), target=T)
    assert "fastapi" not in split_ml_requirements(base, full, exclude=(), target=T)
    drift = full.replace("fastapi==0.115.0", "fastapi==0.116.0")
    with pytest.raises(LockSplitError, match="fastapi"):
        split_ml_requirements(base, drift, exclude=(), target=T)

def test_split_excludes_source_build_packages_and_requires_hashes():
    full = 'encodec==0.1.1 \\\n    --hash=sha256:cc\nnumpy==2.3.0\n'
    with pytest.raises(LockSplitError, match="numpy"):  # unhashed
        split_ml_requirements("", full, exclude=("encodec",), target=T)

def test_split_rejects_cuda_packages_for_target():
    linux_only = 'nvidia-cudnn-cu13==9.0 ; sys_platform == "linux" \\\n    --hash=sha256:dd\n'
    assert "nvidia" in split_ml_requirements("", linux_only, exclude=(), target=T)  # marker false: kept, uv skips it
    everywhere = 'nvidia-cudnn-cu13==9.0 \\\n    --hash=sha256:dd\n'
    with pytest.raises(LockSplitError, match="CUDA"):
        split_ml_requirements("", everywhere, exclude=(), target=T)

def test_lock_id_changes_with_lock_or_wheels():
    a = ml_manifest(target="aarch64-apple-darwin", lock_text="x", wheels={"w.whl": "11"}, download_bytes=1)
    b = ml_manifest(target="aarch64-apple-darwin", lock_text="x", wheels={"w.whl": "12"}, download_bytes=1)
    assert a["lock_id"] != b["lock_id"] and len(a["lock_id"]) == 64
```
`verify_bundle` tests: a manifest whose wheel hash differs → `"runtime/ml/wheels/<name>: sha256 mismatch"`; an unhashed lock line → `"runtime/ml/requirements.lock.txt: unhashed"`.

- [ ] **Step 2: Run** `uv run --extra dev pytest tests/packaging/test_ml_lock.py -v` → FAIL (module missing).

- [ ] **Step 3: Implement `ml_lock.py`**; `lock_id = sha256(lock_text.encode() + b"\0" + json.dumps(sorted(wheels.items())).encode())`. Exact-identity rule: every base requirement must exist in full with equal `(version, marker, hashes)`; result = full lines whose name is not in base and not in `exclude`, in original order. Use `packaging.markers.Marker` (add `packaging` to the dev extra if not present) evaluated with `{"sys_platform": "darwin"|"win32", "platform_system": "Darwin"|"Windows", "platform_machine": "arm64"|"AMD64"}` for the CUDA check.

- [ ] **Step 4: Wire into `build_runtime.build_runtime`** after the base install, only when `not set(ML_EXTRAS) <= set(config.extras)`:
  1. export the full set (`uv export --frozen --no-dev --no-emit-project` + `--extra` for each of `ML_EXTRAS`) and split it against the base `requirements` text with `exclude=SOURCE_BUILD_PACKAGES`, `target=target`;
  2. for each `SOURCE_BUILD_PACKAGES` entry, read its `sdist = { url, hash }` from `uv.lock`, download with `pins.download_verified`, and run `uv build --wheel --build-constraints <source-build-constraints.txt> --out-dir resources/runtime/ml/wheels <sdist>` (the same `SOURCE_BUILD_CONSTRAINTS` the base build uses);
  3. write the lock and `ml_manifest(...)` with `download_bytes = sum(max(size of each hash listed on the line))` using `wheel_sizes(uv.lock)`.
  `packaging` is already in `uv.lock`; use `packaging.markers.Marker` for the CUDA check (add it to the `dev` extra if `uv run --extra dev python -c "import packaging"` fails).

- [ ] **Step 5: Extend `verify_resources`**: if `runtime/ml/manifest.json` exists → schema 1, target matches, lock hashed (`check_requirements_hashed`), each wheel's sha matches, `lock_id` recomputes. Absent → fine (full profile).

- [ ] **Step 6: Run** `uv run --extra dev pytest tests/packaging -v` → PASS. Then on macOS: `make bundle-runtime TARGET=aarch64-apple-darwin` and confirm `apps/desktop/src-tauri/resources/runtime/ml/manifest.json` exists, its lock has no `nvidia-` lines, and both wheels are present.

- [ ] **Step 7: Commit** `build: emit hash-pinned ML lock and wheels for minimal runtime`

---

### Task 3: Engine store, verification and loader

**Files:**
- Create: `engine/frameflow/ml_runtime/{__init__,layout,loader}.py`
- Modify: `engine/frameflow/bundle_env.py:95-98`
- Test: `tests/engine/test_ml_runtime_store.py`, `tests/packaging/test_bundle_env.py`

**Interfaces:**
- Produces (`layout.py`):
  - `class BundledMl(BaseModel)`: `schema_version: Literal[1]`, `target: str`, `python_abi: str`, `lock_id: str`, `lock_file: str`, `wheels: dict[str, str]`, `imports: list[str]`, `download_bytes: int`, `installed_bytes: int`, plus `bundle_dir: Path` (excluded from JSON); `load_bundled_ml(bundle_dir: Path) -> BundledMl | None` (None when `manifest.json` absent; `ValueError` when invalid).
  - `class ActivePointer(BaseModel)`: `schema_version: Literal[1]`, `lock_id: str`, `generation: str`, `inventory_sha256: str`, `packages: dict[str, str]`, `installed_at: str`.
  - `class RuntimeStore`: `__init__(self, root: Path)`; properties `generations_dir`, `pointer_path`; `read_pointer() -> ActivePointer | None`; `new_generation(lock_id: str) -> Path` (`<lock_id[:16]>-<n>`, smallest unused n ≥ 1, created empty); `write_inventory(generation: Path) -> str` (returns sha256 of the written `inventory.json`); `activate(pointer: ActivePointer) -> None` (temp file in root + fsync + `os.replace` + fsync dir where supported); `collect_garbage() -> list[Path]` (delete every generation not named by the pointer and every `.staging*`).
  - `verify_generation(store: RuntimeStore, pointer: ActivePointer) -> str | None` → `None` if OK, else a reason string. Checks, in order: generation dir exists; sha256(`inventory.json`) == `pointer.inventory_sha256`; JSON `{"schema_version":1,"files":[{"path","size","sha256"}]}` with unique, relative, non-escaping paths; every file exists with that size; no file with suffix in `{".py",".pyd",".so",".dylib",".pth"}` exists that is not listed; no `.pth` anywhere.
- Produces (`loader.py`):
  - `@dataclass class LoadResult`: `state: Literal["not_needed","loaded","missing","mismatch","damaged"]`, `bundle: BundledMl | None`, `store: RuntimeStore | None`, `pointer: ActivePointer | None`, `reason: str | None`. `bundle` and `store` are set whenever a bundled ML manifest exists, whatever the state.
  - `LOAD_RESULT: LoadResult` (module global, default `not_needed`), `IMPORT_FAILURE: str | None` (module global).
  - `load_ml_runtime(bundle_dir: Path, root: Path) -> LoadResult` — runs GC, verifies, on success `sys.path.append(<generation>/site-packages)` and (Windows) `os.add_dll_directory` for existing `torch/lib`, `torchaudio/lib`, `ctranslate2`, `onnxruntime/capi` under it, keeping each handle in module-level `_DLL_HANDLES: list[object]`; sets and returns `LOAD_RESULT`.
  - `report_import_failure(detail: str) -> None` sets `IMPORT_FAILURE` only when `LOAD_RESULT.state == "loaded"`.
- `bundle_env.configure_bundle_environment`: compute `ml_root = default_models.parent / "ml-runtime"` (Windows `%LOCALAPPDATA%\app.frameflow.desktop\ml-runtime`, macOS `app_root/ml-runtime`), set env `FRAMEFLOW_ML_RUNTIME_DIR`, and call `load_ml_runtime(root / "runtime/ml", ml_root)` before returning. Must run before any ML import (it already runs first in `sidecar.main` and `__main__.main`).

- [ ] **Step 1: Write failing tests** (`test_ml_runtime_store.py`, using `tmp_path` and a fake bundle written by a helper `make_bundle(tmp_path, lock_id="a"*64)`):
  - `test_no_bundle_is_not_needed`: no manifest → `state == "not_needed"`, `sys.path` unchanged.
  - `test_missing_when_no_pointer`.
  - `test_loaded_appends_site_packages_last` (pointer + inventory valid → `sys.path[-1] == str(gen/"site-packages")`; restore `sys.path` in a fixture).
  - `test_mismatch_when_pointer_names_other_lock` (Review Focus 1).
  - `test_damaged_on_deleted_file`, `test_damaged_on_truncated_file`, `test_damaged_on_extra_native_file`, `test_damaged_on_pth_file`, `test_damaged_on_tampered_inventory` (inventory edited, pointer hash unchanged) — Review Focus 3.
  - `test_gc_removes_unpointed_generations_and_staging` — Review Focus 2.
  - `test_new_generation_never_reuses_names` (create `aaaa…-1`, delete pointer → next is `-2` while `-1` exists).
  - `test_dll_handles_retained_on_windows` (monkeypatch `os.add_dll_directory` to return sentinel objects and `platform.system` → `"Windows"`; assert `_DLL_HANDLES` holds them after `load_ml_runtime` returns).
  - In `tests/packaging/test_bundle_env.py`: `FRAMEFLOW_ML_RUNTIME_DIR` is `<LOCALAPPDATA>/app.frameflow.desktop/ml-runtime` on Windows and `<app_data>/ml-runtime` on macOS (monkeypatched `platform.system`).

- [ ] **Step 2: Run** `uv run --extra dev pytest tests/engine/test_ml_runtime_store.py tests/packaging/test_bundle_env.py -v` → FAIL.
- [ ] **Step 3: Implement** `layout.py`, `loader.py`, the `bundle_env` change.
- [ ] **Step 4: Run** the same command → PASS; then `make engine-lint engine-typecheck`.
- [ ] **Step 5: Commit** `feat(engine): verify and load the installed ML runtime at start-up`

---

### Task 4: `runtime_install` job kind and migration 0011

**Files:**
- Create: `engine/frameflow/db/migrations/0011_runtime_install_job.sql`
- Modify: `engine/frameflow/db/migrate.py:7` (`SCHEMA_VERSION = 11`), `engine/frameflow/domain/enums.py:130`, `engine/frameflow/domain/job.py:43-48`, `apps/desktop/src/features/jobs/states.ts:42`
- Test: `tests/engine/test_db_migrations.py`, `tests/engine/test_domain_models.py`

**Interfaces:**
- Produces: `JobKind.runtime_install = "runtime_install"`; project-less and source-less allowed for it.

- [ ] **Step 1: Failing tests**: migrating a v10 DB that holds one `model_install` job to v11 keeps the row (all columns incl. `input_json`) and accepts inserting a `runtime_install` job with `project_id`/`source_video_id` NULL; `Job(kind="runtime_install", project_id=None, source_video_id=None, …)` validates; `PRAGMA foreign_key_check` empty; indexes `jobs_queue` and `jobs_source` exist after migration.
- [ ] **Step 2: Run** `uv run --extra dev pytest tests/engine/test_db_migrations.py tests/engine/test_domain_models.py -v` → FAIL.
- [ ] **Step 3: Write the migration**: first line `-- frameflow:foreign-keys-off`; `CREATE TABLE jobs_v11(...)` identical to `jobs` in `0001_core.sql:53-66` plus `input_json TEXT NULL CHECK (input_json IS NULL OR json_valid(input_json))` (from `0005`), with `'runtime_install'` added to the kind list and both project-less/source-less lists; `INSERT INTO jobs_v11 SELECT * …` with an explicit column list; `DROP TABLE jobs; ALTER TABLE jobs_v11 RENAME TO jobs;` recreate `jobs_queue ON jobs(state,queue_position)` (`0001_core.sql:67`) and `jobs_source ON jobs(source_video_id,created_at)` (`0004_sources.sql:39`). Follow `0007_local_providers.sql` for style. Update enum, validator, UI label `runtime_install: "Local libraries install"`.
- [ ] **Step 4: Run** tests → PASS; `make api-types` (JobKind enum changes the schema) and commit regenerated files.
- [ ] **Step 5: Commit** `feat(db): add runtime_install job kind`

---

### Task 5: Install transaction, smoke test, handler

**Files:**
- Create: `engine/frameflow/ml_runtime/{signing,smoke,install,handler}.py`
- Modify: `packaging/scripts/build_runtime.py:155-185` (re-export `adhoc_sign_unsigned_macho` from `frameflow.ml_runtime.signing`), `engine/frameflow/media/setup.py` (register handler + recovery hook), `engine/frameflow/__main__.py` (CLI `ml-runtime install|status`)
- Test: `tests/engine/test_ml_runtime_install.py`, `tests/engine/test_cli.py`

**Interfaces:**
- Consumes: Task 3 `BundledMl`, `RuntimeStore`, `ActivePointer`; Task 4 `JobKind.runtime_install`.
- Produces:
  - `Runner = Callable[[list[str], dict[str, str]], subprocess.CompletedProcess[bytes]]`
  - `class RuntimeInstallFailed(FrameFlowError)` with codes for `INSUFFICIENT_DISK`, `DOWNLOAD_FAILED`, `SIGNING_FAILED`, `SMOKE_FAILED` (reuse `ErrorCode` entries if equivalents exist; otherwise add `RUNTIME_INSTALL_FAILED` with the reason in the message).
  - Preflight rule from the spec: free bytes on the store root's volume ≥ `(installed_bytes + download_bytes) * 1.2`.
  - `install_runtime(bundle: BundledMl, store: RuntimeStore, *, python: Path, uv: Path, run: Runner, progress: Callable[[float, str], None], sign: Callable[[Path], list[Path]] | None, free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free, clock: Callable[[], str]) -> ActivePointer`
    Steps and progress: preflight (0.02, "Checking disk space") → `uv pip install --python <python> --target <gen>/site-packages --require-hashes --no-deps --only-binary :all: --no-cache --no-config -r <lock>` (0.05→0.80, "Downloading libraries") → `uv pip install --python <python> --target <same> --no-index --no-deps --no-config <wheels…>` → `sign(gen)` when not None (0.85, "Signing libraries") → smoke `[python, "-I", "-B", "-X", "utf8", "-m", "frameflow.ml_runtime.smoke", str(site_packages), json.dumps(bundle.imports)]` must exit 0 (0.90, "Verifying libraries") → `write_inventory` → `store.activate(...)` with `packages` from `importlib.metadata`-style scan of `*.dist-info/METADATA` names/versions (0.98, "Finishing"). Env for every call: `os.environ` minus keys starting with `UV_`, plus `UV_PYTHON_DOWNLOADS=never`. On any exception the generation directory is removed before re-raising and the pointer is untouched.
  - `smoke.main(argv: list[str]) -> int`: append argv[0] to `sys.path` (and DLL dirs exactly as `loader` does — import the helper from `loader`), import each name, then `onnxruntime.get_available_providers()`, `torch.zeros(1)`, `import ctranslate2`; exit 0, else print the failing name and exit 1; also exit 1 if any `.pth` exists under the path.
  - `RuntimeInstallHandler(bundle_provider: Callable[[], tuple[BundledMl, RuntimeStore] | None])`: `__call__(ctx) -> HandlerOutcome`; `run = lambda argv, env: ctx.run_subprocess(argv, env=env, timeout_s=3600)`; `sign = adhoc_sign_unsigned_macho if platform.system() == "Darwin" else None`; `python = Path(sys.executable)`; `uv = Path(os.environ["FRAMEFLOW_BUNDLED_TOOLS_DIR"]) / ("uv.exe" if windows else "uv")`.
  - `enqueue_runtime_install(tx: Transaction, bundle: BundledMl) -> Job` (idempotent on `input_snapshot_hash = sha256_json({"lock_id": bundle.lock_id})`), `active_runtime_install_job(conn) -> Job | None`.
  - Recovery hook `collect_runtime_garbage(ctx)` registered in `RECOVERY_HOOKS` (calls `store.collect_garbage()` when a store exists).
  - CLI: `frameflow ml-runtime install` (runs `install_runtime` with a `subprocess.run` runner, prints JSON pointer, exit 0/1) and `frameflow ml-runtime status` (prints `{"state": LOAD_RESULT.state, "reason": …}`, exit 0 only when `loaded` or `not_needed`).

- [ ] **Step 1: Failing tests** with a fake runner that records argv/env and creates files in `--target` (e.g. `torch/__init__.py`, `torch-2.15.0.dist-info/METADATA`), a fake `sign`, and `free_bytes` stubs:
  - `test_install_writes_inventory_then_pointer_and_loads_after_restart` (then `load_ml_runtime` → `loaded`).
  - `test_insufficient_disk_fails_before_running_uv`.
  - `test_uv_failure_leaves_pointer_and_removes_generation`; `test_cancel_mid_uv_same` (runner raises `JobCancelled`) — Review Focus 2.
  - `test_smoke_failure_is_not_activated`.
  - `test_uv_env_scrubbed_and_flags_exact` (asserts `--require-hashes`, `--no-deps`, `--only-binary :all:`, `--no-config`, no `UV_INDEX_URL` passed through).
  - `test_signing_called_on_darwin_only`.
  - `test_enqueue_is_idempotent` and `test_handler_fails_cleanly_without_bundle`.
  - `test_cli_ml_runtime_status_not_needed_in_dev`.
- [ ] **Step 2: Run** `uv run --extra dev pytest tests/engine/test_ml_runtime_install.py tests/engine/test_cli.py -v` → FAIL.
- [ ] **Step 3: Implement**; move `MACHO_MAGICS`/`adhoc_sign_unsigned_macho` to `signing.py` and import them in `build_runtime.py` so `tests/packaging/test_build_runtime.py` still passes unchanged.
- [ ] **Step 4: Run** `make engine-test packaging-test engine-lint engine-typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(engine): runtime_install job installs the ML runtime`

---

### Task 6: API, status, diagnostics, import-failure reporting

**Files:**
- Create: `engine/frameflow/ml_runtime/status.py`, `engine/frameflow/api/routes/runtime.py`
- Modify: `engine/frameflow/api/app.py` (include router), `engine/frameflow/diagnostics.py:201-230`, `engine/frameflow/media/extraction/backends/__init__.py:103-105`, `engine/frameflow/providers/tts_f5.py:252`
- Test: `tests/engine/test_api_ml_runtime.py`, `tests/engine/test_diagnostics.py`

**Interfaces:**
- Produces:
  - `MlRuntimeState = Literal["not_needed","missing","installing","restart_required","installed","mismatch","damaged"]`
  - `class MlRuntimeView(ApiModel)`: `state: MlRuntimeState`, `job_id: str | None`, `download_bytes: int | None`, `detail: str | None`, `other_jobs_active: bool`.
  - `runtime_status(load: LoadResult, *, import_failure: str | None, active_job: Job | None, other_jobs_active: bool) -> MlRuntimeView` — precedence: `not_needed` (no bundle) → `installing` (active job) → `damaged` (load damaged, or loaded with import failure) → `installed` (loaded) → `restart_required` → `mismatch` → `missing`. For the last three it re-reads the store **on every call**: `pointer = load.store.read_pointer()` (`load.store`/`load.bundle` are set by `load_ml_runtime` even when the state is `missing`/`mismatch`); `restart_required` when `pointer.lock_id == load.bundle.lock_id` and `verify_generation(load.store, pointer) is None`; `mismatch` when a pointer exists for another `lock_id`; else `missing`. Test: start with `LOAD_RESULT.state == "missing"`, run a fake install that writes a valid pointer, then `GET /runtime/ml` returns `restart_required` without restarting.
  - `GET /runtime/ml` → `MlRuntimeView`; `POST /runtime/ml/install` → 202 `MlRuntimeView` with `job_id` (idempotent), 200 when state is `installed`/`restart_required`, 409 `CONFLICT`-style error when `not_needed`.
  - Diagnostics: when state ∈ {missing, mismatch, damaged}, emit one issue `BACKEND_UNAVAILABLE` area `runtime`, severity `warning`, message `"Local processing libraries are not installed."` (or `"…are damaged."`), action `"Install them in Settings → Models."`, and suppress the three per-area "library not installed" issues.
  - `POST /runtime/ml/verify` → `MlRuntimeVerifyResult(ok: bool, detail: str | None, checked_files: int)`: full SHA-256 re-check of every inventory entry of the active generation (`layout.verify_generation_hashes(store, pointer) -> str | None`, added to `layout.py`); a failure also sets `IMPORT_FAILURE`-equivalent damage so `GET /runtime/ml` reports `damaged`. Runs synchronously (a few thousand files; acceptable for an explicit user action).
  - `BackendRegistry._build` and the F5 `ImportError` path call `loader.report_import_failure(area)` before raising.
- [ ] **Step 1: Failing tests**: each precedence branch of `runtime_status`; `/runtime/ml/verify` returns `ok: false` and flips status to `damaged` when one byte of an inventoried file changes with size unchanged; route idempotency (two POSTs → same `job_id`); `not_needed` POST rejected (Review Focus 5); diagnostics collapse; an `ImportError` in a registered factory while `LOAD_RESULT.state == "loaded"` makes `GET /runtime/ml` return `damaged`.
- [ ] **Step 2: Run** `uv run --extra dev pytest tests/engine/test_api_ml_runtime.py tests/engine/test_diagnostics.py -v` → FAIL.
- [ ] **Step 3: Implement**; route functions are sync `def` with `ERROR_RESPONSES` like `api/routes/tools.py`; `other_jobs_active` = any job in `queued`/`running` other than the runtime install.
- [ ] **Step 4: Run** `make engine-test api-types` then `make api-types-check` → PASS (commit regenerated `openapi.json`/`schema.d.ts`).
- [ ] **Step 5: Commit** `feat(api): expose ML runtime status and install`

---

### Task 7: UI — consent dialog, Settings row, restart

**Files:**
- Create: `apps/desktop/src/features/settings/MlRuntimeRow.tsx`
- Modify: `apps/desktop/src/features/settings/api.ts`, `ModelOnboarding.tsx`, `ModelsSection.tsx`, the Diagnostics page component under `apps/desktop/src/features/diagnostics/`
- Test: `tests/ui/features/settings/ml-runtime.test.tsx`

**Interfaces:**
- Consumes: Task 6 `MlRuntimeView` (via generated `@/lib/api/types`), `RestartEngineButton` and `useConnectionStore().restartEngine` (`apps/desktop/src/app/SidecarGate.tsx:89,103`).
- Produces: `getMlRuntime(api: ApiLike): Promise<MlRuntimeView>`, `installMlRuntime(api: ApiLike): Promise<MlRuntimeView>`, `verifyMlRuntime(api: ApiLike): Promise<MlRuntimeVerifyResult>`.

Behaviour:
- Dialog opens when (existing model condition) **or** runtime state ∈ {missing, mismatch, damaged}. The runtime item is listed first: "Local processing libraries — about N GB download" (`download_bytes` formatted with the existing size formatter). **Install** calls `installMlRuntime` then the existing model installs. **Later** closes for this launch: runtime dismissal is React state only; `localStorage[CONSENT_KEY]` still governs only the model part (when only models are missing and the key is `"seen"`, behaviour is unchanged).
- Track the runtime job with the existing `useJobEntries`/`useJobEnds`. On completion: if `other_jobs_active` is false, call `restartEngine()` and notify "Local processing libraries installed. Restarting the engine…"; otherwise notify with a `RestartEngineButton` ("Restart to finish") and show the same in the Settings row. On failure: error notification "Local processing libraries could not be installed. Open Settings → Models to retry."
- Diagnostics page (`apps/desktop/src/features/diagnostics/`): a "Verify local processing libraries" button (shown when state is `installed` or `damaged`) that calls `verifyMlRuntime(api)` and shows "All N files match." or the returned detail.
- Settings → Models: `MlRuntimeRow` above the models list: status text per state, button **Install** (missing/mismatch), **Reinstall** (damaged), `RestartEngineButton` (restart_required), progress while installing, hidden when `not_needed`.

- [ ] **Step 1: Failing tests**: dialog shows runtime item when `missing`; **Install** posts `/runtime/ml/install` before model installs; **Later** hides it and a re-mount (new launch) shows it again even with `CONSENT_KEY === "seen"` (Review Focus 4); `not_needed` shows no runtime item and no row (Review Focus 5); job completion with `other_jobs_active: false` calls `restartEngine` once; Settings row buttons per state.
- [ ] **Step 2: Run** `pnpm --filter desktop test -- ml-runtime` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `make ui-typecheck ui-lint ui-test` → PASS.
- [ ] **Step 5: Commit** `feat(ui): install local processing libraries from the first-launch dialog`

---

### Task 8: CI install + smoke gate, docs, README

**Files:**
- Modify: `.github/workflows/release.yml`, `.github/workflows/windows-build.yml`, `docs/phase-1-operations.md`, `README.md` (already rewritten, uncommitted), `.node-version` (already changed)

- [ ] **Step 1:** In both workflows, after the bundle is built and verified, add a step "Install and smoke-test ML runtime" that runs the bundled interpreter against a temp app data dir:
  - macOS: `R=apps/desktop/src-tauri/resources; P=$R/runtime/python/bin/python3; export FRAMEFLOW_RESOURCES=$R FRAMEFLOW_APP_DATA=$RUNNER_TEMP/ff-appdata; "$P" -I -B -X utf8 -m frameflow ml-runtime install && "$P" -I -B -X utf8 -m frameflow ml-runtime status`
  - Windows (pwsh): same with `runtime\python\python.exe` and `$env:LOCALAPPDATA` pointed at `$env:RUNNER_TEMP\ff-local` so the runner's real profile is untouched.
  Start the step with `test -f "$R/runtime/manifest.json" && test -f "$R/runtime/ml/manifest.json"` (pwsh: `Test-Path … -PathType Leaf` or `throw`) so a missing resource tree fails with its path. `status` must print `"state": "loaded"` (it runs in a fresh process, so this proves the loader, DLL handling and signing). The step must run **before** the ZIP/DMG is packed so the temp install never enters the artifact (it lives outside `resources` anyway).
- [ ] **Step 2:** Push the branch; watch `FrameFlow Windows installer` (`gh run watch`) and run `release.yml`'s macOS job via a temporary `workflow_dispatch` trigger or the size-comparison workflow. Expected: both smoke steps green. Fix and repeat until green.
- [ ] **Step 3:** Update `docs/phase-1-operations.md` (install location, Reinstall, how to delete `ml-runtime/` to reset) and keep the README's "First launch" paragraph consistent with the shipped behaviour.
- [ ] **Step 4:** `make check` → PASS.
- [ ] **Step 5: Commit** `ci: install and smoke-test the ML runtime before packaging` and `docs: English README and ML runtime operations`.

---

### Task 9: Owner acceptance and release

- [ ] **Step 1:** Owner runs the manual check from the spec's Testing section on macOS and Windows with the CI artifacts (fresh app data → dialog → Install → restart → OCR/ASR/separation/F5 on one sample → relaunch, no dialog → delete `active.json` → dialog returns).
- [ ] **Step 2:** On owner approval: `git tag v1.0.0 && git push origin v1.0.0`; watch the release run; confirm assets on the Releases page.
