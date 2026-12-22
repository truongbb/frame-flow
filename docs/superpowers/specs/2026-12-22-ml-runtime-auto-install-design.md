# ML runtime auto-install — design

Date: 2026-12-22 · Status: draft for approval · Blocks: the `v1.0.0` tag and the English README

## Intent

Release builds now use the **minimal** runtime profile (`packaging/build-config.toml`, `extras = []`):
Windows ≈ 551 MB instead of ≈ 1.16 GB, macOS ≈ 153 MB. That profile ships without the Python
libraries for OCR (`rapidocr-onnxruntime`), ASR (`faster-whisper`), separation
(`torch`/`torchaudio`) and local TTS (`f5-tts` and its dependencies). The first-launch dialog
"Prepare local processing" (`apps/desktop/src/features/settings/ModelOnboarding.tsx`) downloads
model **weights** only (`engine/frameflow/media/models/install.py`), so in a minimal build every
local backend stays `BACKEND_UNAVAILABLE` ("library not installed").

The owner wants the small installer **and** a working app: on first launch the app installs the
missing ML libraries; on later launches it checks them and reuses them, reinstalling only when
they are missing or damaged.

Audience: the owner, on their own macOS (Apple Silicon) and Windows 11 x64 machines. The GitHub
repo is private.

## Goals

- A minimal release build that, after one consented download, has OCR, ASR, separation and F5-TTS
  working exactly as the full (`build-config.ml.toml`) build does.
- The ML library download joins the existing first-launch consent dialog: one dialog, one
  **Install** button for models + libraries; **Later** downloads nothing.
- Later launches detect an installed, intact ML runtime and use it without a prompt.
- Missing, partial or mismatched installs (e.g. after an app update changes the lock) bring the
  dialog back.
- Every downloaded file is hash-checked against a lock produced at build time.

## Non-goals

- Using a Python interpreter already installed on the machine. The bundled Python 3.12 stays the
  only interpreter (`requires-python = "==3.12.*"`; compiled wheels are ABI-specific; the
  interpreter is a few tens of MB, the libraries are the bulk).
- GPU/CUDA builds of torch. On macOS/Windows the lock resolves to PyPI's CPU wheels (CUDA
  packages are Linux-only markers in `uv.lock`); the build asserts this.
- Linux, Intel macOS, Windows ARM.
- Code signing / notarisation of the app (the app is still unsigned).
- Removing the full ML build profile; `build-config.ml.toml` stays for local builds and fallback.

## Anti-goals (failure even if it "works")

- Writing into the app bundle / install directory (read-only on macOS, signed, replaced on update).
- Installing anything without the owner pressing **Install**.
- Resolving versions on the user's machine (no unpinned `pip install`, no source builds there).
- A half-installed runtime that the engine treats as usable.
- Breaking dev mode (`uv run` with extras) or the full build profile.

## Constraints found in the code

- The sidecar runs `python -I -B -X utf8 -m frameflow.sidecar` (`bundle_env.py`,
  `runtime_manifest`): isolated mode ignores `PYTHONPATH` and user site-packages, so the engine
  itself must add the install directory to `sys.path`.
- Backend availability is decided by `importlib.util.find_spec(...)`
  (`media/extraction/backends/__init__.py`, `providers/tts_f5.py`); capability probes run in
  `CapabilityProbes.run`.
- `jobs.kind` is constrained by a SQLite `CHECK` (`db/migrations/0001_core.sql:54,64,65`), and
  only `tool_update`/`model_install` may be project-less. A new job kind needs a table-rebuild
  migration (current `SCHEMA_VERSION = 10`).
- Two dependencies are sdist-only and are built from source at build time
  (`SOURCE_BUILD_PACKAGES` in `packaging/scripts/build_runtime.py`: `antlr4-python3-runtime==4.9.3`,
  `encodec==0.1.1`).
- macOS: the build ad-hoc signs unsigned Mach-O files (`adhoc_sign_unsigned_macho`); arm64 code
  must be signed to load.
- The repo is private: the app cannot download GitHub release assets without a token. PyPI is
  public.
- Pinned external binaries already follow a pattern (`packaging/pins/*.json`, `fetch_pinned.py`,
  verified by `verify_bundle.py`).

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Bundle a pinned `uv` binary; ship a hash-pinned, per-target ML lock plus the two pre-built wheels; on consent, a background job runs `uv pip install --require-hashes --no-deps --only-binary :all:` from PyPI into app data. | Public source, no token; reuses job/progress/dialog. Depends on PyPI being reachable at install time; files are the locked hashes, not the exact CI bytes. |
| B | CI builds a per-OS "ML pack" archive and attaches it to the GitHub Release; the app downloads and verifies it. | Exact CI bytes, no `uv`. Private repo ⇒ app needs the owner's GitHub token; +~1 GB per OS per release; more workflow. |
| C | Use a system Python if its version is high enough. | Rejected: ABI-specific wheels, hashes pinned to 3.12, pollutes the system Python, saves almost nothing. |

