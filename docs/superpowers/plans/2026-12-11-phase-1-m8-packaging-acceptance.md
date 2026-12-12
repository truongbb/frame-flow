# FrameFlow Phase 1 — M8 Packaging, Diagnostics and Acceptance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the finished FrameFlow code base into installable Mac ARM64 and Windows x64 apps that carry their own Python runtime, pinned FFmpeg and baseline yt-dlp. Add a diagnostics screen, process-tree shutdown and real hardware probes. Then run the phase-1 acceptance runbook on both machines and record every item honestly as observed, partially verified, blocked or unverified.

**Architecture:** Build-time scripts under `packaging/scripts/` (stdlib-only Python) fetch hash-pinned third-party binaries and build the sidecar runtime with the mechanism recorded by Task 0: PyInstaller onedir, or python-build-standalone plus a uv-installed, hash-pinned site-packages. Both branches write the same resource layout plus a `runtime/manifest.json`. The Rust `SidecarConfig::bundled` reads that manifest, so one Rust code path launches either runtime. The engine reuses M2's FFmpeg resolver and adds runtime and integrity reporting on top of it, a pure diagnostics-issue function exposed through the existing `/health` and `/capabilities` routes, a descendant sweep on shutdown (delegating to M2's `kill_process_tree`), a project-relocation CLI and read-only acceptance tooling. Manual steps are written as an exact runbook with evidence paths, and a checker rejects any report that claims more than it shows.

