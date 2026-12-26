# FrameFlow Phase 1 release checklist

Status values are `observed`, `partially verified`, `blocked` and `unverified`. Result is `meets`, `does not meet` or `n/a`. Never infer quality from an exit code. Evidence belongs under `work/acceptance/<run-id>/<item-id>/`. Windows rows are user-performed.

## Preconditions and shared variables

- Confirm `docs/phase-1-feasibility-results.md` records a packaging mechanism, selected backends and real pin hashes. Missing values keep packaging rows unverified.
- Mac: `AD="$HOME/Library/Application Support/app.frameflow.desktop"`; Windows: `$AD="$env:APPDATA\app.frameflow.desktop"`.
- Use the installed app, never `tauri dev`; record machine, OS build, GPU/driver and run-id.
- Keep fixtures local or record their URLs and SHA-256; never commit media, cookies, keys or evidence.

## Acceptance items

| ID | Platform | Performer | Preconditions | Steps | Expected | Evidence | Status | Result | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PKG-01 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-01/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-01/` | unverified | n/a | not run |
| PKG-02 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-02/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-02/` | unverified | n/a | not run |
| PKG-03 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-03/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-03/` | unverified | n/a | not run |
| PKG-03 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-03/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-03/` | unverified | n/a | not run |
| PKG-04 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-04/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-04/` | unverified | n/a | not run |
| PKG-04 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-04/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-04/` | unverified | n/a | not run |
| PKG-05 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-05/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-05/` | unverified | n/a | not run |
| PKG-05 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-05/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-05/` | unverified | n/a | not run |
| PKG-06 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-06/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-06/` | unverified | n/a | not run |
| PKG-06 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-06/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-06/` | unverified | n/a | not run |
| PKG-07 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-07/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-07/` | unverified | n/a | not run |
| PKG-07 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-07/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-07/` | unverified | n/a | not run |
| PKG-08 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-08/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-08/` | unverified | n/a | not run |
| PKG-08 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-08/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-08/` | unverified | n/a | not run |
| PKG-09 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-09/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-09/` | unverified | n/a | not run |
| PKG-09 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-09/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-09/` | unverified | n/a | not run |
| PKG-10 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-10/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-10/` | unverified | n/a | not run |
| PKG-10 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-10/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-10/` | unverified | n/a | not run |
| PKG-11 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-11/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-11/` | unverified | n/a | not run |
| PKG-11 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-11/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-11/` | unverified | n/a | not run |
| PKG-12 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-12/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-12/` | unverified | n/a | not run |
| PKG-12 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-12/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-12/` | unverified | n/a | not run |
| PKG-13 | any | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/PKG-13/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/PKG-13/` | unverified | n/a | not run |
| ACC-01 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-01/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-01/` | unverified | n/a | not run |
| ACC-01 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-01/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-01/` | unverified | n/a | not run |
| ACC-02 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-02/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-02/` | unverified | n/a | not run |
| ACC-02 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-02/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-02/` | unverified | n/a | not run |
| ACC-03 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-03/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-03/` | unverified | n/a | not run |
| ACC-03 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-03/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-03/` | unverified | n/a | not run |
| ACC-04 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-04/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-04/` | unverified | n/a | not run |
| ACC-04 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-04/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-04/` | unverified | n/a | not run |
| ACC-05 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-05/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-05/` | unverified | n/a | not run |
| ACC-05 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-05/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-05/` | unverified | n/a | not run |
| ACC-06 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-06/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-06/` | unverified | n/a | not run |
| ACC-06 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-06/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-06/` | unverified | n/a | not run |
| ACC-07 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-07/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-07/` | unverified | n/a | not run |
| ACC-07 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-07/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-07/` | unverified | n/a | not run |
| ACC-08 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-08/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-08/` | unverified | n/a | not run |
| ACC-08 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-08/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-08/` | unverified | n/a | not run |
| ACC-09 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-09/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-09/` | unverified | n/a | not run |
| ACC-09 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-09/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-09/` | unverified | n/a | not run |
| ACC-10 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-10/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-10/` | unverified | n/a | not run |
| ACC-10 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-10/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-10/` | unverified | n/a | not run |
| ACC-11 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-11/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-11/` | unverified | n/a | not run |
| ACC-11 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-11/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-11/` | unverified | n/a | not run |
| ACC-12 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-12/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-12/` | unverified | n/a | not run |
| ACC-12 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-12/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-12/` | unverified | n/a | not run |
| ACC-13 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-13/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-13/` | unverified | n/a | not run |
| ACC-13 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-13/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-13/` | unverified | n/a | not run |
| ACC-14 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-14/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-14/` | unverified | n/a | not run |
| ACC-15 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-15/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-15/` | unverified | n/a | not run |
| ACC-16 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-16/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-16/` | unverified | n/a | not run |
| ACC-17 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-17/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-17/` | unverified | n/a | not run |
| ACC-18 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-18/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-18/` | unverified | n/a | not run |
| ACC-19 | mac | agent | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-19/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-19/` | unverified | n/a | not run |
| ACC-19 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-19/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-19/` | unverified | n/a | not run |
| ACC-20 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-20/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-20/` | unverified | n/a | not run |
| ACC-21 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-21/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-21/` | unverified | n/a | not run |
| ACC-22 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-22/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-22/` | unverified | n/a | not run |
| ACC-23 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-23/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-23/` | unverified | n/a | not run |
| ACC-24 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-24/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-24/` | unverified | n/a | not run |
| ACC-25 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-25/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-25/` | unverified | n/a | not run |
| ACC-26 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-26/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-26/` | unverified | n/a | not run |
| ACC-27 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-27/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-27/` | unverified | n/a | not run |
| ACC-28 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-28/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-28/` | unverified | n/a | not run |
| ACC-28 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-28/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-28/` | unverified | n/a | not run |
| ACC-29 | mac | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-29/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-29/` | unverified | n/a | not run |
| ACC-29 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-29/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-29/` | unverified | n/a | not run |
| ACC-30 | mac | agent+user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-30/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-30/` | unverified | n/a | not run |
| ACC-30 | windows | user | Installed build and recorded run metadata | Follow the item procedure below; save outputs under `work/acceptance/<run-id>/ACC-30/` | Record the item-specific expected behavior and errors | `work/acceptance/<run-id>/ACC-30/` | unverified | n/a | not run |

## Detailed runbook

Variables used below:
- Mac: `AD="$HOME/Library/Application Support/app.frameflow.desktop"`, `APP=/Applications/FrameFlow.app`, `RES="$APP/Contents/Resources"`, `CLI` is an argv array, never one executable string with embedded flags: `CLI=("$RES/runtime/sidecar/frameflow-sidecar")` (pyinstaller) or `CLI=("$RES/runtime/python/bin/python3" -I -X utf8 -m frameflow)` (pbs-uv); invoke `"${CLI[@]}" <args>`. Both perform the bundle-aware bootstrap from Task 2.
- Windows (PowerShell): `$AD="$env:APPDATA\app.frameflow.desktop"`, `$APP="$env:LOCALAPPDATA\FrameFlow"`, `$RES=$APP`, and `$CLI` stores the executable path, `$CLIArgs` the separate string array of arguments from the manifest; invoke `& $CLI @CLIArgs <args>`. Both perform Task 2 bundle-aware bootstrap.
- `EV=work/acceptance/<run-id>/<ID>`.

**A. Build (PKG-01 Mac: agent; PKG-02 Windows: user)**
1. Preconditions: `docs/phase-1-feasibility-results.md` has the `Packaging mechanism:` line. `packaging/build-config.toml` copies the decision and extras. Pins carry real hashes.
2. Mac: `make packaging-test && make bundle TARGET=aarch64-apple-darwin 2>&1 | tee $EV/build.log`, then `make verify-bundle TARGET=aarch64-apple-darwin RESOURCES=apps/desktop/src-tauri/resources | tee $EV/verify-staged.txt`, then `make verify-bundle … RESOURCES="apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/macos/FrameFlow.app/Contents/Resources" | tee $EV/verify-app.txt`, then `shasum -a 256 apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/*.dmg > $EV/dmg.sha256; du -sh …/FrameFlow.app > $EV/size.txt`.
3. Windows (Git checkout on the RTX machine with Rust MSVC toolchain, VS Build Tools C++, Node/pnpm, uv; PowerShell): `uv sync --extra dev; uv run pytest tests/packaging; uv run python packaging/scripts/fetch_pinned.py --target x86_64-pc-windows-msvc [--with-python]; uv run python packaging/scripts/build_runtime.py --target x86_64-pc-windows-msvc; pnpm install --frozen-lockfile; pnpm --filter desktop tauri build --target x86_64-pc-windows-msvc --config src-tauri/tauri.bundle.conf.json *> $EV\build.log; uv run python packaging/scripts/verify_bundle.py --target x86_64-pc-windows-msvc --resources apps/desktop/src-tauri/resources --pins packaging/pins > $EV\verify-staged.txt; Get-FileHash apps/desktop/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/nsis/*.exe > $EV\installer.sha256`.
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

## Current blockers

- Packaging mechanism remains unselected until Task 0 records the choice.
- Font bytes/checksum and production model catalog entries must be real and independently verified.
- Any placeholder or missing third-party pin blocks a release build.
- Real Windows, installed bundle, paid-provider and subjective media checks remain unverified until performed by the assigned user.

## Production release gate (mandatory)

Use this gate for every production release so a normal download release cannot be published without an updater feed:

0. Check that the repository secrets `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` exist and are backed up outside GitHub. The password must not be empty. The workflow signs a small file first and stops if the key does not match `plugins.updater.pubkey` in `tauri.conf.json`.
1. Push the committed code and synchronized version changes to `main`.
2. Create and push a `vMAJOR.MINOR.PATCH` tag. `workflow_dispatch` is for draft validation only; it does not publish the public updater feed.
3. Wait for the `FrameFlow release` workflow to succeed on both Windows and macOS.
4. Inspect the published release for the Windows NSIS installer and portable ZIP, macOS DMG, signed updater packages and `.sig` files, plus `SHA256SUMS.txt`.
5. Run `curl -f -sS https://github.com/truongbb/frame-flow/releases/latest/download/latest.json` and validate that the JSON has `windows-x86_64` and `darwin-aarch64` platform entries with non-empty `url` and `signature` values.
6. Only then announce the release. If `latest.json` or a signature is missing, in-app update checks will fail with HTTP 404 or signature validation errors even if the ordinary downloads work.