The owner picked **A**.

## Design

### 1. Build time (packaging)

- **Pin `uv`** as a new `packaging/pins/uv.json` (`kind: archive`, per target, SHA-256 from the
  Astral release), staged to `resources/tools/uv[.exe]`, checked by `verify_bundle.py` like
  yt-dlp. Version: the CI's `0.11.28` unless the builder finds a reason otherwise.
- **ML lock per target** (built on the target host, as today). Export two requirement sets from
  the same `uv.lock`: *base* (current minimal export) and *full* (`--extra ocr --extra asr
  --extra separation --extra tts-local`). Split by exact identity, not by name:
  - every base requirement must appear in the full set with the **same version, markers and
    hashes**; otherwise the build fails (no silent version drift between bundled base and ML set);
  - the ML lock is `full − base` by exact requirement line, minus the two source-build packages;
  - every line carries hashes (`check_requirements_hashed`);
  - evaluated for the target, it must contain no `nvidia-*`/CUDA packages (`uv.lock` gates them on
    `sys_platform == 'linux'`, e.g. torch's `nvidia-cudnn-cu13`), else the build fails.
  Written to `resources/runtime/ml/requirements.lock.txt`.
- **Pre-built wheels**: build `antlr4-python3-runtime` and `encodec` wheels at build time (same
  `--build-constraints` as today) into `resources/runtime/ml/wheels/`, with their SHA-256s.
- **ML manifest** `resources/runtime/ml/manifest.json`: schema version, target, Python ABI
  (`cp312`), `lock_id` (SHA-256 over the lock file and wheel hashes — the install's identity),
  the import names that must resolve (`rapidocr_onnxruntime`, `faster_whisper`, `ctranslate2`,
  `onnxruntime`, `torch`, `torchaudio`, `f5_tts`), and the expected download + installed size.
- The full profile (`build-config.ml.toml`) emits no ML lock; the engine sees the libraries
  already importable and never offers the install.
- `verify_bundle.py` checks the new files (lock hashed, wheels' SHA-256s, `uv` pin).
- **CI proof (release gate):** the release workflow, after building the minimal bundle, runs the
  real install job against PyPI into a temp app-data directory and runs the post-install smoke
  test (section 3 step 4) on both runners. A failure fails the release.

### 2. Install location and loading

- Root (calls by Claude, matching where models already go): macOS
  `~/Library/Application Support/app.frameflow.desktop/ml-runtime/`; Windows
  `%LOCALAPPDATA%\app.frameflow.desktop\ml-runtime\` (local, not Roaming, like the default
  models folder in `bundle_env.py`). It does **not** follow a custom `models_dir`.
- Layout: `<root>/generations/<lock_id[:16]>-<n>/site-packages/` — a new, never-reused directory per
  install; `<root>/active.json` is the pointer (`lock_id`, generation name, package inventory with
  versions, installed-at). The pointer is written (temp file + fsync + atomic replace) only after
  verification. A generation without a pointer to it is garbage.
- **Loading** (`bundle_env.configure_bundle_environment`, before any ML import; the sidecar and CLI
  already call it): if the bundled ML manifest exists and `active.json` names this build's
  `lock_id` and an existing generation, `sys.path.append(<generation>/site-packages)`. Plain
  `append`, not `site.addsitedir`: `.pth` files are not processed, and bundled base packages win.
  Verification rejects a generation that contains any `.pth` file.
- **Garbage collection** runs at engine start, before loading: delete generations other than the
  active one and any staging directories. Nothing that is loaded in a running process is ever
  renamed or deleted (Windows locks loaded DLLs).
- **After install the engine restarts** (no hot-loading): imports that already failed or modules
  that cached a missing library are not trusted. The UI calls the existing `restart_sidecar`
  command (`apps/desktop/src-tauri/src/commands.rs:100`) when the job completes, after the
  current job queue is idle; until then the status shows "Restart to finish".
- **Damaged installs:** at install time the job records a file inventory for the generation
  (`inventory.json`: every file's relative path, size and SHA-256, plus a hash of the inventory
  itself stored in `active.json`). At launch the loader first hashes `inventory.json` and requires
  it to equal the hash in `active.json`, rejecting malformed or duplicate entries; then it checks
  that every listed file exists with
  the recorded size and that no extra `.py`/`.pyd`/`.so`/`.dylib`/`.pth` files appear (`stat`
  only — fast enough for a few thousand files). Any mismatch, or an `ImportError` from an ML
  backend while the pointer is present, sets the status to `damaged`, the runtime is **not** added
  to `sys.path`, and the dialog/Settings offer **Reinstall** (a new generation, switched on
  restart). A full SHA-256 re-check runs from Diagnostics → "Verify local processing libraries".
  Tests cover deleting, truncating and adding files after install.

### 3. Install job

- New job kind `runtime_install`, project-less like `model_install`. Changes together: `JobKind`
  (`domain/enums.py`), project-less validation (`domain/job.py:43-48`), handler registration
  (`media/setup.py`), queue/recovery paths, API schemas, and migration `0011` that rebuilds `jobs`
  to extend the three `CHECK` lists (`db/migrations/0001_core.sql:54,64,65`). Enqueue is
  idempotent: one active job at a time.
- Steps (cancellable, progress over the existing WebSocket):
  1. Preflight: free space on the root's volume ≥ manifest installed size + download size + 20%;
     else fail with a clear message.
  2. `uv pip install --python <bundled python> --target <generation>/site-packages
     --require-hashes --no-deps --only-binary :all: --no-cache -r requirements.lock.txt`, then the
     two local wheels with `--no-index --no-deps`. `UV_*` environment scrubbed,
     `UV_PYTHON_DOWNLOADS=never`, run through `run_cancellable_subprocess`.
  3. macOS: ad-hoc sign every unsigned Mach-O under the generation (same logic as the build's
     `adhoc_sign_unsigned_macho`, moved to a shared module). Signing failure fails the job.
  4. Verify in a **fresh child process** of the bundled Python, with the generation appended
     exactly as the loader does: import every name in the manifest, then a tiny functional smoke
     (onnxruntime session creation, `torch.zeros(1)`, `ctranslate2` import). No `.pth` files.
     On Windows, if torch/onnxruntime/ctranslate2 need `os.add_dll_directory`, the loader adds
     those package `lib` directories before imports and keeps every returned handle in a
     module-level list for the life of the process (a released handle unregisters the directory).
     This step proves it, and a unit test imports an extension from a separate code path after
     configuration.
  5. Write `inventory.json`, then `active.json` (package versions + inventory hash), report
     "Restart to finish".
- Failure, cancel or crash before step 5 leaves `active.json` untouched; the half-built
  generation is removed by GC at next start.
- Progress: `uv` prints no byte counts; the builder picks per-package or phase-level progress.

### 4. API and health

- `GET /models` (or a sibling endpoint, builder's call) reports the ML runtime state and the
  download estimate.
- `POST` to start the install, returning the job, mirroring `installModel`.
- States: `not_needed` (full build or dev), `missing`, `installing` (job id), `restart_required`,
  `installed`, `mismatch` (active install is for another lock, e.g. after an app update),
  `damaged`.
- Diagnostics: a missing runtime shows as one finding with the action "Install local processing
  libraries in Settings → Models" instead of three separate "library not installed" ones.
- Regenerate `openapi.json` / `schema.d.ts` with `make api-types`.

### 5. UI

- `ModelOnboarding.tsx`: when the runtime is `missing` or `mismatch`, show it as the first item in
  the "Prepare local processing" list (name, estimated size) and start it together with the
  missing default models when **Install** is pressed. **Later** starts nothing.
- **Later** closes the dialog for this launch only; it reappears on the next launch while the
  runtime is `missing`/`mismatch`/`damaged` (the owner asked: "check every launch; install if
  missing"). The existing `"seen"` key keeps governing models only.
- The UI adds the runtime status/install contract first, then gates the dialog on models **or**
  runtime and tracks both job kinds.
- Settings → Models gets a "Local processing libraries" row with status and an Install / Reinstall
  button.
- Background progress uses the existing `background-progress` aside.

### 6. Release workflow

- `release.yml` keeps `packaging/build-config.toml` (minimal). The tag `v1.0.0` is pushed only
  after this feature is in the tagged commit, the CI install + smoke step (section 1) passes,
  and the manual check under Testing passes.

## Testing

- Unit: lock subtraction and hashing (`tests/packaging`), manifest validation, `sys.path` loading
  rules (matching/non-matching marker, append order), job state machine (success, cancel,
  hash failure, partial staging cleanup), migration `0011` up from schema 10.
- The install job's `uv` call is faked in tests (no network, no real packages — existing rule).
- Real-install smoke on both CI runners (section 1, release gate).
- Manual, per OS, on the owner's machines with a CI-built minimal artifact: fresh app data →
  dialog lists libraries → Install → engine restarts → OCR, ASR, separation and F5-TTS work
  on one sample video → relaunch: no dialog → delete `active.json` → dialog returns.

## Left to the builder

- Exact endpoint shape and field names; progress granularity; whether to `compileall`.
- Whether the shared ad-hoc signing helper lives in `engine/` or is duplicated from
  `packaging/scripts/`.
- How the dialog shows the size estimate.

## Calls made by Claude (not explicitly decided by the owner)

- Install root: app data on macOS, `%LOCALAPPDATA%` on Windows; not following a custom models folder.
- Never-reused generation directories + `active.json` pointer; GC only at engine start.
- New `runtime_install` job kind + migration rather than overloading `model_install`.
- Engine restart after install instead of hot-loading.
- **Later** re-prompts on every launch while libraries are missing.
- Damage detection at launch is a size/existence check of the recorded inventory; full hash check on demand.
- `uv` version pinned to the CI version `0.11.28`.
- A CI install + smoke step gates the release.