**Tech Stack:** Python 3.12 stdlib (`urllib`, `hashlib`, `tarfile`, `zipfile`), psutil, PyInstaller *or* python-build-standalone + uv (decided by Task 0), Tauri 2 bundler (NSIS on Windows, `.app`/`.dmg` on Mac), Rust stable, React + TypeScript + Vitest/RTL, pytest.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md`: canonical Task 12 (lines 681–692), Task 13 (lines 694–706), Definition of done (line 716), "Contract amendments" (420–490). The feasibility gates come from `docs/superpowers/plans/2026-12-11-phase-1-feasibility.md` ("Measurable gate thresholds", Packaging and Resource rows). Conventions come from `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` ("Shared interfaces for later milestones").

**Prerequisite:** `docs/phase-1-feasibility-results.md` exists and contains one line that starts `Packaging mechanism:` followed by `pyinstaller` or `pbs-uv`, plus the selected OCR/ASR/separation backends and their extras. M2–M7 are merged. If either is missing, Tasks 1–8 can still be implemented and unit-tested, but Task 9 onward stays **blocked**.

## Global Constraints

- Targets: `aarch64-apple-darwin` and `x86_64-pc-windows-msvc` only. Each target is built on its own OS. No cross-compiling, so the build refuses a target other than the host's.
- Python 3.12 (`requires-python = "==3.12.*"`). The bundled interpreter is 3.12.x.
- Every downloaded build input (FFmpeg, yt-dlp, python-build-standalone) is pinned by URL and SHA-256 in `packaging/pins/*.json`. Every Python package is hash-pinned through `uv.lock` / `uv export` with `--hash`. A placeholder or missing hash stops the build.
- The packaged app never uses a global Python or FFmpeg. When `FRAMEFLOW_FFMPEG_DIR` is set, it is authoritative and there is no PATH fallback. Engine code resolves ffmpeg/ffprobe only through M2's `frameflow.media.tools.resolve_ffmpeg_tools` (reconciliation R1) and never spawns `sys.executable`.
- Model weights are never bundled into the app or committed. They live in the user-controlled models directory (`FRAMEFLOW_MODELS_DIR`).
- The yt-dlp baseline ships inside the bundle at `tools/<YTDLP_ASSET_NAMES[sys.platform]>` (`tools/yt-dlp_macos`, `tools/yt-dlp.exe`) and is copied into app data on first launch by M2's `install_baseline_ytdlp`. M8 only sets M2's `FRAMEFLOW_BUNDLED_TOOLS_DIR` to `<resource_dir>/tools` (reconciliation R2).
- Child-process trees are killed only through M2's `frameflow.jobs.subprocess_runner.kill_process_tree` (reconciliation R14); M8 adds no second implementation.
- The Python runtime runs in UTF-8 mode on both targets (`-X utf8` or the PyInstaller `X utf8_mode=1` option).
- M8 adds no backend routes (canonical line 490). It only adds fields to M1's `/health` and `/capabilities` responses.
- Unsigned builds for personal use only. Signing and notarization are documented as future release work, not done.
- Acceptance status words are exactly `observed`, `partially verified`, `blocked`, `unverified` (canonical line 706). Whether an observed result met its expectation goes in a separate `Result` column (`meets`, `does not meet`, `n/a`). No item is ever written as "passed" from an exit code alone.
- Feasibility resource thresholds, used for annotation only and never as a pass: peak process-tree memory ≤ 8 GiB on Mac and ≤ 60 % of installed RAM on Windows; warm ASR ≤ 2× source duration; OCR ≤ 3×; render ≤ 2×; ≥ 20 GiB free disk.
- Evidence lives under `work/acceptance/<run-id>/<item-id>/` (gitignored by M1's `work/` rule). `<run-id>` is `YYYYMMDD-mac` or `YYYYMMDD-win`.
- Do not commit build outputs (`packaging/build/`, `apps/desktop/src-tauri/resources/`), media, cookies, keys or evidence.

## Review Focus

1. **A global Python or FFmpeg on the user's PATH is silently used instead of the bundled one.** This would hide a broken clean-target install. Expected: when the bundled directory is set, the app uses only that directory and reports `ffmpeg_source="missing"` if it is empty. Python env vars are stripped. Pinned by `test_ffmpeg_dir_set_never_falls_back_to_path` and `test_engine_never_resolves_media_tools_or_spawns_sys_executable` (Task 4), and Rust `bundled_env_removes_python_vars` (Task 6).
2. **A tampered, truncated or path-traversing download ends up in the bundle.** Expected: the build stops and leaves no partial file. Pinned by `test_download_verified_deletes_partial_on_mismatch` and `test_extract_members_rejects_traversal_and_symlink` (Task 1), and `test_verify_flags_hash_mismatch` (Task 3).
3. **FFmpeg, yt-dlp or ASR worker processes outlive the app after quit or force-kill**, including children started in their own session or process group. Expected: none remain about 15 s later. Pinned by `test_terminate_descendants_kills_new_session_grandchild` and `test_lifespan_shutdown_sweeps_descendants` (Task 4), and Rust `forced_kill_reaches_grandchild` (Task 6).
4. **Windows code page or MAX_PATH**: a non-UTF-8 console code page or a deep install path breaks the readiness line, Unicode project paths or site-packages imports. Expected: UTF-8 mode is always on, and the bundle keeps relative resource paths ≤ 160 characters. Pinned by `test_runtime_manifest_argv_enables_utf8_mode` (Task 2), `test_verify_flags_overlong_windows_paths` (Task 3) and `test_detect_runtime_reports_utf8_mode` (Task 4).
5. **A bad user-chosen models folder or a corrupt desktop settings file.** Bad folders are missing, a file, unwritable, or inside the app bundle that an update replaces. Expected: the bad folder is rejected with a reason and the previous setting is kept. A corrupt file falls back to the default instead of stopping the app from starting. Pinned by Rust `validate_models_dir_rejects_bad_paths` and `corrupt_desktop_settings_falls_back_to_default` (Task 6), and UI `keeps the old folder when set_models_dir fails` (Task 7).

---

## Additions to shared contract

These are additive. Nothing from M1 is renamed or re-signatured. Other milestones must consume them as written.

| Addition | Where | Consumer |
|---|---|---|
| *(consumed, not added)* M3's `SidecarSettings.models_dir` (`FRAMEFLOW_MODELS_DIR`, default `<app-data>/models`) and M2's `SidecarSettings.bundled_tools_dir` (`FRAMEFLOW_BUNDLED_TOOLS_DIR`), `YTDLP_ASSET_NAMES` | M3 / M2 | Rust sets both variables in release builds (Task 6); M8 defines no settings field of its own (reconciliation R2). |
| Env `FRAMEFLOW_RUNTIME_MECHANISM` (`pbs-uv`; PyInstaller is detected via `sys.frozen`) | read by `detect_runtime` | Rust sets it from the runtime manifest. |
| `frameflow/runtime.py`: `RuntimeInfo`, `detect_runtime`, `ffmpeg_source`, `verify_ffmpeg_integrity`, built on M2's `frameflow/media/tools.py` (`FfmpegTools`, `resolve_ffmpeg_tools`), which M8 imports and does not redefine (R1) | new | M1 capabilities probe switches to `resolve_ffmpeg_tools` (as M2 allows); Diagnostics |
| `HealthResponse.runtime: RuntimeInfo`, `.ffmpeg_source: Literal["bundled","path","missing"]`, `.ffmpeg_integrity: Literal["verified","mismatch","unpinned"]` | `api/routes/system.py` | Diagnostics UI |
| `CapabilitiesResponse.models_dir: str`, `.free_disk_bytes: int`, `.issues: list[DiagnosticIssue]` | `api/routes/system.py`, `api/capabilities.py` | Diagnostics UI, `doctor` |
| `frameflow/diagnostics.py`: `DiagnosticCode`, `DiagnosticIssue`, `DiagnosticInputs`, `collect_issues`, `gather_diagnostic_inputs` | new | `/capabilities`, `doctor` |
| `frameflow/process_tree.py`: `terminate_descendants`, a thin sweep over the sidecar's direct children that calls M2's `kill_process_tree` for each (R14) | new | sidecar lifespan shutdown and stdin watchdog. Children are never started with `CREATE_BREAKAWAY_FROM_JOB` on Windows (R14). |
| `ErrorCode.PROJECT_BUSY` (409) and subclass `ProjectBusy` | `frameflow/errors.py` | relocation |
| `projects.update_project_root(tx, project_id: str, root_path: str) -> Project` | `db/repositories/projects.py` | relocation |
| `frameflow/services/relocate.py`: `relocate_project`, `RelocationReport` | new | CLI |
| `python -m frameflow relocate-project …`, `python -m frameflow acceptance …`, and `frameflow.__main__.main(argv: list[str] \| None = None) -> int` | `frameflow/__main__.py` | operations, runbook, PyInstaller entry |
| `frameflow/acceptance/{items,report,metrics,stages}.py` | new (read-only tooling) | Task 12 runbook |
| Rust `runtime_manifest.rs`, `desktop_settings.rs`, `AppPaths`, `SidecarConfig::bundled(paths: &AppPaths, settings: &DesktopSettings) -> Result<SidecarConfig, BundleError>`, `SidecarConfig.extra_env: Vec<(String, String)>`, `SidecarConfig.env_remove: Vec<String>`, `SidecarManager::restart_with(&self, config: SidecarConfig) -> SidecarState`; commands `get_models_dir`, `set_models_dir` | `apps/desktop/src-tauri/src/` | Diagnostics UI |
| TS `apps/desktop/src/lib/desktop.ts`: `getModelsDir`, `setModelsDir` | new | Diagnostics UI |
| Makefile targets `packaging-test`, `fetch-pins`, `bundle-runtime`, `bundle`, `verify-bundle`; `check` adds `packaging-test` | `Makefile` | all |
| `.gitignore` += `packaging/build/`, `apps/desktop/src-tauri/resources/` | `.gitignore` | all |

No DB migration. Relocation updates the existing `projects.root_path`.

## File Structure

**Packaging (build-time, stdlib-only scripts):**
- `packaging/build-config.toml`: the decision point. Holds `mechanism`, `decision_ref` and the bundled `extras`.
- `packaging/pins/ffmpeg.json`, `packaging/pins/yt-dlp.json`, `packaging/pins/python-runtime.json`: pinned URLs, SHA-256 hashes, licenses.
- `packaging/scripts/pins.py`: `load_pins`, `download_verified`, `extract_members`, `stage_artifact`.
- `packaging/scripts/fetch_pinned.py`: CLI that stages the FFmpeg/yt-dlp/(pbs) pins into `apps/desktop/src-tauri/resources/`.
- `packaging/scripts/build_runtime.py`: `load_build_config`, `check_requirements_hashed`, `runtime_manifest`, `build_runtime` (branch A or B), `host_target`.
- `packaging/scripts/notices.py`: `render_notices`, `collect_package_notices`.
- `packaging/scripts/verify_bundle.py`: `verify_resources`, `scrubbed_env`, `smoke_launch`, `verify_macos_signatures`.
- `packaging/pyinstaller/frameflow-sidecar.spec`, `packaging/pyinstaller/sidecar_entry.py`, `packaging/pyinstaller/requirements-pyinstaller.txt` (branch A only; hash-pinned).
- `packaging/windows/clean-target.wsb`: Windows Sandbox config for the clean-target check.
- `tests/packaging/conftest.py` (adds `packaging/scripts` to `sys.path`), `test_pins.py`, `test_build_runtime.py`, `test_notices.py`, `test_verify_bundle.py`.

**Engine:**
- `engine/frameflow/runtime.py`: runtime detection, `ffmpeg_source`, the integrity check (on top of M2's `frameflow/media/tools.py`).
- `engine/frameflow/process_tree.py`: descendant sweep that calls M2's `kill_process_tree`.
- `engine/frameflow/diagnostics.py`: pure issue derivation plus input gathering.
- `engine/frameflow/bundle_env.py`: installed CLI resource/environment bootstrap shared by both packaging mechanisms.
- `engine/frameflow/services/relocate.py`: project relocation.
- `engine/frameflow/acceptance/__init__.py`, `items.py`, `report.py`, `metrics.py`, `stages.py`: read-only acceptance tooling.
- Modify: `errors.py`, `__main__.py`, `sidecar.py`, `api/app.py`, `api/capabilities.py`, `api/routes/system.py`, `db/repositories/projects.py`.
- Tests: `tests/engine/test_runtime.py`, `test_process_tree.py`, `test_diagnostics.py`, `test_relocate.py`, `test_acceptance_tools.py`, `test_acceptance_metrics.py`; `tests/fixtures/process_tree/parent.py`.

**Desktop:**
- `apps/desktop/src-tauri/src/runtime_manifest.rs`, `src/desktop_settings.rs`; modify `src/sidecar.rs` (`SidecarConfig::bundled`, `restart_with`), `src/commands.rs`, `src/lib.rs`, `tauri.conf.json`, `capabilities/default.json`; `tests/fixtures/sidecars/spawning_sidecar.py`; `tests/sidecar_lifecycle.rs` (new test).
- `apps/desktop/src/lib/desktop.ts`; `apps/desktop/src/features/diagnostics/{DiagnosticsPage.tsx,loadDiagnostics.ts,ModelsDirSetting.tsx,issues.ts}`; register the route in M6's app shell route table under `apps/desktop/src/app/`.
- Tests: `tests/ui/features/diagnostics/DiagnosticsPage.test.tsx`, `ModelsDirSetting.test.tsx`.

**Docs (Task 11/12):**
- `docs/phase-1-release-checklist.md`: build, install and acceptance runbook, plus future signing and notarization.
- `docs/phase-1-acceptance-report.md`: the report table plus measured-batch section.
- `docs/phase-1-operations.md`: install, update, logs, diagnostics, relocation, backup and rollback.

---

## Task 1: Pinned third-party inputs with hash verification

**Files:**
- Create: `packaging/pins/ffmpeg.json`, `packaging/pins/yt-dlp.json`, `packaging/pins/python-runtime.json`, `packaging/scripts/pins.py`, `packaging/scripts/fetch_pinned.py`
- Create: `tests/packaging/conftest.py`, `tests/packaging/test_pins.py`
- Modify: `Makefile` (targets `packaging-test`, `fetch-pins`; `check` += `packaging-test`), `.gitignore` (+ `packaging/build/`, `apps/desktop/src-tauri/resources/`)

**Interfaces:**
- Consumes: nothing from the engine (stdlib only).
- Produces:
```python
TARGETS = ("aarch64-apple-darwin", "x86_64-pc-windows-msvc")
class PinsInvalid(Exception): ...
class HashMismatch(Exception): ...
class UnsafeArchiveMember(Exception): ...
@dataclass(frozen=True)
class PinnedFile: dest: str; sha256: str; archive_member: str | None = None; executable: bool = True
@dataclass(frozen=True)
class PinnedArtifact: name: str; version: str; url: str; sha256: str; kind: Literal["archive", "file"]
                      files: tuple[PinnedFile, ...]; license: str; notice_members: tuple[str, ...]; source_url: str
def load_pins(pins_dir: Path, target: str, *, names: Sequence[str] = ("ffmpeg", "yt-dlp")) -> list[PinnedArtifact]
def download_verified(url: str, expected_sha256: str, dest: Path, *,
                      opener: Callable[[str], BinaryIO] = urllib.request.urlopen) -> Path
def extract_members(archive: Path, members: Mapping[str, Path]) -> None
def stage_artifact(artifact: PinnedArtifact, *, cache_dir: Path, resources_dir: Path,
                   opener: Callable[[str], BinaryIO] = urllib.request.urlopen) -> list[Path]
```
- Pins file shape (one file per artifact, keyed by target):
```json
{"name": "ffmpeg", "version": "<x.y.z>", "license": "GPL-3.0-or-later", "source_url": "<exact source tarball URL>",
 "targets": {"aarch64-apple-darwin": {"url": "…", "sha256": "<64 hex>", "kind": "archive",
   "files": [{"dest": "ffmpeg/ffmpeg", "archive_member": "ffmpeg", "sha256": "<64 hex>"},
             {"dest": "ffmpeg/ffprobe", "archive_member": "ffprobe", "sha256": "<64 hex>"}],
   "notice_members": ["LICENSE"]},
  "x86_64-pc-windows-msvc": {"…": "dest ffmpeg/ffmpeg.exe, ffmpeg/ffprobe.exe"}}}
```
  yt-dlp: `kind: "file"`, dest `tools/yt-dlp_macos` (asset `yt-dlp_macos`) or `tools/yt-dlp.exe` (asset `yt-dlp.exe`), i.e. exactly M2's `YTDLP_ASSET_NAMES` value for the target's `sys.platform`, from `https://github.com/yt-dlp/yt-dlp/releases/download/<tag>/`, with `sha256` taken from that release's `SHA2-256SUMS`; license `Unlicense`. python-runtime: `cpython-3.12.<n>+<tag>-<target>-install_only_stripped.tar.gz` from the python-build-standalone GitHub release with its published SHA-256; dest root `runtime/python/`; `files` lists only the interpreter executable for hash checking, and the whole archive is extracted (traversal-checked). The FFmpeg build must be a static or self-contained build that includes `libx264` and the target's hardware encoders (`h264_videotoolbox` on Mac, `h264_nvenc` on Windows). Take the exact URL, version and hashes from the Task 0 packaging probe record in `docs/phase-1-feasibility-results.md`. Commit the pins files with `"sha256": "TBD"` until then. `load_pins` rejects TBD, so a forgotten pin cannot be built.

- [ ] **Step 1: Write the failing tests**

```python
# tests/packaging/test_pins.py
import hashlib, io, tarfile, zipfile, pytest
from pins import (load_pins, download_verified, extract_members, stage_artifact,
                  PinsInvalid, HashMismatch, UnsafeArchiveMember, PinnedArtifact, PinnedFile)

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()

@pytest.mark.parametrize("bad", ["TBD", "", "abc", "G" * 64])
def test_load_pins_rejects_placeholder_sha(tmp_path, bad):
    write_pins(tmp_path, "ffmpeg", sha256=bad)               # helper writes a minimal valid pins file
    with pytest.raises(PinsInvalid, match="ffmpeg"):
        load_pins(tmp_path, "aarch64-apple-darwin", names=["ffmpeg"])

def test_load_pins_rejects_unknown_target(tmp_path):
    write_pins(tmp_path, "ffmpeg", sha256="a" * 64)
    with pytest.raises(PinsInvalid, match="x86_64-unknown-linux-gnu"):
        load_pins(tmp_path, "x86_64-unknown-linux-gnu", names=["ffmpeg"])

def test_download_verified_accepts_matching_hash(tmp_path):
    data = b"payload"
    out = download_verified("https://example.invalid/a", sha(data), tmp_path / "a.bin", opener=lambda u: io.BytesIO(data))
    assert out.read_bytes() == data and not (tmp_path / "a.bin.part").exists()

def test_download_verified_deletes_partial_on_mismatch(tmp_path):
    with pytest.raises(HashMismatch):
        download_verified("https://example.invalid/a", "0" * 64, tmp_path / "a.bin", opener=lambda u: io.BytesIO(b"x"))
    assert list(tmp_path.iterdir()) == []

@pytest.mark.parametrize("name", ["../evil", "/abs/evil", "a/../../evil", "C:\\evil"])
def test_extract_members_rejects_traversal_and_symlink(tmp_path, name):
    arc = make_tar(tmp_path, {name: b"x"})                  # helper
    with pytest.raises(UnsafeArchiveMember):
        extract_members(arc, {name: tmp_path / "out" / "evil"})
    link = make_tar_with_symlink(tmp_path, "ffmpeg", target="/etc/passwd")
    with pytest.raises(UnsafeArchiveMember):
        extract_members(link, {"ffmpeg": tmp_path / "out" / "ffmpeg"})

def test_stage_artifact_verifies_each_extracted_file(tmp_path):
    arc_bytes = make_zip_bytes({"bin/ffmpeg": b"real"})
    art = PinnedArtifact(name="ffmpeg", version="1", url="https://example.invalid/f.zip", sha256=sha(arc_bytes),
                         kind="archive", files=(PinnedFile(dest="ffmpeg/ffmpeg", archive_member="bin/ffmpeg",
                         sha256=sha(b"other")),), license="GPL-3.0-or-later", notice_members=(), source_url="https://example.invalid/src")
    with pytest.raises(HashMismatch, match="ffmpeg/ffmpeg"):
        stage_artifact(art, cache_dir=tmp_path / "c", resources_dir=tmp_path / "r", opener=lambda u: io.BytesIO(arc_bytes))
    assert not (tmp_path / "r" / "ffmpeg" / "ffmpeg").exists()

def test_stage_reuses_cache_only_when_hash_matches(tmp_path):
    # first stage downloads (opener called once); second stage with the same cache does not call opener;
    # corrupting the cached file makes the next stage re-download (opener called again)
    ...

def test_stage_sets_executable_bit_on_unix(tmp_path): ...   # skip on win32; mode & 0o111 != 0
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/packaging/test_pins.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pins'`.

- [ ] **Step 3: Implement `packaging/scripts/pins.py` and `fetch_pinned.py`**

`download_verified` streams in 1 MiB chunks into `<dest>.part` while hashing. On mismatch it unlinks `.part` and raises `HashMismatch(url, expected, actual)`. On success it uses `os.replace` to move the file into place. `extract_members` rejects names that are absolute, start with a drive letter, or contain `..` after normalizing `\` to `/`, and rejects tar members that are not regular files (symlinks, hardlinks, devices). For the `runtime/python/` whole-archive extraction it applies the same checks to every member. `stage_artifact` caches downloads at `cache_dir/<sha256>` and re-verifies the cache before reuse. It extracts into a temporary directory next to `resources_dir`, verifies each `PinnedFile.sha256`, and only then moves files into place. Notice members go to `resources_dir/notices/<name>/`. `fetch_pinned.py --target T [--with-python] [--resources apps/desktop/src-tauri/resources] [--cache packaging/build/cache]` calls `host_target()` (Task 2; until then use an inline check), refuses `T != host`, stages ffmpeg and yt-dlp (plus python-runtime when `--with-python`), and writes `ffmpeg/PINS.json` = `{"ffmpeg": {"sha256": …}, "ffprobe": {"sha256": …}, "version": …}` and `tools/yt-dlp.json` = `{"version": …, "sha256": …}`.

Makefile (single-line recipes, M1 style): `packaging-test: uv run pytest tests/packaging`; `fetch-pins: uv run python packaging/scripts/fetch_pinned.py --target $(TARGET)`; `TARGET ?= aarch64-apple-darwin`; `check` gains `packaging-test`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/packaging/test_pins.py -v`
Expected: all passed (the unix exec-bit test is skipped on Windows).

- [ ] **Step 5: Commit**

```bash
git add packaging/pins packaging/scripts/pins.py packaging/scripts/fetch_pinned.py tests/packaging Makefile .gitignore
git commit -m "build: add hash-pinned FFmpeg, yt-dlp and Python runtime inputs"
```

---

## Task 2: Runtime build behind the Task 0 decision point

**Files:**
- Create: `packaging/build-config.toml`, `packaging/scripts/build_runtime.py`, `packaging/scripts/notices.py`
- Create (branch A only, but committed in both cases so the alternative stays buildable for comparison): `packaging/pyinstaller/frameflow-sidecar.spec`, `packaging/pyinstaller/sidecar_entry.py`, `packaging/pyinstaller/requirements-pyinstaller.txt`
- Modify: `engine/frameflow/__main__.py` (expose `main(argv: list[str] | None = None) -> int`), `Makefile` (`bundle-runtime`, `bundle`)
- Test: `tests/packaging/test_build_runtime.py`, `tests/packaging/test_notices.py`

**Interfaces:**
- Consumes: `pins.load_pins`, `pins.stage_artifact` (Task 1); `uv.lock`; M1 `frameflow.sidecar.main()`.
- Produces:
```python
Mechanism = Literal["pyinstaller", "pbs-uv"]
class BuildConfigUndecided(Exception): ...
class CrossTargetRefused(Exception): ...
@dataclass(frozen=True)
class TargetConfig: uv_extra_args: tuple[str, ...] = ()         # e.g. ("--index", "<CUDA wheel index>") from Task 0
@dataclass(frozen=True)
class BuildConfig: mechanism: Mechanism; decision_ref: str; extras: tuple[str, ...]; targets: Mapping[str, TargetConfig]
def load_build_config(path: Path) -> BuildConfig
def host_target() -> str
def check_requirements_hashed(requirements_text: str) -> list[str]     # requirement lines without --hash
def runtime_manifest(config: BuildConfig, target: str, app_version: str) -> dict[str, object]
def build_runtime(config: BuildConfig, target: str, *, repo_root: Path, resources_dir: Path, build_dir: Path) -> Path  # returns manifest path
# notices.py
@dataclass(frozen=True)
class PackageNotice: name: str; version: str; license: str; license_texts: tuple[str, ...]
@dataclass(frozen=True)
class BinaryNotice: name: str; version: str; license: str; source_url: str; build_info: str
def render_notices(packages: Sequence[PackageNotice], binaries: Sequence[BinaryNotice]) -> str
def collect_package_notices(python_executable: Path) -> list[PackageNotice]   # runs `<python> -I -c <importlib.metadata dump>`
```
- `packaging/build-config.toml` committed as:
```toml
[runtime]
mechanism = "undecided"   # set to "pyinstaller" or "pbs-uv" from docs/phase-1-feasibility-results.md
decision_ref = ""         # paste the exact "Packaging mechanism: …" line from that file
extras = []               # subset of ["ocr", "asr", "separation", "providers"] selected by Task 0
[targets.aarch64-apple-darwin]
uv_extra_args = []
[targets.x86_64-pc-windows-msvc]
uv_extra_args = []
```
- Runtime manifest (written to `resources/runtime/manifest.json`):

| mechanism | target | `sidecar_argv` |
|---|---|---|
| pyinstaller | mac | `["runtime/sidecar/frameflow-sidecar"]` |
| pyinstaller | win | `["runtime/sidecar/frameflow-sidecar.exe"]` |
| pbs-uv | mac | `["runtime/python/bin/python3", "-I", "-X", "utf8", "-m", "frameflow.sidecar"]` |
| pbs-uv | win | `["runtime/python/python.exe", "-I", "-X", "utf8", "-m", "frameflow.sidecar"]` |

  Full shape: `{"schema_version": 1, "mechanism", "target", "app_version", "sidecar_argv", "cli_argv" (same as sidecar_argv but ending in `-m frameflow` for pbs-uv; identical to sidecar_argv for pyinstaller, where the entry dispatches subcommands), "ffmpeg_dir": "ffmpeg", "bundled_tools_dir": "tools", "env": {"FRAMEFLOW_RUNTIME_MECHANISM": "<mechanism>"}}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/packaging/test_build_runtime.py
from build_runtime import (load_build_config, check_requirements_hashed, runtime_manifest, build_runtime,
                           BuildConfigUndecided, CrossTargetRefused, BuildConfig, TargetConfig)

def test_undecided_mechanism_names_the_feasibility_ledger(tmp_path):
    (tmp_path / "c.toml").write_text('[runtime]\nmechanism = "undecided"\ndecision_ref = ""\nextras = []\n')
    with pytest.raises(BuildConfigUndecided, match="docs/phase-1-feasibility-results.md"):
        load_build_config(tmp_path / "c.toml")

def test_decided_mechanism_requires_decision_ref(tmp_path): ...       # mechanism="pbs-uv", decision_ref="" -> BuildConfigUndecided
def test_unknown_extra_rejected(tmp_path): ...                          # extras=["gpu"] -> ValueError naming "gpu"

def test_check_requirements_hashed_flags_unhashed_lines():
    text = ("fastapi==0.115.0 \\\n    --hash=sha256:" + "a" * 64 + "\n"
            "uvicorn==0.30.0\n"
            "# comment\n")
    assert check_requirements_hashed(text) == ["uvicorn==0.30.0"]

@pytest.mark.parametrize("mech,target,argv0", [
    ("pyinstaller", "x86_64-pc-windows-msvc", "runtime/sidecar/frameflow-sidecar.exe"),
    ("pbs-uv", "aarch64-apple-darwin", "runtime/python/bin/python3"),
    ("pbs-uv", "x86_64-pc-windows-msvc", "runtime/python/python.exe")])
def test_runtime_manifest_argv_per_mechanism(mech, target, argv0):
    m = runtime_manifest(cfg(mech), target, "0.1.0")
    assert m["sidecar_argv"][0] == argv0 and m["env"] == {"FRAMEFLOW_RUNTIME_MECHANISM": mech}
    assert m["bundled_tools_dir"] == "tools"

def test_runtime_manifest_argv_enables_utf8_mode():
    m = runtime_manifest(cfg("pbs-uv"), "x86_64-pc-windows-msvc", "0.1.0")
    assert m["sidecar_argv"][1:5] == ["-I", "-X", "utf8", "-m"]
    # pyinstaller: utf8 is set in the spec; asserted by test_spec_sets_utf8_mode
def test_spec_sets_utf8_mode():
    assert "X utf8_mode=1" in Path("packaging/pyinstaller/frameflow-sidecar.spec").read_text()

def test_build_refuses_cross_target(tmp_path, monkeypatch):
    monkeypatch.setattr("build_runtime.host_target", lambda: "aarch64-apple-darwin")
    with pytest.raises(CrossTargetRefused):
        build_runtime(cfg("pbs-uv"), "x86_64-pc-windows-msvc", repo_root=tmp_path, resources_dir=tmp_path / "r", build_dir=tmp_path / "b")
```

```python
# tests/packaging/test_notices.py
def test_notices_include_ffmpeg_ytdlp_and_python_packages():
    text = render_notices([PackageNotice("fastapi", "0.115.0", "MIT", ("MIT License …",))],
                          [BinaryNotice("FFmpeg", "7.1", "GPL-3.0-or-later", "https://…/ffmpeg-7.1.tar.xz", "configuration: --enable-gpl --enable-libx264"),
                           BinaryNotice("yt-dlp", "2026.01.01", "Unlicense", "https://github.com/yt-dlp/yt-dlp", "")])
    for needle in ("FFmpeg 7.1", "GPL-3.0-or-later", "configuration: --enable-gpl", "Source: https://…/ffmpeg-7.1.tar.xz",
                   "yt-dlp 2026.01.01", "fastapi 0.115.0", "MIT License"):
        assert needle in text
def test_notices_sorted_and_deterministic(): ...       # same input in different order -> identical text
def test_unknown_license_is_marked_not_dropped(): ...  # PackageNotice license "" -> "UNKNOWN — review before distribution"
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/packaging/test_build_runtime.py tests/packaging/test_notices.py -v`
Expected: FAIL with `ModuleNotFoundError: build_runtime`.

- [ ] **Step 3: Implement `build_runtime.py`, `notices.py`, the PyInstaller files and `__main__.main`**

Shared steps for both branches, in order:
1. `load_build_config` and `host_target()` check (`platform.system()`/`platform.machine()` → the two target triples; anything else raises `CrossTargetRefused`).
2. Clear `resources_dir/runtime`.

Branch A (`pyinstaller`):
- `uv venv packaging/build/<target>/venv --python 3.12`.
- `uv export --frozen --no-dev --no-emit-project <--extra E …> --format requirements-txt -o packaging/build/<target>/requirements.lock.txt`, then `check_requirements_hashed` must return `[]`.
- `uv pip install --python <venv python> --require-hashes --no-deps --only-binary :all: -r requirements.lock.txt -r packaging/pyinstaller/requirements-pyinstaller.txt <uv_extra_args>`.
- `uv build --wheel -o packaging/build/<target>/dist`, then `uv pip install --python <venv python> --no-deps <wheel>`.
- `<venv python> -m PyInstaller packaging/pyinstaller/frameflow-sidecar.spec --distpath <resources>/runtime --workpath packaging/build/<target>/pyi-work --noconfirm`.
- The spec builds **onedir** named `sidecar` with executable `frameflow-sidecar`, console app with no window, runtime option `("X utf8_mode=1", None, "OPTION")`, `collect_submodules("uvicorn")`, `collect_submodules("websockets")`, explicit `collect_data_files("frameflow", includes=["db/migrations/*.sql", "media/render/fonts/*"])` (use the actual M1 migration package directory and M5 bundled-font directory, including license files, without relocating package-relative resources), and `collect_all(<pkg>)` for each package of the selected backends (names read from `build-config.toml` extras through a mapping in the spec, filled from the Task 0 record).
- `sidecar_entry.py`: `multiprocessing.freeze_support()`; call `configure_bundle_environment()` before either CLI/sidecar dispatch; if `len(sys.argv) > 1`, `sys.exit(frameflow.__main__.main(sys.argv[1:]))`, else `frameflow.sidecar.main()`.

Branch B (`pbs-uv`):
- `stage_artifact(python-runtime)` into `resources/runtime/python/`.
- Same `uv export` and hash check as branch A.
- `uv pip install --python <bundled python> --require-hashes --no-deps --only-binary :all: --compile-bytecode --no-cache -r requirements.lock.txt <uv_extra_args>`.
- Wheel build, verify its complete SQL/font resource inventory, then `uv pip install --python <bundled python> --no-deps --compile-bytecode <wheel>`.

Both branches finish the same way:
- Write `runtime/manifest.json`.
- Before freezing/install verification, both branches compare the wheel inventory against every current db/migrations/*.sql plus media/render/fonts/NotoSans-Regular.ttf and OFL.txt; fail on missing files.
- Both frozen and pbs CLI entrypoints call `frameflow.bundle_env.configure_bundle_environment()` before constructing SidecarSettings. This finds the nearest trusted `runtime/manifest.json` from the bundled executable/package ancestors (or explicit `--resources`), validates target/relative paths with the same rules as Rust, sets FRAMEFLOW_FFMPEG_DIR and FRAMEFLOW_BUNDLED_TOOLS_DIR to resolved bundle directories, runtime mechanism, app-data, and effective models directory. Reuse the documented platform default directories and `<app-data>/desktop-settings.json` custom models_dir exactly as Rust; explicit --app-data / --models-dir arguments take precedence. Development invocation without a manifest keeps its normal environment. Never fall back to global tools when a bundle manifest is present. Tests launch both installed cli_argv variants with scrubbed PATH, custom model settings, Unicode paths and no Rust parent; doctor and relocate/acceptance commands must use the same configured resources.
- Run `collect_package_notices(<runtime python or venv python>)`.
- Run the staged `ffmpeg -version` (allowed because host == target) to fill `BinaryNotice.build_info`.
- Write `resources/THIRD_PARTY_NOTICES.txt`.

The PyInstaller pin file is `pyinstaller==<x.y.z> --hash=sha256:…` plus its dependencies, generated with `uv pip compile --generate-hashes`.

Makefile:
- `bundle-runtime: uv run python packaging/scripts/fetch_pinned.py --target $(TARGET) $(if $(filter pbs-uv,$(MECHANISM)),--with-python) && uv run python packaging/scripts/build_runtime.py --target $(TARGET)` (with `MECHANISM` read from `build-config.toml` by a `$(shell …)` one-liner).
- `bundle: bundle-runtime` plus `pnpm --filter desktop tauri build --target $(TARGET)`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/packaging -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add packaging/build-config.toml packaging/scripts/build_runtime.py packaging/scripts/notices.py packaging/pyinstaller engine/frameflow/__main__.py engine/frameflow/bundle_env.py tests/packaging Makefile
git commit -m "build: add PyInstaller and python-build-standalone runtime builds behind the Task 0 decision"
```

---

## Task 3: Bundle verification (static checks and smoke launch)

**Files:**
- Create: `packaging/scripts/verify_bundle.py`
- Modify: `Makefile` (`verify-bundle: uv run python packaging/scripts/verify_bundle.py --target $(TARGET) --resources "$(RESOURCES)" --pins packaging/pins`)
- Test: `tests/packaging/test_verify_bundle.py`

**Interfaces:**
- Consumes: pins (Task 1), manifest shape and current RUNTIME_MANIFEST_SCHEMA_VERSION (Task 2), the M1 readiness handshake and `/health` (plus Task 4 fields).
- Produces:
```python
WINDOWS_MAX_REL_PATH = 160
FORBIDDEN_GLOBS = ("*.db", "*.db-wal", "*cookies*", ".env", ".env.*", "*.sqlite")
def verify_resources(resources: Path, target: str, pins_dir: Path) -> list[str]        # human-readable problems; [] == clean
def scrubbed_env(base: Mapping[str, str], *, target: str, resources: Path, app_data: Path, models_dir: Path, token: str) -> dict[str, str]
@dataclass(frozen=True)
class SmokeResult: ready: dict[str, object]; health: dict[str, object]; exit_code: int; problems: list[str]
def smoke_launch(resources: Path, target: str, *, timeout_s: float = 60.0) -> SmokeResult
def verify_macos_signatures(resources: Path) -> list[str]                              # darwin only: `codesign --verify --strict` per Mach-O
```
CLI: `verify_bundle.py --target T --resources DIR --pins DIR [--no-smoke]`. It prints every problem and exits with 1 if any exist. Otherwise it prints `0 problems` and the smoke summary (`mechanism`, `ffmpeg_source`, `ffmpeg_integrity`, `utf8_mode`, `ytdlp baseline`).

`verify_resources` checks:
- `runtime/manifest.json` parses, `schema_version == RUNTIME_MANIFEST_SCHEMA_VERSION` (matching Python build-time constant and Rust constant in the manifest contract), target matches, and `sidecar_argv[0]` exists (with the unix exec bit set).
- `ffmpeg/ffmpeg[.exe]`, `ffmpeg/ffprobe[.exe]` and `tools/yt-dlp_macos` / `tools/yt-dlp.exe` (M2 `YTDLP_ASSET_NAMES`) hashes equal the pins. `ffmpeg/PINS.json` and `tools/yt-dlp.json` agree with the pins.
- `THIRD_PARTY_NOTICES.txt` contains `FFmpeg`, `yt-dlp`, `Python` and `configuration:`.
- No file matches `FORBIDDEN_GLOBS`.
- For the Windows target, every relative path under `resources` is ≤ `WINDOWS_MAX_REL_PATH` characters.

`smoke_launch`:
- Uses a temp app-data and temp models dir whose names contain `Dự án thử`, plus a 43-char token.
- `scrubbed_env` keeps only `SYSTEMROOT`, `WINDIR`, `TEMP`, `TMP`, `USERPROFILE`, `HOME`, `LANG`, and `LOCALAPPDATA`/`APPDATA` from the base env. It sets `PATH` to `/usr/bin:/bin:/usr/sbin:/sbin` (Mac) or `%SystemRoot%\System32;%SystemRoot%` (Windows) and adds the `FRAMEFLOW_*` variables, mirroring Rust's `SidecarConfig::bundled`.
- Spawns `sidecar_argv` with stdin piped, waits for `FRAMEFLOW_READY`, then polls authenticated `GET /health` every 100 ms until `probes_complete == true`, bounded by the same monotonic smoke deadline. Ready means API listening only. A timeout yields a distinct probe-timeout problem with last health data; do not mistake provisional unpinned/None values for completed failures.
- Asserts `runtime.mechanism == manifest.mechanism`, `ffmpeg_source == "bundled"`, `ffmpeg_integrity == "verified"`, `runtime.utf8_mode is True` and `ffmpeg_version` is not None after probes_complete. A completed integrity mismatch is a failure, never a reason to keep polling indefinitely.
- Then runs `cli_argv + ["doctor"]` (exit 0, JSON).
- Closes stdin and requires exit within 12 s.

- [ ] **Step 1: Write the failing tests**

```python
# tests/packaging/test_verify_bundle.py  (build a fake resources tree in tmp_path with a helper `good_tree(tmp_path, target)`
# that writes manifest at the current manifest schema constant, fake binaries with pinned hashes, notices, and matching pins files)
def test_verify_accepts_good_tree(tmp_path):
    res, pins = good_tree(tmp_path, "aarch64-apple-darwin")
    assert verify_resources(res, "aarch64-apple-darwin", pins) == []
def test_verify_flags_hash_mismatch(tmp_path):
    res, pins = good_tree(tmp_path, "aarch64-apple-darwin"); (res / "ffmpeg" / "ffmpeg").write_bytes(b"tampered")
    assert any("ffmpeg/ffmpeg" in p and "sha256" in p for p in verify_resources(res, "aarch64-apple-darwin", pins))
def test_verify_flags_missing_notice_entries(tmp_path): ...      # notices without "configuration:" -> problem mentions it
def test_verify_flags_overlong_windows_paths(tmp_path):
    res, pins = good_tree(tmp_path, "x86_64-pc-windows-msvc")
    deep = res / "runtime" / "python" / "Lib" / "site-packages" / ("x" * 150) / "m.py"; deep.parent.mkdir(parents=True); deep.write_text("")
    assert any("160" in p for p in verify_resources(res, "x86_64-pc-windows-msvc", pins))
def test_verify_flags_forbidden_files(tmp_path): ...             # res/"frameflow.db" and res/"bilibili.cookies" -> two problems
def test_verify_flags_manifest_target_mismatch(tmp_path): ...
def test_scrubbed_env_drops_python_and_user_path(tmp_path):
    env = scrubbed_env({"PATH": "/opt/homebrew/bin:/usr/bin", "PYTHONPATH": "/x", "PYTHONHOME": "/y", "VIRTUAL_ENV": "/v",
                        "CONDA_PREFIX": "/c", "HOME": "/Users/u"}, target="aarch64-apple-darwin", resources=tmp_path,
                       app_data=tmp_path / "ad", models_dir=tmp_path / "m", token="t" * 43)
    assert env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin"
    assert not {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX"} & env.keys()
    assert env["FRAMEFLOW_FFMPEG_DIR"] == str(tmp_path / "ffmpeg") and env["FRAMEFLOW_MODELS_DIR"] == str(tmp_path / "m")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/packaging/test_verify_bundle.py -v`
Expected: FAIL with `ModuleNotFoundError: verify_bundle`.

- [ ] **Step 3: Implement `verify_bundle.py`** as specified. A file counts as Mach-O when its first 4 bytes are `cf fa ed fe` or `ca fe ba be`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/packaging/test_verify_bundle.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add packaging/scripts/verify_bundle.py tests/packaging/test_verify_bundle.py Makefile
git commit -m "build: verify bundled resources, hashes, notices and smoke-launch the sidecar"
```

---

## Task 4: Engine runtime info, FFmpeg source and integrity, process-tree shutdown

**Files:**
- Create: `engine/frameflow/runtime.py`, `engine/frameflow/process_tree.py`, `tests/fixtures/process_tree/parent.py`
- Modify: `engine/frameflow/api/capabilities.py` (use M2's `resolve_ffmpeg_tools`; compute `ffmpeg_integrity` in the probe thread), `engine/frameflow/api/routes/system.py` (new `HealthResponse` fields), `engine/frameflow/api/app.py` (lifespan shutdown sweep), `engine/frameflow/sidecar.py` (stdin watchdog sweep before `os._exit`)
- Test: `tests/engine/test_runtime.py`, `tests/engine/test_process_tree.py`

**Interfaces:**
- Consumes: `SidecarSettings`, `CapabilityProbes`, `HealthResponse`, `create_app`, `STARTUP_HOOKS` (M1); `frameflow.media.tools.FfmpegTools(ffmpeg: Path | None, ffprobe: Path | None)` and `resolve_ffmpeg_tools(settings) -> FfmpegTools` (M2: when `ffmpeg_dir` is set, only that directory, missing file → `None`; else `shutil.which`); `frameflow.jobs.subprocess_runner.kill_process_tree(pid: int, *, grace_s: float = 3.0) -> None` (M2: terminates the pid and its recursive children, kills survivors after `grace_s`).
- Produces:
```python
# runtime.py
class RuntimeInfo(ApiModel):
    mechanism: Literal["pyinstaller", "pbs-uv", "dev"]; python_version: str; executable: str; utf8_mode: bool
def detect_runtime(env: Mapping[str, str] | None = None) -> RuntimeInfo   # sys.frozen -> pyinstaller; env FRAMEFLOW_RUNTIME_MECHANISM=="pbs-uv" -> pbs-uv; else dev
def ffmpeg_source(settings: SidecarSettings, tools: FfmpegTools) -> Literal["bundled", "path", "missing"]
    # tools.ffmpeg None -> "missing"; settings.ffmpeg_dir set -> "bundled"; else "path"   (tools from M2's resolve_ffmpeg_tools)
def verify_ffmpeg_integrity(tools: FfmpegTools, ffmpeg_dir: Path | None) -> Literal["verified", "mismatch", "unpinned"]
    # unpinned when ffmpeg_dir is None or <dir>/PINS.json absent; mismatch when any listed sha256 differs or a listed file is missing
# process_tree.py
def terminate_descendants(root_pid: int | None = None, *, grace_s: float = 3.0) -> list[int]
    # root defaults to os.getpid() and is never killed itself; snapshot psutil children(recursive=False) of root,
    # call M2's kill_process_tree(child.pid, grace_s=grace_s) for each child concurrently (one thread per child, so total
    # time stays about grace_s); returns the pids alive at the snapshot (direct children and their descendants)
```
`HealthResponse` gains `runtime: RuntimeInfo`, `ffmpeg_source`, `ffmpeg_integrity`, `probes_complete: bool` (computed once in the probe thread; `"unpinned"` while probing; probes_complete is false until all startup probes, including integrity, settle success/error). M8 adds no `SidecarSettings` field: `models_dir` comes from M3 and `bundled_tools_dir` from M2.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_runtime.py
def test_ffmpeg_dir_set_never_falls_back_to_path(tmp_path, monkeypatch, sidecar_settings):
    fake_bin = tmp_path / "bin"; fake_bin.mkdir(); make_exe(fake_bin / exe("ffmpeg")); make_exe(fake_bin / exe("ffprobe"))
    monkeypatch.setenv("PATH", str(fake_bin))
    empty = tmp_path / "bundled"; empty.mkdir()
    s = dataclasses.replace(sidecar_settings, ffmpeg_dir=empty)
    tools = resolve_ffmpeg_tools(s)                      # M2's resolver; this test pins the no-fallback rule for packaging
    assert tools == FfmpegTools(ffmpeg=None, ffprobe=None) and ffmpeg_source(s, tools) == "missing"
def test_ffmpeg_source_bundled_and_path(tmp_path, monkeypatch, sidecar_settings): ...   # dir with files -> "bundled"; dir unset + PATH -> "path"
def test_integrity_verified_mismatch_unpinned(tmp_path, sidecar_settings): ...       # PINS.json with right hash -> verified; edit file -> mismatch; no PINS.json -> unpinned
def test_detect_runtime_mechanisms(monkeypatch):
    assert detect_runtime({}).mechanism == "dev"
    assert detect_runtime({"FRAMEFLOW_RUNTIME_MECHANISM": "pbs-uv"}).mechanism == "pbs-uv"
    monkeypatch.setattr(sys, "frozen", True, raising=False); assert detect_runtime({}).mechanism == "pyinstaller"
def test_detect_runtime_reports_utf8_mode():
    out = subprocess.run([sys.executable, "-X", "utf8", "-c",
        "from frameflow.runtime import detect_runtime; print(detect_runtime({}).utf8_mode)"], capture_output=True, text=True).stdout
    assert out.strip() == "True"
def test_smoke_waits_for_probe_completion_and_times_out_distinctly(...): ...
def test_frozen_bundle_contains_all_migrations_and_font_resources(...): ...
def test_installed_cli_resolves_bundle_without_rust_env_and_honors_custom_models(...): ...
def test_health_reports_runtime_and_ffmpeg_fields(api_client):
    b = api_client.get("/health").json()
    assert b["runtime"]["mechanism"] == "dev" and b["ffmpeg_source"] in ("path", "missing", "bundled")
    assert b["ffmpeg_integrity"] in ("verified", "mismatch", "unpinned")
def test_engine_never_resolves_media_tools_or_spawns_sys_executable():
    root = Path("engine/frameflow"); bad = []
    for f in root.rglob("*.py"):
        if f.as_posix().endswith("media/tools.py"): continue   # M2's single resolver
        t = f.read_text(encoding="utf-8")
        if f.as_posix().endswith(("runtime.py", "bundle_env.py")): continue  # audited executable identity/resource discovery only
        if re.search(r"which\(\s*[\"'](ffmpeg|ffprobe|yt-dlp)", t) or re.search(r"sys\.executable", t): bad.append(str(f))
    assert bad == []
```

```python
# tests/engine/test_process_tree.py
def test_terminate_descendants_kills_new_session_grandchild(tmp_path):
    # parent.py spawns a sleeping grandchild with start_new_session=True (POSIX) / CREATE_NEW_PROCESS_GROUP (Windows),
    # prints its pid, then waits on stdin; on EOF it calls terminate_descendants() and exits 0.
    p = subprocess.Popen([sys.executable, "tests/fixtures/process_tree/parent.py"], stdin=PIPE, stdout=PIPE, text=True)
    gpid = int(p.stdout.readline()); assert psutil.pid_exists(gpid)
    p.stdin.close(); assert p.wait(timeout=10) == 0
    assert not psutil.pid_exists(gpid) or psutil.Process(gpid).status() == psutil.STATUS_ZOMBIE
def test_terminate_descendants_kills_term_ignoring_child_after_grace(): ...   # child ignores SIGTERM (POSIX only) -> killed; elapsed < grace_s + 2
def test_terminate_descendants_delegates_to_kill_process_tree(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    seen = []; monkeypatch.setattr("frameflow.process_tree.kill_process_tree", lambda pid, *, grace_s: seen.append((pid, grace_s)))
    try: terminate_descendants(grace_s=1.5); assert (child.pid, 1.5) in seen and os.getpid() not in [p for p, _ in seen]
    finally: child.kill()
def test_lifespan_shutdown_sweeps_descendants(app_context, sidecar_settings, monkeypatch):
    calls = []; monkeypatch.setattr("frameflow.api.app.terminate_descendants", lambda *a, **k: calls.append(1) or [])
    with TestClient(create_app(sidecar_settings, context=app_context)): pass
    assert calls == [1]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_runtime.py tests/engine/test_process_tree.py -v`
Expected: FAIL with `ModuleNotFoundError: frameflow.runtime`.

- [ ] **Step 3: Implement** the modules and wiring.
- Lifespan shutdown calls `terminate_descendants(grace_s=3.0)` after the publisher is unbound.
- On stdin EOF, the watchdog triggers graceful shutdown immediately and independently starts a descendant sweep no later than EOF + 0.5 s with grace_s=3.0. It therefore finishes by about EOF + 3.5 s, before M1 Rust's earliest EOF + 5 s force-kill. Do not wait for the lifespan handler, which may stall. Protect concurrent lifespan/watchdog sweeps with a lock or idempotent PID ownership checks. The 10 s Python os._exit deadline remains a fallback. POSIX children started with start_new_session=True must be found by descendant traversal while Python is alive; Windows remains in the Rust Job Object.
- Replace M1's FFmpeg resolution in `api/capabilities.py` with M2's `resolve_ffmpeg_tools` (M2 decision 17 allows the switch).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_runtime.py tests/engine/test_process_tree.py tests/engine/test_api_system.py tests/engine/test_sidecar_process.py -v`
Expected: all passed (M1's system and sidecar tests stay green).

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine/test_runtime.py tests/engine/test_process_tree.py tests/fixtures/process_tree
git commit -m "feat(engine): report runtime and FFmpeg integrity, sweep child processes on shutdown"
```

---

## Task 5: Diagnostics issues (engine) exposed through `/capabilities` and `doctor`

**Files:**
- Create: `engine/frameflow/diagnostics.py`
- Modify: `engine/frameflow/api/routes/system.py` (`CapabilitiesResponse.models_dir`, `.free_disk_bytes`, `.issues`), `engine/frameflow/__main__.py` (`doctor` prints capabilities including `issues`; exit 1 when any issue has severity `error`)
- Test: `tests/engine/test_diagnostics.py`

**Interfaces:**
- Consumes: `HealthResponse`, `CapabilitiesResponse`, `RuntimeInfo`, `ffmpeg_source` (Task 4); M2's `FfmpegTools`/`resolve_ffmpeg_tools`; M3's `SidecarSettings.models_dir`; `CapabilitiesResponse.models: list[ModelState]`, read only for M3's `ModelState.status` (`installed` / `not_installed` / `corrupt`).
- Produces:
```python
class DiagnosticCode(StrEnum):
    FFMPEG_MISSING = "FFMPEG_MISSING"; FFPROBE_MISSING = "FFPROBE_MISSING"; FFMPEG_INTEGRITY_FAILED = "FFMPEG_INTEGRITY_FAILED"
    YTDLP_MISSING = "YTDLP_MISSING"; BACKEND_UNAVAILABLE = "BACKEND_UNAVAILABLE"; NO_MODELS_INSTALLED = "NO_MODELS_INSTALLED"
    MODELS_DIR_UNWRITABLE = "MODELS_DIR_UNWRITABLE"; DISK_SPACE_LOW = "DISK_SPACE_LOW"; ENCODER_UNAVAILABLE = "ENCODER_UNAVAILABLE"
    CPU_ENCODER_FALLBACK = "CPU_ENCODER_FALLBACK"; CUDA_UNAVAILABLE = "CUDA_UNAVAILABLE"
    CREDENTIALS_DIR_NOT_PRIVATE = "CREDENTIALS_DIR_NOT_PRIVATE"; RUNTIME_NOT_UTF8 = "RUNTIME_NOT_UTF8"
class DiagnosticIssue(ApiModel):
    code: DiagnosticCode; severity: Literal["error", "warning", "info"]
    area: Literal["ffmpeg", "yt-dlp", "ocr", "asr", "separation", "models", "encoder", "gpu", "storage", "security", "runtime"]
    summary: str; action: str
@dataclass(frozen=True)
class DiagnosticInputs:
    platform: str; runtime: RuntimeInfo; ffmpeg: FfmpegTools; ffmpeg_integrity: str; ytdlp_version: str | None
    backends: Mapping[str, BackendAvailability]; models_installed: Sequence[bool]   # ModelState.status == "installed"
    models_dir_writable: bool
    free_disk_bytes: int; selected_encoder: str | None; cuda_status: str; credentials_dir_mode: int | None
def collect_issues(inputs: DiagnosticInputs) -> list[DiagnosticIssue]     # pure; sorted error, warning, info, then code
def gather_diagnostic_inputs(ctx: AppContext) -> DiagnosticInputs          # I/O: cached probes, shutil.disk_usage(min over app-data and models_dir), write probe, stat
LOW_DISK_BYTES = 20 * 1024**3
```
Rules and exact copy. The UI shows `summary` and `action` verbatim, and `{…}` placeholders are filled in:

| Code | Condition | Severity / area | summary | action |
|---|---|---|---|---|
| FFMPEG_MISSING | `ffmpeg.ffmpeg is None` | error / ffmpeg | "FFmpeg was not found." | "Reinstall FrameFlow. In development, set FRAMEFLOW_FFMPEG_DIR or put FFmpeg on PATH." |
| FFPROBE_MISSING | `ffmpeg.ffprobe is None` | error / ffmpeg | "ffprobe was not found." | same action |
| FFMPEG_INTEGRITY_FAILED | integrity `mismatch` | error / ffmpeg | "The bundled FFmpeg does not match its pinned hash." | "Reinstall FrameFlow; do not replace files inside the app." |
| YTDLP_MISSING | `ytdlp_version is None` | error / yt-dlp | "No active yt-dlp is installed." | "Restart FrameFlow to restore the bundled yt-dlp, or roll back in Settings → Tools." |
| BACKEND_UNAVAILABLE | per area `ocr`/`asr` unavailable → warning; `separation` → info | warning\|info / area | "{AREA} is unavailable: {detail}." | "Install a model in Settings → Models, then restart the engine from Diagnostics." |
| NO_MODELS_INSTALLED | `models_installed` non-empty and none true | warning / models | "No OCR or ASR model is installed." | "Open Settings → Models and install the model selected for your preset." |
| MODELS_DIR_UNWRITABLE | not writable | error / models | "The models folder cannot be written." | "Choose another models folder in Diagnostics." |
| DISK_SPACE_LOW | `free_disk_bytes < LOW_DISK_BYTES` | warning / storage | "Less than 20 GiB free ({free} GiB)." | "Free disk space or move the models folder to a larger drive." |
| ENCODER_UNAVAILABLE | `selected_encoder is None` | error / encoder | "No working video encoder was found." | "Reinstall FrameFlow; then open Diagnostics and copy the report." |
| CPU_ENCODER_FALLBACK | `selected_encoder == "libx264"` | info / encoder | "Rendering uses the CPU encoder (libx264)." | "Renders will be slower; this is expected without a supported GPU." |
| CUDA_UNAVAILABLE | platform `windows` and `cuda_status != "available"` | info / gpu | "CUDA is not available." | "Install or update the NVIDIA driver to use GPU acceleration." |
| CREDENTIALS_DIR_NOT_PRIVATE | POSIX and `mode & 0o077 != 0` | error / security | "The temporary credentials folder is readable by other users." | "Quit FrameFlow; it recreates the folder with owner-only access on next start." |
| RUNTIME_NOT_UTF8 | `not runtime.utf8_mode` and mechanism ≠ `dev` | error / runtime | "The engine is not running in UTF-8 mode." | "Reinstall FrameFlow." |

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_diagnostics.py  (helper `inputs(**overrides)` builds a healthy DiagnosticInputs: bundled ffmpeg verified,
# ytdlp "2026.01.01", all backends available, one model installed, writable, 100 GiB free, h264_videotoolbox, darwin, mode 0o700)
def test_healthy_inputs_produce_no_issues():
    assert collect_issues(inputs()) == []
def test_missing_ffmpeg_is_error_with_action():
    [i] = collect_issues(inputs(ffmpeg=FfmpegTools(ffmpeg=None, ffprobe=Path("/x/ffprobe"))))
    assert (i.code, i.severity, i.area) == ("FFMPEG_MISSING", "error", "ffmpeg") and i.action.startswith("Reinstall FrameFlow")
def test_integrity_mismatch_and_missing_ytdlp_are_errors(): ...
def test_backend_unavailable_severity_by_area():
    issues = collect_issues(inputs(backends={"ocr": unavailable("not installed"), "asr": available(), "separation": unavailable("not installed")}))
    assert [(i.code, i.area, i.severity) for i in issues] == [("BACKEND_UNAVAILABLE", "ocr", "warning"), ("BACKEND_UNAVAILABLE", "separation", "info")]
def test_low_disk_uses_20_gib_threshold():
    assert collect_issues(inputs(free_disk_bytes=20 * 1024**3)) == []
    assert collect_issues(inputs(free_disk_bytes=20 * 1024**3 - 1))[0].code == "DISK_SPACE_LOW"
def test_encoder_none_is_error_and_libx264_is_info(): ...
def test_cuda_info_only_on_windows(): ...
def test_credentials_dir_mode_checked_only_when_known(): ...    # mode None (Windows) -> no issue; 0o755 -> error
def test_issues_sorted_error_warning_info(): ...
def test_capabilities_route_includes_issues_and_models_dir(api_client, sidecar_settings):
    b = api_client.get("/capabilities").json()
    assert b["models_dir"] == str(sidecar_settings.models_dir) and isinstance(b["issues"], list) and b["free_disk_bytes"] > 0
def test_doctor_exits_1_when_an_error_issue_exists(tmp_path): ...   # env FRAMEFLOW_FFMPEG_DIR=<empty dir> -> exit 1, stdout JSON issues contains FFMPEG_MISSING
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_diagnostics.py -v`
Expected: FAIL with `ModuleNotFoundError: frameflow.diagnostics`.

- [ ] **Step 3: Implement** `diagnostics.py` and the route and `doctor` changes. `gather_diagnostic_inputs` runs on each `/capabilities` request. Only the cheap checks (disk, write probe, stat) are recomputed; probes come from the M1 cache. `credentials_dir_mode` is `None` on Windows or when `<app-data>/tmp/credentials` does not exist yet.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_diagnostics.py tests/engine/test_api_system.py -v && pnpm --filter desktop api:types`
Expected: all passed; `schema.d.ts` regenerated with `DiagnosticIssue`, `RuntimeInfo`.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine/test_diagnostics.py apps/desktop/src/lib/api/openapi.json apps/desktop/src/lib/api/schema.d.ts
git commit -m "feat(engine): derive actionable diagnostics issues for capabilities and doctor"
```

---

## Task 6: Rust bundled runtime, desktop settings and models folder

**Files:**
- Create: `apps/desktop/src-tauri/src/runtime_manifest.rs`, `src/desktop_settings.rs`, `tests/fixtures/sidecars/spawning_sidecar.py`
- Modify: `src/sidecar.rs` (`AppPaths`, `SidecarConfig::bundled`, `extra_env`, `env_remove`, `restart_with`), `src/commands.rs` (`get_models_dir`, `set_models_dir`), `src/lib.rs` (choose config: debug + `FRAMEFLOW_SIDECAR_CMD` → M1 dev path, otherwise bundled; always pass `FRAMEFLOW_MODELS_DIR`), `capabilities/default.json`, `tauri.conf.json`, `tests/sidecar_lifecycle.rs`

**Interfaces:**
- Consumes: M1 `SidecarManager`, `SidecarConfig`, `SidecarState`, `restart_sidecar`; manifest shape (Task 2).
- Produces (Rust):
```rust
pub struct AppPaths { pub resource_dir: PathBuf, pub app_data_dir: PathBuf, pub app_local_data_dir: PathBuf }
#[derive(Deserialize)] pub struct RuntimeManifest { pub schema_version: u32, pub mechanism: String, pub target: String,
    pub app_version: String, pub sidecar_argv: Vec<String>, pub cli_argv: Vec<String>, pub ffmpeg_dir: String,
    pub bundled_tools_dir: String, pub env: BTreeMap<String, String> }
pub const RUNTIME_MANIFEST_SCHEMA_VERSION: u32 = 1; // independent bundle-format version, not DB SCHEMA_VERSION
pub fn load_runtime_manifest(resource_dir: &Path) -> Result<RuntimeManifest, ManifestError>
    // ManifestError::{Missing, Malformed(String), UnsupportedSchema(u32), UnsafePath(String), DisallowedEnv(String)}
#[derive(Serialize, Deserialize, Default)] pub struct DesktopSettings { pub schema_version: u32, pub models_dir: Option<PathBuf> }
pub fn load_desktop_settings(app_data_dir: &Path) -> DesktopSettings            // <app-data>/desktop-settings.json; missing/corrupt -> default (warning)
pub fn save_desktop_settings(app_data_dir: &Path, s: &DesktopSettings) -> io::Result<()>   // write tmp + rename
pub fn default_models_dir(paths: &AppPaths) -> PathBuf                          // app_local_data_dir/models
pub fn effective_models_dir(paths: &AppPaths, s: &DesktopSettings) -> PathBuf
pub fn validate_models_dir(path: &Path, paths: &AppPaths) -> Result<PathBuf, ModelsDirError>
    // ModelsDirError::{NotAbsolute, Missing, NotADirectory, NotWritable, InsideAppBundle}; returns canonical path
impl SidecarConfig { pub fn bundled(paths: &AppPaths, settings: &DesktopSettings) -> Result<SidecarConfig, BundleError> }
impl SidecarManager { pub async fn restart_with(&self, config: SidecarConfig) -> SidecarState }
#[derive(Serialize)] pub struct ModelsDirState { pub path: String, pub is_default: bool }
#[tauri::command] async fn get_models_dir(...) -> Result<ModelsDirState, String>
#[tauri::command] async fn set_models_dir(path: Option<String>, ...) -> Result<SidecarState, String>  // None = reset to default
```
Rules:
- `sidecar_argv[0]` and `ffmpeg_dir`/`bundled_tools_dir` must be relative and must not contain `..` (`UnsafePath`). They resolve against `resource_dir`.
- Manifest `env` keys are allow-listed to `FRAMEFLOW_RUNTIME_MECHANISM` only (`DisallowedEnv`).
- `bundled` sets `extra_env`: `FRAMEFLOW_FFMPEG_DIR`, `FRAMEFLOW_BUNDLED_TOOLS_DIR` (M2's variable; the directory holds the yt-dlp file named per `YTDLP_ASSET_NAMES`), `FRAMEFLOW_MODELS_DIR` (M3's variable) and the manifest env.
- `bundled` sets `env_remove = ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX"]`.
- The dev path also passes `FRAMEFLOW_MODELS_DIR`.
- `InsideAppBundle` applies when the canonical path starts with the canonical `resource_dir`, or on macOS with the `.app` bundle root (`resource_dir.parent().parent()`).
- The writable probe creates and deletes `.frameflow-write-probe-<16 hex>`.
- `set_models_dir` validates, saves, rebuilds the config and calls `restart_with`. On any validation error it returns `Err("<ModelsDirError display>")` without saving.

`tauri.conf.json` additions:
- `productName: "FrameFlow"`, `mainBinaryName: "FrameFlow"`.
- `bundle.active: true`, `bundle.targets: ["app", "dmg", "nsis"]`.
- `bundle.resources` in map form, so the installed `resource_dir()` holds `runtime/`, `ffmpeg/`, `tools/`, `notices/` and `THIRD_PARTY_NOTICES.txt` copied from `src-tauri/resources/`.
- `bundle.windows.nsis.installMode: "currentUser"`.
- `bundle.macOS.signingIdentity: "-"` (ad-hoc, required on Apple Silicon; not distribution signing).
- `bundle.licenseFile` pointing to `resources/THIRD_PARTY_NOTICES.txt`.

Commands go in `capabilities/default.json`.

- [ ] **Step 1: Write the failing tests**

```rust
// src/runtime_manifest.rs #[cfg(test)]
#[test] fn parses_pbs_uv_manifest_and_resolves_argv() { /* argv[0] == resource_dir.join("runtime/python/bin/python3"), rest literal */ }
#[test] fn parses_pyinstaller_manifest() { ... }
#[test] fn rejects_absolute_or_parent_paths() { /* "/usr/bin/python3" and "../python3" -> UnsafePath */ }
#[test] fn rejects_unknown_schema_and_disallowed_env() { /* schema 2 -> UnsupportedSchema(2); env PYTHONPATH -> DisallowedEnv */ }
#[test] fn missing_manifest_is_missing() { ... }
// src/sidecar.rs #[cfg(test)]
#[test] fn bundled_config_sets_ffmpeg_ytdlp_models_env() { /* extra_env contains FRAMEFLOW_FFMPEG_DIR=<res>/ffmpeg,
    FRAMEFLOW_BUNDLED_TOOLS_DIR=<res>/tools, FRAMEFLOW_MODELS_DIR=<local>/models, FRAMEFLOW_RUNTIME_MECHANISM=pbs-uv */ }
#[test] fn bundled_env_removes_python_vars() { /* env_remove ⊇ {PYTHONPATH, PYTHONHOME, VIRTUAL_ENV, CONDA_PREFIX} */ }
// src/desktop_settings.rs #[cfg(test)]
#[test] fn missing_desktop_settings_is_default() { ... }
#[test] fn desktop_settings_roundtrip() { ... }
#[test] fn corrupt_desktop_settings_falls_back_to_default() { /* write "{not json" -> default, file left in place */ }
#[test] fn validate_models_dir_rejects_bad_paths() {
    /* relative -> NotAbsolute; nonexistent -> Missing; a file -> NotADirectory; resource_dir/sub -> InsideAppBundle;
       unix: chmod 0o500 dir -> NotWritable (skip when running as root) */ }
#[test] fn validate_models_dir_accepts_unicode_path() { /* tempdir/"Mô hình" -> Ok(canonical) */ }
#[test] fn default_models_dir_is_under_local_app_data() { ... }
```

```rust
// tests/sidecar_lifecycle.rs
#[tokio::test] async fn forced_kill_reaches_grandchild() {
    /* spawning_sidecar.py: prints a valid ready line, serves /health, spawns a TERM-ignoring grandchild with start_new_session=True on POSIX / same Job Object, no breakaway on Windows; blocks lifespan shutdown but runs the actual stdin EOF watchdog sweep. After manager.shutdown(): Python and detached child are gone within 8 s; assert sweep completed before Rust forced Python down. Add a separate wholly-stubborn fixture for Rust's same-group/Job-Object forced kill. */ }
```

- [ ] **Step 2: Run to verify failure**

Run: `cd apps/desktop/src-tauri && cargo test`
Expected: FAIL with `unresolved module runtime_manifest`.

- [ ] **Step 3: Implement** the modules, commands and `lib.rs` selection. A `BundleError` from `bundled` becomes `SidecarState::Unavailable { reason: "runtime manifest: <error>", exit_code: None, stderr_tail: [] }` so the Diagnostics screen can show it.

- [ ] **Step 4: Run to verify pass**

Run: `make rust-test && (cd apps/desktop/src-tauri && cargo clippy -- -D warnings)`
Expected: all Rust tests pass (unix-only cases ignored on Windows); clippy clean.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src-tauri tests/fixtures/sidecars/spawning_sidecar.py
git commit -m "feat(desktop): launch the bundled runtime from its manifest and add a user-controlled models folder"
```

---

## Task 7: Diagnostics screen and models folder chooser

**Files:**
- Create: `apps/desktop/src/lib/desktop.ts`, `apps/desktop/src/features/diagnostics/DiagnosticsPage.tsx`, `loadDiagnostics.ts`, `ModelsDirSetting.tsx`, `issues.ts`
- Modify: M6's ungated `/diagnostics` placeholder (nav label "Diagnostics") and failure-overlay link. Diagnostics is outside SidecarGate's inert/modal subtree: unavailable/incompatible states must not cover this route. Use connection-store nullable api; never call useApi when the engine is absent. Returning to an engine route re-applies its gate without losing its mounted draft.
- Test: `tests/ui/features/diagnostics/DiagnosticsPage.test.tsx`, `tests/ui/features/diagnostics/ModelsDirSetting.test.tsx`

**Interfaces:**
- Consumes: `ApiLike` from M6 `src/app/providers.tsx`; `ApiError`, `getSidecarConnection`, `onSidecarState`, `restartSidecar` (M1); `components["schemas"]["HealthResponse" | "CapabilitiesResponse" | "DiagnosticIssue"]` (Tasks 4–5); `@tauri-apps/plugin-dialog` `open({ directory: true })`.
- Produces:
```ts
// lib/desktop.ts
export interface ModelsDirState { path: string; is_default: boolean }
export function getModelsDir(): Promise<ModelsDirState>;                         // invoke("get_models_dir")
export function setModelsDir(path: string | null): Promise<SidecarState>;        // invoke("set_models_dir", { path })
// features/diagnostics/loadDiagnostics.ts
export type Section<T> = { ok: true; value: T } | { ok: false; error: ApiError };
export interface DiagnosticsSnapshot { sidecar: SidecarState; health: Section<Health> | null; capabilities: Section<Capabilities> | null }
export function loadDiagnostics(api: ApiLike | null, sidecar: SidecarState): Promise<DiagnosticsSnapshot>   // null sections when sidecar not ready
export function diagnosticsReportText(s: DiagnosticsSnapshot): string           // JSON for "Copy report"; never includes the token
// features/diagnostics/issues.ts
export function sortIssues(issues: DiagnosticIssue[]): DiagnosticIssue[]         // error, warning, info
```
Page layout, top to bottom:
1. Engine state (`SidecarState`). When the state is `unavailable`, show `reason`, `exit_code` and the last 50 lines of `stderr_tail`, with a "Restart engine" button.
2. "Issues" list showing `summary` and `action` verbatim, with a severity badge.
3. "Runtime": mechanism, Python version, executable, UTF-8 mode.
4. "Tools": FFmpeg version, source and integrity, plus the yt-dlp version.
5. "Backends": OCR, ASR and separation status, backend and detail, plus the selected encoder.
6. "Hardware": platform, architecture, CPUs, RAM, CUDA, Metal, VideoToolbox.
7. "Models folder": the `ModelsDirSetting`.
8. Log file locations: `<app-data>/logs/sidecar.log` and `sidecar-stderr.log`, shown as text with a copy button.
9. "Copy report".

`ModelsDirSetting` copy:
- Confirm dialog: "Changing the models folder restarts the engine. Running jobs stop and can be retried. Models already downloaded stay in the old folder; move them yourself or install them again."
- Buttons: "Choose folder…" and "Use default".

- [ ] **Step 1: Write the failing tests**

```tsx
// tests/ui/features/diagnostics/DiagnosticsPage.test.tsx  (mock M6 ApiLike and Tauri invoke)
// Compile the M6 useApi(): ApiLike -> loadDiagnostics boundary; no ApiClient.request requirement.
it("renders runtime, ffmpeg, yt-dlp and selected backends", async () => {
  // health: runtime.mechanism "pbs-uv", ffmpeg_source "bundled", ffmpeg_integrity "verified", ytdlp_version "2026.01.01",
  // asr {status:"available", backend:"faster-whisper"}, selected_encoder "h264_videotoolbox"
  render(<DiagnosticsPage api={api} />);
  expect(await screen.findByText("pbs-uv")).toBeInTheDocument();
  expect(screen.getByText("2026.01.01")).toBeInTheDocument();
  expect(screen.getByText(/faster-whisper/)).toBeInTheDocument();
  expect(screen.getByText("h264_videotoolbox")).toBeInTheDocument();
});
it("lists issues sorted error, warning, info with action text", async () => {
  // capabilities.issues: [info CPU_ENCODER_FALLBACK, error FFMPEG_MISSING, warning DISK_SPACE_LOW]
  const items = await screen.findAllByRole("listitem", { name: /issue/i });
  expect(items.map(i => i.dataset.code)).toEqual(["FFMPEG_MISSING", "DISK_SPACE_LOW", "CPU_ENCODER_FALLBACK"]);
  expect(within(items[0]).getByText(/^Reinstall FrameFlow/)).toBeInTheDocument();
});
it("shows stderr tail and restart button when sidecar unavailable", async () => {
  // sidecar {state:"unavailable", reason:"runtime manifest: missing", exit_code:null, stderr_tail:["boom"]}; api null
  expect(await screen.findByText("boom")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Restart engine" }));
  expect(invoke).toHaveBeenCalledWith("restart_sidecar");
  expect(api.get).not.toHaveBeenCalled();
});
it("keeps health visible when capabilities request fails", async () => {
  // capabilities rejects ApiError{status:500, code:"INTERNAL_ERROR", diagnosticId:"d-1"}
  expect(await screen.findByText("pbs-uv")).toBeInTheDocument();
  expect(screen.getByText(/d-1/)).toBeInTheDocument();
});
it("copied report never contains the API token", async () => {
  // connection token "tok-secret-43…"; click "Copy report"; clipboard text lacks "tok-secret"
});
```

```tsx
// tests/ui/features/diagnostics/ModelsDirSetting.test.tsx
it("shows current folder and default marker", ...);        // get_models_dir -> {path:"/Users/u/…/models", is_default:true} -> text + "(default)"
it("choosing a folder confirms then calls set_models_dir", ...);   // dialog open -> "/Volumes/Big/Mô hình"; confirm -> invoke("set_models_dir",{path:"/Volumes/Big/Mô hình"})
it("keeps the old folder when set_models_dir fails", ...); // invoke rejects "NotWritable" -> error text shown, displayed path unchanged
it("cancelling the confirm dialog changes nothing", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop test -- tests/ui/features/diagnostics`
Expected: FAIL with `Failed to resolve import "@/features/diagnostics/DiagnosticsPage"`.

- [ ] **Step 3: Implement** the components. Use `Promise.allSettled` for the two GETs, so one failed section never blanks the page. Re-run `loadDiagnostics` when `onSidecarState` reports `ready`.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test && pnpm --filter desktop typecheck && pnpm --filter desktop lint`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src tests/ui/features/diagnostics
git commit -m "feat(desktop): add diagnostics screen and models folder chooser"
```

---

## Task 8: Project folder relocation

Canonical Task 12 asks to "verify … project path migration" (line 690). Projects store an absolute `root_path` (canonical line 101), so a moved project folder needs an explicit, verified re-point. M8 adds no routes, so this is a CLI run while the app is closed.

**Files:**
- Create: `engine/frameflow/services/relocate.py`
- Modify: `engine/frameflow/errors.py` (`PROJECT_BUSY`, `ProjectBusy` 409), `engine/frameflow/db/repositories/projects.py` (`update_project_root`), `engine/frameflow/__main__.py` (`relocate-project`)
- Test: `tests/engine/test_relocate.py`

**Interfaces:**
- Consumes: `Database`, `get_project`, `list_projects`, `list_artifacts`, `list_jobs`, `resolve_existing_project_file`, `sha256_file` (M1).
- Produces:
```python
def update_project_root(tx: Transaction, project_id: str, root_path: str) -> Project      # stamps updated_at
@dataclass(frozen=True)
class RelocationReport: checked: int; missing_ids: list[str]; mismatched_ids: list[str]; updated: bool
def relocate_project(db: Database, *, project_id: str, new_root: Path, app_data_dir: Path,
                     verify_hashes: bool = True) -> RelocationReport
    # ProjectRootInvalid (not absolute/dir/writable, inside app-data); DuplicateProjectRoot (another project's root);
    # ProjectBusy (any job of the project queued or running); NotFound.
    # Checks every ready artifact resolves inside new_root and exists (and sha256 matches when verify_hashes);
    # updates root_path only when missing_ids and mismatched_ids are both empty. File checks run outside the write transaction;
    # the write transaction re-checks ProjectBusy before update_project_root.
```
CLI: `python -m frameflow relocate-project --app-data DIR --project-id ID --new-root DIR [--no-verify-hashes]`. It prints the report as JSON. Exit codes: 0 when updated, 1 when refused (missing or mismatched files), 2 on a validation error (message printed, no update).

- [ ] **Step 1: Write the failing tests**

```python
def test_relocate_updates_root_when_all_artifacts_present(app_db, project, make_artifact, tmp_path, app_data_dir):
    make_artifact(kind="source", rel_path="sources/s1/original.mp4", content=b"v")
    new_root = tmp_path / "Dự án đã chuyển"; shutil.move(project.root_path, new_root)
    r = relocate_project(app_db, project_id=project.id, new_root=new_root, app_data_dir=app_data_dir)
    assert r.updated and r.missing_ids == [] and r.checked == 1
    with app_db.read() as c: assert get_project(c, project.id).root_path == str(new_root.resolve())
def test_relocate_refuses_when_artifact_missing_and_leaves_db_unchanged(...): ...   # report.missing_ids == [art.id], updated False, root unchanged
def test_relocate_detects_hash_mismatch_when_verify_hashes(...): ...
def test_relocate_refuses_with_running_job(app_db, project, make_job, ...):
    make_job(kind="render", project_id=project.id, state="running")
    with pytest.raises(ProjectBusy): relocate_project(...)
def test_relocate_rejects_other_project_root_and_app_data(...): ...                  # DuplicateProjectRoot; ProjectRootInvalid
def test_cli_relocate_project_exit_codes(tmp_path, ...): ...                          # subprocess python -m frameflow relocate-project -> 0, then 1 after deleting a file
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_relocate.py -v`
Expected: FAIL with `ModuleNotFoundError: frameflow.services.relocate`.

- [ ] **Step 3: Implement** as specified.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_relocate.py -v && pnpm --filter desktop api:types`
Expected: all passed; `ErrorCode` in `schema.d.ts` includes `PROJECT_BUSY`.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine/test_relocate.py apps/desktop/src/lib/api
git commit -m "feat(engine): add verified project folder relocation command"
```

---

## Task 9: Acceptance tooling (items, report checker, metrics, stage waiting)

**Files:**
- Create: `engine/frameflow/acceptance/__init__.py`, `items.py`, `report.py`, `metrics.py`, `stages.py`
- Modify: `engine/frameflow/__main__.py` (`acceptance` subcommands)
- Test: `tests/engine/test_acceptance_tools.py`, `tests/engine/test_acceptance_metrics.py`

**Interfaces:**
- Consumes: M1 domain enums, DB schema (read-only), psutil, and M2 compute_source_review (the sole review-state derivation; R7).
- Produces:
```python
# items.py
Platform = Literal["mac", "windows", "any"]
@dataclass(frozen=True)
class AcceptanceItem: id: str; title: str; canonical_ref: str; platforms: tuple[Platform, ...]
                      performer: Mapping[Platform, Literal["agent", "user", "agent+user"]]
ACCEPTANCE_ITEMS: tuple[AcceptanceItem, ...]          # exactly the IDs listed in Task 10's runbook, in order
# report.py
STATUSES = ("observed", "partially verified", "blocked", "unverified"); RESULTS = ("meets", "does not meet", "n/a")
@dataclass(frozen=True)
class ReportRow: item_id: str; platform: str; status: str; result: str; evidence: str; notes: str
def parse_report(markdown: str) -> list[ReportRow]    # rows of the table under "## Acceptance items"
def check_report(rows: Sequence[ReportRow], items: Sequence[AcceptanceItem], *, evidence_root: Path | None = None) -> list[str]
def render_report_skeleton(items: Sequence[AcceptanceItem]) -> str   # every row status "unverified", result "n/a", notes "not run"
# metrics.py
def open_read_only(app_data_dir: Path) -> sqlite3.Connection        # file:<db>?mode=ro (URI built with Path.as_uri)
def find_sidecar_pids() -> list[int]                                 # cmdline contains "frameflow.sidecar" or exe stem "frameflow-sidecar"
@dataclass(frozen=True)
class RssSample: t_ms: int; pids: tuple[int, ...]; tree_rss_bytes: int; system_used_bytes: int
def sample_process_tree(root_pid: int) -> RssSample
def dir_size_bytes(path: Path) -> int
@dataclass(frozen=True)
class SourceOutcome: source_id: str; classification: Literal["ready", "needs_attention", "failed", "incomplete"]
                     furthest_completed_kind: str | None; stopped_at: tuple[str, str, str | None] | None  # (kind, state, error_code)
                     needs_review_segments: int; reasons: tuple[str, ...]
@dataclass(frozen=True)
class BatchMetrics: batch_id: str; source_count: int; wall_time_ms: int | None; per_kind_ms: Mapping[str, int]
                    outcomes: tuple[SourceOutcome, ...]; incomplete: bool
def batch_metrics(conn: sqlite3.Connection, batch_id: str) -> BatchMetrics
def annotate_thresholds(*, platform: str, peak_tree_rss_bytes: int, installed_ram_bytes: int, min_free_disk_bytes: int,
                        source_duration_ms: int, per_kind_ms: Mapping[str, int]) -> dict[str, Literal["within", "exceeds", "not measured"]]
# stages.py
def wait_for_stage(app_data_dir: Path, *, kind: JobKind, source_id: str | None = None, settle_s: float = 10.0,
                   timeout_s: float = 1800.0, poll_s: float = 1.0) -> Job      # TimeoutError on timeout
def latest_batch_id(conn: sqlite3.Connection) -> str | None
JOB_DUMP_SCHEMA_VERSION = 1  # independent evidence format, not DB SCHEMA_VERSION
def job_dump(conn: sqlite3.Connection, source_id: str) -> dict[str, object]
    # schema_version=JOB_DUMP_SCHEMA_VERSION, project_id, source {id, source_path, source_hash, active_extraction_id, editor_revision},
    # jobs:[{id,kind,state,error_code,attempts,max_attempts,active_attempt_id,next_job_id,revision,output_artifact_id}],
    # attempts:[{id,job_id,attempt_number,state,error_code,started_at,finished_at}],
    # provider_requests:[{id,job_attempt_id,provider,operation,request_hash,status,acknowledged_at,
    #                    reserved_cost,created_at,resolved_at}], # source ownership resolved by join through JobAttempt -> Job
    # artifacts:[{id,kind,path,sha256,status,producer_step,producer_config_hash}],
    # snapshots:[{id,body.editor_revision,canonical_sha256}], review: dataclasses.asdict(compute_source_review(...))
    # explicit allow-list only, use these actual M1 field names; no tokens/cookies/keys,
    # provider bodies, response payloads, arbitrary error details or credential filesystem paths

```
Classification: call M2 `compute_source_review(conn, source)` for every source, including its latest-chain selection and authoritative reason strings. Map its processing/pending state to report `incomplete`; preserve `ready`, `needs_attention` and `failed` exactly. Cancelled chains are `needs_attention`, reason `cancelled`; active review flags use `segments_need_review`. Use the helper's chosen frontier for stopped_at and selected chain for furthest_completed_kind. Do not walk the first-ever chain or invent human prose reason strings. Tests compare serialized review state/reasons with M2's API output, including a failed old chain followed by a successful later chain.

`wall_time_ms` = max over the batch's jobs of `finished_at` (or `updated_at` for `waiting_review`) minus `batch.started_at`. It is `None` when any source is incomplete. `per_kind_ms` sums `finished_at − started_at` per job kind. `annotate_thresholds` uses the Global Constraints limits: ASR is the `extract` kind when the batch mode is asr, and render is `render` plus `preview_render`.

CLI (`python -m frameflow acceptance <cmd>`). Each command prints JSON or Markdown to stdout or to `--out`:
- `items`
- `skeleton`
- `check REPORT.md [--evidence-root DIR]`: exit 1 on problems.
- `baseline --app-data D --project-root P --models-dir M --out F`: dir sizes and `shutil.disk_usage`.
- `latest-batch --app-data D`
- `sample --app-data D --batch-id B --interval 1 --out rss.csv [--pid N]`: samples until no job of B is queued or running for 60 s; then writes a distinct summary derived from --out (`rss.csv` -> `rss-summary.json`, `rss-render.csv` -> `rss-render-summary.json`); refuses overwriting existing evidence unless explicitly requested. Include min free disk and sample timestamps.
- `batch-report --app-data D --batch-id B --baseline F --rss rss-summary.json --rss rss-render-summary.json --out report.md`: Accept repeatable --rss paths; aggregate peak RSS/system memory as maxima and free disk as the minimum across all stages, retaining each summary path in report provenance. Markdown table with outcomes, wall time, per-kind times, peak RSS, disk growth (project, app-data, models) and threshold annotations.
- `wait-stage --app-data D --kind K [--source-id S] [--settle 10] [--timeout 1800]`: exit 0 when reached, 2 on timeout.
- `job-dump --app-data D --source-id S`

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/test_acceptance_tools.py
EXPECTED_IDS = (["PKG-%02d" % i for i in range(1, 14)] + ["ACC-%02d" % i for i in range(1, 31)])
def test_acceptance_items_cover_canonical_tasks_12_and_13():
    assert [i.id for i in ACCEPTANCE_ITEMS] == EXPECTED_IDS
    assert all(i.canonical_ref and i.platforms and set(i.performer) == set(i.platforms) for i in ACCEPTANCE_ITEMS)
def test_windows_items_are_always_user_performed():
    assert all(i.performer["windows"] == "user" for i in ACCEPTANCE_ITEMS if "windows" in i.platforms)
def test_skeleton_has_one_row_per_item_platform_and_checks_clean():
    rows = parse_report(render_report_skeleton(ACCEPTANCE_ITEMS))
    assert len(rows) == sum(len(i.platforms) for i in ACCEPTANCE_ITEMS) and check_report(rows, ACCEPTANCE_ITEMS) == []
def test_check_report_rejects_missing_and_duplicate_rows(): ...
def test_check_report_rejects_observed_without_evidence():
    rows = [row("ACC-01", "mac", "observed", "meets", evidence="", notes="")]
    assert any("ACC-01/mac" in p and "evidence" in p for p in check_report(rows, [item("ACC-01", ("mac",))]))
def test_check_report_rejects_pass_wording_and_unknown_status():
    for status in ("passed", "pass", "done", "verified"):
        assert check_report([row("ACC-01", "mac", status, "meets", "work/x", "")], [item("ACC-01", ("mac",))])
def test_check_report_requires_reason_for_blocked_and_unverified(): ...  # notes "" -> problem; result must be "n/a"
def test_check_report_rejects_platform_not_in_item(): ...
def test_check_report_evidence_root_requires_existing_paths(tmp_path): ...
```

```python
# tests/engine/test_acceptance_metrics.py   (uses M1 fixtures app_db, make_batch, make_source_video, make_job, frozen_clock)
def test_batch_metrics_classifies_ready_needs_attention_failed(app_db, make_batch, make_source_video, make_job, frozen_clock):
    # batch started at T0; source A: extract->translate->tts->preview_render all completed (last finished T0+600 s);
    # source B: tts waiting_review error_code "PROVIDER_OUTCOME_UNKNOWN"; source C: download failed "SOURCE_UNAVAILABLE"
    m = batch_metrics(open_read_only(app_data_dir), batch.id)
    assert {o.source_id: o.classification for o in m.outcomes} == {a.id: "ready", b.id: "needs_attention", c.id: "failed"}
    assert next(o for o in m.outcomes if o.source_id == b.id).reasons == ("PROVIDER_OUTCOME_UNKNOWN",)
    assert m.wall_time_ms == 600_000 and not m.incomplete
def test_needs_review_segments_make_source_needs_attention(...): ...     # chain completed but 2 active segments needs_review -> reasons ("segments_need_review",)
def test_latest_successful_chain_supersedes_older_failed_chain(...): ...
def test_cancelled_chain_is_needs_attention_and_api_reasons_match(...): ...
def test_job_dump_exposes_source_hash_and_redacted_provider_history_across_attempts(...): ...
def test_two_rss_summaries_keep_both_stages_and_aggregate_max_peak(...): ...
def test_running_job_makes_batch_incomplete_and_wall_time_none(...): ...
def test_open_read_only_cannot_write(app_db, app_data_dir):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        open_read_only(app_data_dir).execute("UPDATE projects SET name = 'x'")
def test_sample_process_tree_includes_child_pid():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try: assert child.pid in sample_process_tree(os.getpid()).pids
    finally: child.kill()
def test_annotate_thresholds_never_says_pass():
    a = annotate_thresholds(platform="mac", peak_tree_rss_bytes=9 * 1024**3, installed_ram_bytes=16 * 1024**3,
                            min_free_disk_bytes=25 * 1024**3, source_duration_ms=300_000, per_kind_ms={"render": 500_000})
    assert a["peak_memory"] == "exceeds" and a["free_disk"] == "within" and a["render_speed"] == "within"
    assert set(a.values()) <= {"within", "exceeds", "not measured"}
def test_windows_memory_threshold_is_60_percent_of_ram(): ...
def test_wait_for_stage_returns_running_job_and_times_out(app_db, make_job, app_data_dir):
    job = make_job(kind="tts", state="running")
    assert wait_for_stage(app_data_dir, kind=JobKind.tts, settle_s=0, timeout_s=2).id == job.id
    with pytest.raises(TimeoutError): wait_for_stage(app_data_dir, kind=JobKind.render, settle_s=0, timeout_s=0.5, poll_s=0.1)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/test_acceptance_tools.py tests/engine/test_acceptance_metrics.py -v`
Expected: FAIL with `ModuleNotFoundError: frameflow.acceptance`.

- [ ] **Step 3: Implement** the package and CLI. `ACCEPTANCE_ITEMS` holds exactly the table in Task 10 (IDs, titles, canonical refs, platforms, performers).

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/test_acceptance_tools.py tests/engine/test_acceptance_metrics.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/acceptance engine/frameflow/__main__.py tests/engine/test_acceptance_tools.py tests/engine/test_acceptance_metrics.py
git commit -m "feat(acceptance): add item registry, report checker, batch metrics and stage waiting tools"
```

---

## Task 10: Runbook, report and operations documents

**Files:**
- Create: `docs/phase-1-release-checklist.md`, `docs/phase-1-acceptance-report.md`, `docs/phase-1-operations.md`, `packaging/windows/clean-target.wsb`

**Interfaces:**
- Consumes: Tasks 1–9 commands; `ACCEPTANCE_ITEMS`.
- Produces: the runbook executed in Tasks 11–12. The skeleton report table is produced by `uv run python -m frameflow acceptance skeleton` and passes `acceptance check`.

- [ ] **Step 1: Write `docs/phase-1-acceptance-report.md`**

Generate it with `uv run python -m frameflow acceptance skeleton > docs/phase-1-acceptance-report.md`, then add these sections:
- "Run metadata": app version, commit, mechanism, pins versions, and per platform the machine model, OS build, GPU/driver and run-id.
- "Fixtures": ID, origin (URL or local), SHA-256, duration, resolution, mode. No media is committed.
- "Measured batch": paste the `batch-report` outputs for Mac and Windows.
- "Deviations".

- [ ] **Step 2: Write `docs/phase-1-release-checklist.md`** with the sections below, copied exactly. Every item has: **Performer** (`agent`, `user`, `agent+user`; Windows rows are always `user`), **Preconditions**, **Steps**, **Expected**, **Evidence** (files under `work/acceptance/<run-id>/<ID>/`). Status rules go at the top: use only `observed` / `partially verified` / `blocked` / `unverified`, fill `Result` separately, and never infer quality from an exit code.

  Variables used below:
  - Mac: `AD="$HOME/Library/Application Support/app.frameflow.desktop"`, `APP=/Applications/FrameFlow.app`, `RES="$APP/Contents/Resources"`, `CLI` is an argv array, never one executable string with embedded flags: `CLI=("$RES/runtime/sidecar/frameflow-sidecar")` (pyinstaller) or `CLI=("$RES/runtime/python/bin/python3" -I -X utf8 -m frameflow)` (pbs-uv); invoke `"${CLI[@]}" <args>`. Both perform the bundle-aware bootstrap from Task 2.
  - Windows (PowerShell): `$AD="$env:APPDATA\app.frameflow.desktop"`, `$APP="$env:LOCALAPPDATA\FrameFlow"`, `$RES=$APP`, and `$CLI` stores the executable path, `$CLIArgs` the separate string array of arguments from the manifest; invoke `& $CLI @CLIArgs <args>`. Both perform Task 2 bundle-aware bootstrap.
  - `EV=work/acceptance/<run-id>/<ID>`.

  **A. Build (PKG-01 Mac: agent; PKG-02 Windows: user)**
  1. Preconditions: `docs/phase-1-feasibility-results.md` has the `Packaging mechanism:` line. `packaging/build-config.toml` copies the decision and extras. Pins carry real hashes.
  2. Mac: `make packaging-test && make bundle TARGET=aarch64-apple-darwin 2>&1 | tee $EV/build.log`, then `make verify-bundle TARGET=aarch64-apple-darwin RESOURCES=apps/desktop/src-tauri/resources | tee $EV/verify-staged.txt`, then `make verify-bundle … RESOURCES="apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app/Contents/Resources" | tee $EV/verify-app.txt`, then `shasum -a 256 apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/*.dmg > $EV/dmg.sha256; du -sh …/FrameFlow.app > $EV/size.txt`.
  3. Windows (Git checkout on the RTX machine with Rust MSVC toolchain, VS Build Tools C++, Node/pnpm, uv; PowerShell): `uv sync --extra dev; uv run pytest tests/packaging; uv run python packaging/scripts/fetch_pinned.py --target x86_64-pc-windows-msvc [--with-python]; uv run python packaging/scripts/build_runtime.py --target x86_64-pc-windows-msvc; pnpm install --frozen-lockfile; pnpm --filter desktop tauri build --target x86_64-pc-windows-msvc *> $EV\build.log; uv run python packaging/scripts/verify_bundle.py --target x86_64-pc-windows-msvc --resources apps/desktop/src-tauri/resources --pins packaging/pins > $EV\verify-staged.txt; Get-FileHash apps/desktop/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/*.exe > $EV\installer.sha256`.
  4. Expected: both verify outputs end with `0 problems`. The smoke summary shows the chosen mechanism, `ffmpeg_source bundled`, `ffmpeg_integrity verified`, `utf8_mode True`. Record the installer size.

  **B. Clean-target install and launch (PKG-03, PKG-04, PKG-05)**
  - Mac (user, agent runs checks):
    - Target: a macOS VM in UTM on the M1 Pro (preferred), or a new standard user account with no Homebrew in `PATH`. Record which.
    - In the target, `which -a python3 ffmpeg ffprobe > $EV/which.txt`. Expected: no `ffmpeg`/`ffprobe`; only `/usr/bin/python3` may appear.
    - Copy the `.dmg`, drag FrameFlow to Applications. If Gatekeeper blocks the unsigned app, right-click → Open (or `xattr -dr com.apple.quarantine "$APP"`). Record which.
    - Launch, then open Diagnostics. Expected:
      - Runtime mechanism matches. The executable path is inside `$APP/Contents/Resources/runtime/`.
      - FFmpeg source is bundled, integrity verified.
      - yt-dlp version equals `packaging/pins/yt-dlp.json`.
      - No `error` issues except model/backend warnings.
    - `ps -axo pid,ppid,command | grep -i -E "frameflow|ffmpeg|python" > $EV/ps.txt` and `lsof -p <sidecar pid> | grep -E -i "python|ffmpeg" > $EV/lsof.txt`. Expected: every path is under `$APP`.
    - `ls -la "$AD/tools" > $EV/tools.txt` (M2's baseline copy location). Expected: a yt-dlp executable whose SHA-256 equals the pin.
    - `cat "$RES/THIRD_PARTY_NOTICES.txt" | head -50 > $EV/notices-head.txt`.
    - Screenshot `$EV/diagnostics.png`.
    - Render smoke: create a project under `~/Desktop/Dự án thử`, import `fixtures/media/synthetic/` short clip, choose extraction mode `embedded` (or type two segments manually), type Vietnamese text, disable voice for all segments, render. Expected: an MP4 in `outputs/<source>/<snapshot>/<attempt-number>/` that plays. Save `$EV/render-ffprobe.json` via `"$RES/ffmpeg/ffprobe" -v error -show_format -show_streams -of json <mp4>`.
  - Windows (user):
    - Clean target is Windows Sandbox (Windows 11 Pro: enable "Windows Sandbox" in Windows Features). Copy the installer to `C:\FrameFlowDrop`, create `C:\FrameFlowEvidence`, open `packaging\windows\clean-target.wsb`. It maps `C:\FrameFlowDrop` read-only and `C:\FrameFlowEvidence` read-write, with networking enabled.
    - If Sandbox is unavailable (Home edition), use a new local user account and record that.
    - In the sandbox: `where.exe python py ffmpeg ffprobe *> C:\FrameFlowEvidence\where.txt`. Expected: not found.
    - Run the installer (SmartScreen: More info → Run anyway; record it). Launch FrameFlow.
    - Same Diagnostics expectations as Mac. Also: `Get-Process | Where-Object { $_.Path -like "*FrameFlow*" } | Select-Object Id,Path > C:\FrameFlowEvidence\ps.txt`; `Get-ChildItem "$env:APPDATA\app.frameflow.desktop\tools" -Recurse > C:\FrameFlowEvidence\tools.txt`; screenshot.
    - Render smoke as on Mac, with project path `C:\Users\WDAGUtilityAccount\Desktop\Dự án thử`.
    - Expected in Sandbox: Diagnostics shows CUDA unavailable (info) and selected encoder `libx264` (info). This is the PKG-10 Windows evidence.
    - Copy `C:\FrameFlowEvidence` to `work\acceptance\<run-id>\PKG-03\` before closing the Sandbox (it is wiped on close).

  **C. Models folder (PKG-06; Mac agent+user, Windows user)**
  1. Diagnostics → Models folder → Choose folder… → create and select `<Desktop>/Mô hình FrameFlow` → confirm. Expected: engine restarts to ready, path shown without "(default)".
  2. Settings → Models → install the Task 0-selected ASR model. Expected: the progress bar moves (M6/M3) and the files appear under the chosen folder (`ls -R` / `Get-ChildItem -Recurse` > `$EV/models-tree.txt`). Nothing new appears under `$AD/models`.
  3. Negative checks: choose a file → error `NotADirectory`; choose a folder inside `$APP` → `InsideAppBundle`. The displayed folder is unchanged.
  4. "Use default" → the path returns to `<local app data>/models` and the backend shows unavailable until reinstall or move. This is expected and documented.

  **D. Diagnostics actionable error (PKG-07)**
  1. Mac (agent): `cp -R "$APP" /tmp/FrameFlow-tamper.app && printf x >> /tmp/FrameFlow-tamper.app/Contents/Resources/ffmpeg/ffmpeg`, then launch the copy (ad-hoc signature now invalid: `codesign --force --deep --sign - /tmp/FrameFlow-tamper.app`). Expected: Diagnostics shows `FFMPEG_INTEGRITY_FAILED` with the action "Reinstall FrameFlow; do not replace files inside the app." Screenshot. Delete the copy afterwards.
  2. Windows (user): copy `$APP` to `C:\Temp\FrameFlowTamper`, append a byte to `ffmpeg\ffmpeg.exe`, run `C:\Temp\FrameFlowTamper\FrameFlow.exe`. Same expectation.
  3. Both: `"${CLI[@]}" doctor > $EV/doctor.json` (exit code recorded). Expected: JSON with `issues`.

  **E. Shutdown leaves no processes (PKG-08)**
  1. Start a render of a ≈5-minute source. Mac: `pgrep -fl "ffmpeg"` shows the bundled ffmpeg. Windows: `Get-Process ffmpeg | Select Id,Path`.
  2. Graceful quit (Mac `osascript -e 'quit app "FrameFlow"'`; Windows close the main window). After 15 s: Mac `pgrep -fl "FrameFlow|frameflow|ffmpeg|yt-dlp" > $EV/after-quit.txt`; Windows `Get-Process | Where-Object { $_.Path -like "*FrameFlow*" -or $_.Name -in "ffmpeg","ffprobe","yt-dlp" } > $EV\after-quit.txt`. Expected: empty.
  3. Repeat during a URL download (yt-dlp running).
  4. Repeat with a hard kill: Mac `pkill -9 -x FrameFlow`; Windows `taskkill /F /IM FrameFlow.exe`. Expected: empty after 15 s.

  **F. Hardware probes (PKG-09, PKG-10)**
  - Windows RTX machine, installed normally (user):
    - Diagnostics shows CUDA available and the selected encoder `h264_nvenc`. Screenshot.
    - During an ASR extraction, run `nvidia-smi > $EV\nvidia-smi.txt`. Expected: when the Task 0 ASR backend uses CUDA, the FrameFlow sidecar process is listed with GPU memory.
    - After a render, `ffprobe` of the output shows H.264, and the output `manifest.json` renderer entry names `h264_nvenc`.
  - Mac (agent+user): Diagnostics shows `h264_videotoolbox`. After a render, the manifest renderer entry names it.
  - CPU fallback (PKG-10): Windows Sandbox evidence from B. On Mac, mark `unverified` unless the render milestone exposes a documented hardware-encoder override; never simulate.

  **G. Permissions and relocation (PKG-11, PKG-12)**
  - Permissions:
    - Mac: `stat -f "%Sp %Su" "$AD" "$AD/tmp/credentials" > $EV/perms.txt`. Expected: `drwx------` owned by the user for `tmp/credentials`.
    - Windows: `icacls "$AD\tmp\credentials" > $EV\perms.txt`. Expected: only the user, SYSTEM and Administrators.
  - Relocation:
    1. Quit the app.
    2. Move the project folder to a new path containing Vietnamese characters.
    3. Run `"${CLI[@]}" relocate-project --app-data "$AD" --project-id <id> --new-root "<new>" > $EV/relocate.json` (project ID from Diagnostics → Copy report, or from `acceptance job-dump`). Expected: exit 0, `updated: true`.
    4. Relaunch, open the project, play the preview, render. Expected: works.
    5. Negative: delete one source file in a second moved copy, then relocate. Expected: exit 1 with `missing_ids`, and the DB still points at the old root.

  **H. Signing and notarization (PKG-13; any; agent)**: Confirm that section L of this document exists and that the app is labelled unsigned/personal in the release notes.

  **I. Functional acceptance (ACC-01…ACC-07, ACC-14…ACC-29)**
  Use the installed app, never `tauri dev`. Each item gives exact actions and expectations:
  - ACC-01 Local MP4 end to end: new project → import a local ≈1-minute Chinese MP4 → extraction → translate → TTS → edit one segment → render. Expected: Vietnamese subtitle and voice in the output MP4; `vi.srt`, `vi.vtt` and `manifest.json` beside it; the source hash is unchanged (`shasum -a 256` / `Get-FileHash` vs the DB `source_hash` from `acceptance job-dump`).
  - ACC-02 / ACC-03 Bilibili / Douyin: import cookies.txt in Settings → Source credentials, paste one accessible URL, run to render. Expected: credential status `working`; output produced. If access is unavailable, mark `blocked` with the error code shown.
  - ACC-04 yt-dlp update and rollback: Settings → Tools → Update. Expected: new version active, `GET /tools` shows the previous version retained. Then Roll back: the previous version is active. Diagnostics shows each.
  - ACC-05 OCR mode: burned-in clip, region drawn on a sample frame. Compare 20 cues against the reference: timestamps within 500 ms, text acceptable. Record counts.
  - ACC-06 ASR mode: same as ACC-05 with a spoken clip. On Windows, note CUDA use.
  - ACC-07 Combined look: blur mask over the original subtitles, image watermark, Vietnamese subtitle style, 9:16 crop, music mode `background_only` (separation required), voice/original volume set. Expected (user viewing and listening): blur covers the source text, the watermark is readable and not mirrored, no Chinese speech is audible in the background, and voice levels are balanced. Save 3 frames with `"$RES/ffmpeg/ffmpeg" -ss <t> -i <mp4> -frames:v 1 $EV/frame-<t>.png`.
  - ACC-14 Dedupe: import a batch with a new accessible URL plus its duplicate, and a new local file plus its duplicate. Expected: 201 BatchCreateResponse with per-item outcome="created"/"duplicate", one source per stable identity. Repeat an all-duplicate request: 422 VALIDATION_FAILED with details.items duplicate outcomes and no new batch/source. Match M2 batch intake; do not expect a 409 per-row HTTP response.
  - ACC-15 Cache reuse: after translating, save that exact set of segment IDs and semantic request context/settings. Submit a valid TranslateRequest with explicit segment_ids containing the same entire chunk target set and current expected_editor_revision (scope=null), not an empty stale selector. Keep source text, neighbours, profile, glossary, provider/model and chunk partition unchanged so request_hash matches the prior cached entry. Then request voice for unchanged segments. Expected: jobs complete through cache hits, prior and new request hashes/cache identity agree, no new provider_requests rows (job-dump before/after). Inspect worker/cache-hit evidence too: a 422 or no-op is a failure of this cache test.
  - ACC-16 Output manifest: open `manifest.json`. Expected: source hash, extraction ID, editor_revision, segment content hashes, voice/font/image/separation hashes, speed mapping, provider/model IDs, renderer version; `grep -i -E "key|token|cookie|bearer"` finds no secret values.
  - ACC-17 Retention cleanup: run cleanup (M5 action) after rendering twice. Expected: artifacts pinned by the retained snapshot remain (hashes listed in the manifest still exist).
  - ACC-18 Spend cap: set a provider daily cap below the next request's reservation and translate. Expected: job `waiting_review` / `SPEND_CAP_REACHED`; no `sent` row.
  - ACC-19 Redaction: after ACC-02 and ACC-18, `grep -c -E "<first 8 chars of the API key>|SESSDATA=|sessionid=" "$AD/logs/"*.log`. Expected: 0. On Windows use `Select-String`.
  - ACC-20 Segment commands: in the editor, create, edit, split, merge and delete segments, then save. Reload. Expected: changes persist; the split creates two IDs; a merged pair cannot be non-adjacent.
  - ACC-21 Hybrid mismatch: hybrid mode on a clip whose burned-in text differs from the speech. Expected: `needs_review` suggestion; ASR text kept; no duplicate segment.
  - ACC-22 outcome_unknown: during TTS, cut the network after the request is sent (disable Wi-Fi), or use ACC-12's kill. Expected: `waiting_review` / `PROVIDER_OUTCOME_UNKNOWN`; retry demands the possible-charge acknowledgement.
  - ACC-23 Reconnect ordering: while a batch runs, Diagnostics → Restart engine. Expected: the UI shows starting → ready, and the batch list matches `acceptance batch-report` after ≤ 15 s, with no state going backwards.
  - ACC-24 Snapshot stability: queue a render, then edit a segment and the style before it starts. Expected: output and SRT/VTT match the queued revision (compare text with the snapshot JSON).
  - ACC-25 Solid mask: a solid RGBA mask renders opaque at the right place (frame grab).
  - ACC-26 Immutable watermark: after the batch import, replace or delete the watermark in the preset. Expected: the existing source output still uses the original image (hash in manifest unchanged).
  - ACC-27 Output-time SRT/VTT: speed 2.0 on a 10-second clip. Expected: MP4 ≈ 5 s, last cue end ≤ 5 s. Speed 0.5: ≈ 20 s.
  - ACC-28 Seek and voice sync: in the editor preview, seek 10 times across the clip, change rate to 1.5, pause/play. Expected: video and generated voice stay aligned (no audible lag beyond lip-level), and no stalls. Mac = WKWebView, Windows = WebView2; uses the transport selected by Task 0.
  - ACC-29 JASSUB vs preview-render: same timestamp frame from the editor preview (screenshot) and from the preview-render MP4 (frame grab). Expected: same line breaks, font and position within a few pixels; differences recorded.

  **J. Measured batch (ACC-08; Mac agent+user, Windows user)**
  - Preconditions:
    - 10 sources of about 5 minutes each (local MP4s or accessible URLs) of one kind, matching one extraction mode. Record IDs and hashes in "Fixtures".
    - Acceptance preset: chosen mode (ASR, or OCR with a region), sample FPS 2.0, separation `auto`, music mode `background_only`, crop 9:16, one blur mask, text watermark "FrameFlow test", default fitting, `auto_run_until = preview_rendered`.
    - Provider spend caps set to at least 1.5× the estimate for 50 minutes of content.
    - Selected models installed. ≥ 20 GiB free.
  - Steps:
    1. `uv run python -m frameflow acceptance baseline --app-data "$AD" --project-root "<P>" --models-dir "<M>" --out $EV/baseline.json`.
    2. Create the batch with the preset and start it. Then `B=$(uv run python -m frameflow acceptance latest-batch --app-data "$AD")`.
    3. In a second terminal: `uv run python -m frameflow acceptance sample --app-data "$AD" --batch-id $B --interval 1 --out $EV/rss.csv`. It exits by itself when the batch is idle.
    4. When the review list settles, screenshot the review list and write down each needs_attention reason shown by the UI (`$EV/ui-reasons.txt`).
    5. Click "Render all ready". Wait for the renders (the sampler is restarted with the same command and `--out $EV/rss-render.csv`).
    6. `uv run python -m frameflow acceptance batch-report --app-data "$AD" --batch-id $B --baseline $EV/baseline.json --rss $EV/rss-summary.json --rss $EV/rss-render-summary.json --out $EV/batch-report.md`.
    7. Listen to and watch 3 of the 10 outputs fully. In `$EV/quality.md`, record per source the cue count, unacceptable translations, unintelligible voice cues, subtitle timing problems.
  - Expected:
    - Every source ends `ready`, `needs_attention` or `failed`; none `incomplete`.
    - UI reasons equal `batch-report` reasons (differences recorded).
    - Wall time, peak tree RSS and disk growth are recorded, with threshold annotations copied into the report.
    - Failures are listed with error codes.
    - Windows runs the same steps in PowerShell (`$EV` paths with backslashes).

  **K. Restart recovery (ACC-09 download, ACC-10 separation, ACC-11 extraction, ACC-12 TTS, ACC-13 render; both platforms)**
  For each stage:
  1. Prepare a fresh source (a URL for ACC-09; a ≈5-minute local MP4 otherwise; preset separation `required` for ACC-10). For stages after download, save `acceptance job-dump --app-data "$AD" --source-id <id>` as `$EV/source-before.json`. Resolve `source.source_path` against P and find the ready `kind=source` artifact with that exact path in `artifacts`; require its SHA-256 to equal `source.source_hash`. Hash the resolved file and save artifact ID, relative path and hash in `$EV/before-source.json` plus `$EV/before.sha256`. Use that recorded path, which may contain `generations/<attempt-id>/`; never construct an old fixed original-file path. On Windows compute the same hash with `Get-FileHash -Algorithm SHA256`.
  2. Start it, then `uv run python -m frameflow acceptance wait-stage --app-data "$AD" --kind <download|separate|extract|tts|render> --settle 10`.
  3. When it exits 0, record job-dump as jobs-before-restart.json (including provider requests), then quit gracefully (Mac `osascript -e 'quit app "FrameFlow"'`; Windows close the window). For ACC-13 also do a second run with the hard kill from E4.
  4. After 15 s, save the process check as in E2 to `$EV/after-quit.txt`. Expected: empty.
  5. Relaunch and run: `uv run python -m frameflow acceptance job-dump --app-data "$AD" --source-id <id> > $EV/jobs-after-restart.json`. Expected:
     - Inspect the interrupted JobAttempt: it records interruption rather than requiring the parent job to stay failed. Ordinary local work with attempts left is automatically requeued and may already be queued/running/completed when inspected. Exhausted retries stay failed/SIDECAR_INTERRUPTED. For any unresolved sent/outcome_unknown provider request across attempts, the job stays waiting_review/PROVIDER_OUTCOME_UNKNOWN with no extra ProviderRequest status=sent/succeeded row until explicit acknowledgement (R20).
     - Hash the same artifact ID/path recorded in `before-source.json` again as `after.sha256`; it equals `before.sha256` and the current DB `source_hash`. Preserve both evidence files. Do not substitute the newest artifact path for the pinned before-test source.
     - For ACC-09, incomplete attempt data is not registered as source media. A successful automatic retry may already have registered its new attempt-qualified source; verify only complete artifacts were promoted and old partials remain unregistered.
  6. For auto-recovered local work, wait for its new attempt and chain continuation; do not click Retry on an already queued/running/completed job. For exhausted or provider-unknown cases, explicitly retry in the UI (acknowledge charge uncertainty when required). The new attempt uses a new attempt-qualified work/output path; old attempts and their registered artifacts remain unchanged. Save jobs-after-retry.json and compare provider request IDs/states. A separate exhausted-attempt fixture must cover the manual retry path.

  **L. Future release work: signing and notarization (not performed in phase 1)**
  - macOS:
    - Apple Developer ID Application certificate.
    - Hardened runtime with entitlements limited to what the runtime needs (record whether the selected backends need `com.apple.security.cs.allow-unsigned-executable-memory` or `disable-library-validation`).
    - Sign every nested Mach-O inside `Contents/Resources` (Python, `.so`/`.dylib`, ffmpeg, ffprobe, yt-dlp) before the app, without `--deep` shortcuts.
    - `xcrun notarytool submit <dmg> --wait`, then `xcrun stapler staple`.
    - The runtime-downloaded yt-dlp updates sit outside the signed bundle; document their quarantine behaviour.
  - Windows:
    - OV/EV Authenticode certificate.
    - `signtool sign /fd SHA256 /tr <RFC3161 URL> /td SHA256` on `FrameFlow.exe`, the sidecar executables/DLLs and the NSIS installer.
    - SmartScreen reputation builds over time.
  - Both:
    - If an auto-updater is added later, use Tauri updater keys.
    - Re-run sections A–B on signed builds.
    - FFmpeg GPL obligations when distributing (source offer plus the notices already shipped).

- [ ] **Step 3: Write `docs/phase-1-operations.md`.** Sections:
  - Install and uninstall per OS (including the unsigned-app prompts).
  - Where data lives: `$AD`, logs, models folder, projects.
  - Diagnostics and "Copy report".
  - `doctor` via `$CLI`.
  - yt-dlp update and rollback.
  - Moving a project (relocate-project, exit codes).
  - Changing the models folder.
  - Backup: quit the app, copy `$AD/frameflow.db*` and the project folders.
  - Spend caps.
  - What to do on `SIDECAR_INTERRUPTED` and `PROVIDER_OUTCOME_UNKNOWN`.
  - Reinstall on `FFMPEG_INTEGRITY_FAILED`.

- [ ] **Step 4: Write `packaging/windows/clean-target.wsb`**

```xml
<Configuration>
  <Networking>Enable</Networking>
  <vGPU>Disable</vGPU>
  <MappedFolders>
    <MappedFolder><HostFolder>C:\FrameFlowDrop</HostFolder><SandboxFolder>C:\FrameFlowDrop</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>
    <MappedFolder><HostFolder>C:\FrameFlowEvidence</HostFolder><SandboxFolder>C:\FrameFlowEvidence</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>
  </MappedFolders>
</Configuration>
```

- [ ] **Step 5: Verify the documents agree with the registry**

Run: `uv run python -m frameflow acceptance check docs/phase-1-acceptance-report.md && rtk proxy grep -c -E "^\s*-?\s*\**(PKG|ACC)-[0-9]{2}" docs/phase-1-release-checklist.md`
Expected: `check` prints `0 problems`. Every ID from `acceptance items` appears in the checklist; compare the list by eye against `uv run python -m frameflow acceptance items`.

- [ ] **Step 6: Commit**

```bash
git add docs/phase-1-release-checklist.md docs/phase-1-acceptance-report.md docs/phase-1-operations.md packaging/windows/clean-target.wsb
git commit -m "docs: add phase 1 release runbook, acceptance report skeleton and operations guide"
```

### Acceptance item registry (source for `ACCEPTANCE_ITEMS`)

| ID | Title | Canonical ref | Platforms | Performer (mac / windows) |
|---|---|---|---|---|
| PKG-01 | Mac ARM64 bundle from pins, verify 0 problems | T12 l.685–686 | mac | agent |
| PKG-02 | Windows x64 bundle from pins, verify 0 problems | T12 l.685–686 | windows | user |
| PKG-03 | Clean-target launch without global Python/FFmpeg, short render | T12 l.689; feasibility Packaging gate | mac, windows | agent+user / user |
| PKG-04 | FFmpeg hash verified at runtime; license notices installed | T12 l.686 | mac, windows | agent / user |
| PKG-05 | Baseline yt-dlp copied to app data on first launch; version shown | T12 l.686, 688 | mac, windows | agent+user / user |
| PKG-06 | User-controlled models folder with install progress | T12 l.687 | mac, windows | agent+user / user |
| PKG-07 | Diagnostics: capabilities, backends, yt-dlp version, actionable error | T12 l.688 | mac, windows | agent+user / user |
| PKG-08 | App quit/kill leaves no sidecar, FFmpeg or yt-dlp process | T12 l.690 | mac, windows | agent+user / user |
| PKG-09 | Real hardware probes: VideoToolbox (Mac), CUDA + NVENC (Windows) | T12 l.691 | mac, windows | agent+user / user |
| PKG-10 | CPU fallback encoder (libx264) | T12 l.691 | mac, windows | agent / user |
| PKG-11 | Private app-data folder permissions | T12 l.690 | mac, windows | agent / user |
| PKG-12 | Project folder relocation | T12 l.690 | mac, windows | agent+user / user |
| PKG-13 | Signing/notarization documented as future work | T12 l.692 | any | agent |
| ACC-01 | Local MP4 end to end | T13 l.698 | mac, windows | user / user |
| ACC-02 | Bilibili end to end with cookies | T13 l.699 | mac, windows | user / user |
| ACC-03 | Douyin end to end with cookies | T13 l.699 | mac, windows | user / user |
| ACC-04 | yt-dlp update and rollback | T13 l.699 | mac, windows | agent+user / user |
| ACC-05 | OCR mode timestamps and quality | T13 l.700 | mac, windows | user / user |
| ACC-06 | ASR mode timestamps and quality | T13 l.700 | mac, windows | user / user |
| ACC-07 | Blur, watermark, subtitle, 9:16, background-only, mix | T13 l.701 | mac, windows | user / user |
| ACC-08 | 10 × ≈5-minute preset batch with metrics | T13 l.702 | mac, windows | agent+user / user |
| ACC-09 | Restart during download | T13 l.703 | mac, windows | agent+user / user |
| ACC-10 | Restart during separation | T13 l.703 | mac, windows | agent+user / user |
| ACC-11 | Restart during extraction | T13 l.703 | mac, windows | agent+user / user |
| ACC-12 | Restart during TTS | T13 l.703 | mac, windows | agent+user / user |
| ACC-13 | Restart during render (graceful and hard kill) | T13 l.703 | mac, windows | agent+user / user |
| ACC-14 | Dedupe | T13 l.704 | mac | user |
| ACC-15 | Cache reuse | T13 l.704 | mac | agent+user |
| ACC-16 | Output manifest contents, no secrets | T13 l.704 | mac | agent |
| ACC-17 | Retention cleanup keeps pinned artifacts | T13 l.704 | mac | agent+user |
| ACC-18 | Spend cap blocks sending | T13 l.704 | mac | user |
| ACC-19 | Provider key and cookie redaction in logs | T13 l.704 | mac, windows | agent / user |
| ACC-20 | Segment create/patch/split/merge/delete via saves | T13 l.705 | mac | user |
| ACC-21 | Hybrid mismatch review | T13 l.705 | mac | user |
| ACC-22 | outcome_unknown acknowledged retry | T13 l.705 | mac | user |
| ACC-23 | Reconnect ordering | T13 l.705 | mac | user |
| ACC-24 | Snapshot stability under concurrent edits | T13 l.705 | mac | user |
| ACC-25 | Solid masking | T13 l.705 | mac | user |
| ACC-26 | Immutable watermark assets | T13 l.705 | mac | user |
| ACC-27 | Output-time SRT/VTT at speed 2.0 and 0.5 | T13 l.705 | mac | agent+user |
| ACC-28 | Seek and voice sync (WKWebView / WebView2) | T13 l.705 | mac, windows | user / user |
| ACC-29 | JASSUB preview vs preview-render subtitle frame | feasibility Packaging gate; canonical l.404 | mac, windows | user / user |
| ACC-30 | Definition of done, composite of the above | canonical l.716 | mac, windows | agent+user / user |

---

## Task 11: Build, install and Task 12 verification on real machines (manual)

**Performer:** agent on the Mac (CLI parts), user for Mac GUI steps, **user for every Windows step.**

**Files:**
- Modify: `packaging/build-config.toml` (mechanism, decision_ref, extras from the ledger), `packaging/pins/*.json` (real hashes), `docs/phase-1-acceptance-report.md` (PKG rows)

- [ ] **Step 1: Fill the decision point.** Copy the `Packaging mechanism:` line, the selected backends' extras and any CUDA index args from `docs/phase-1-feasibility-results.md` into `packaging/build-config.toml`. Fill the pins from the ledger's recorded URLs and hashes. Run `make packaging-test`. Expected: passed. Commit `build: pin phase 1 runtime inputs from feasibility results`.
- [ ] **Step 2 (agent): Mac build.** Runbook A for PKG-01. Expected: `0 problems` twice.
- [ ] **Step 3 (user + agent): Mac clean target and Task 12 checks.** Runbook B, C, D, E, F (Mac), G, H for PKG-03…PKG-13 (Mac rows).
- [ ] **Step 4 (user): Windows build and checks.** Runbook A, B (Sandbox), C, D, E, F (RTX machine and Sandbox), G for PKG-02…PKG-12 (Windows rows). Copy the evidence folder to the Mac repo under `work/acceptance/<run-id>-win/`.
- [ ] **Step 5: Record.** Fill the PKG rows in `docs/phase-1-acceptance-report.md`. Rows not performed stay `unverified`, with the reason in Notes. Then run `uv run python -m frameflow acceptance check docs/phase-1-acceptance-report.md --evidence-root .`. Expected: `0 problems`.
- [ ] **Step 6: Commit**

```bash
git add packaging/build-config.toml packaging/pins docs/phase-1-acceptance-report.md
git commit -m "docs: record phase 1 packaging and diagnostics verification"
```

---

## Task 12: Acceptance runs and final report (manual)

**Performer:** user on both machines; agent for Mac CLI evidence, metrics and report checking.

**Files:**
- Modify: `docs/phase-1-acceptance-report.md`

- [ ] **Step 1 (user + agent): Mac functional items.** Runbook I for ACC-01…07, ACC-14…29 (Mac rows).
- [ ] **Step 2 (user + agent): Mac measured batch.** Runbook J (ACC-08 Mac). Paste `batch-report.md` into "Measured batch".
- [ ] **Step 3 (user + agent): Mac restart recovery.** Runbook K (ACC-09…13 Mac).
- [ ] **Step 4 (user): Windows.** Runbook I (Windows rows of ACC-01…07, 19, 28, 29), J, K on the RTX machine. Copy the evidence to the Mac repo.
- [ ] **Step 5: ACC-30 composite.** Set ACC-30 to `observed`/`meets` for a platform only if ACC-01 or ACC-02/03, ACC-07, ACC-08, ACC-13 and PKG-03 are `observed`/`meets` on that platform. Otherwise, use `partially verified` and list the missing items.
- [ ] **Step 6: Check.** Run `uv run python -m frameflow acceptance check docs/phase-1-acceptance-report.md --evidence-root .`. Expected: `0 problems`. Then re-read every `does not meet` row and add a deviation entry for each.
- [ ] **Step 7: Commit**

```bash
git add docs/phase-1-acceptance-report.md
git commit -m "docs: record phase 1 acceptance results"
```

---

## Self-review

1. **Spec coverage.**
   - Task 12 bullets:
     - Runtime per target with the Task 0 mechanism and hash-pinned packages → Tasks 1–2, 11.
     - Pinned FFmpeg, license notices and hash checks → Tasks 1–5.
     - Baseline yt-dlp bundled and passed to M2's first-launch copy → Tasks 1, 4, 6; verified as PKG-05.
     - User-controlled models folder with progress → Tasks 4, 6, 7; PKG-06.
     - Diagnostics UI → Tasks 5, 7; PKG-07.
     - Clean-target install on both OSes → Tasks 3, 11; PKG-03.
     - Process-tree shutdown → Tasks 4, 6; PKG-08.
     - Permissions and project path migration → Tasks 5, 8; PKG-11/12.
     - CUDA/NVENC and VideoToolbox/CPU probes → PKG-09/10.
     - Signing documented → Task 10 L; PKG-13.
   - Task 13 bullets map to ACC-01…ACC-29 one-for-one (registry `canonical_ref` column). The 10-source batch has metrics → Task 9 plus runbook J. Restart at each named stage → ACC-09…13. The four status words → Task 9 checker. Both WebViews → ACC-28.
2. **Step scan.** Each code step names its file, signatures and pinned values. Bodies appear only for the classification algorithm, the build sequences and the `.wsb` file. No "TBD" in steps; the pins' `TBD` hashes are deliberate and `load_pins` rejects them.
3. **Type consistency.** Names stay the same across tasks: M2's `resolve_ffmpeg_tools`/`FfmpegTools` consumed unchanged and `ffmpeg_source` (Tasks 4, 5), `RuntimeInfo` (Tasks 4, 5, 7), `runtime_manifest` keys `sidecar_argv`/`cli_argv`/`ffmpeg_dir`/`bundled_tools_dir`/`env` (Tasks 2, 3, 6), `FRAMEFLOW_MODELS_DIR` (M3)/`FRAMEFLOW_BUNDLED_TOOLS_DIR` (M2)/`FRAMEFLOW_RUNTIME_MECHANISM` (Tasks 3, 4, 6), `kill_process_tree` (M2) used by `terminate_descendants`, `ACCEPTANCE_ITEMS` IDs (Tasks 9, 10).
4. **Review Focus.** Five items, each pinned by named tests in Tasks 1–7.
5. **Proportion.** Code blocks are tests, signatures, the manifest table and the `.wsb` file. Most of the length is the runbook, which the task requires as exact manual steps.
