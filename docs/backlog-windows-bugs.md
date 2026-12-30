# Backlog: Windows bugs to investigate (2026-12-30, evening)

Both were reported on the Windows build v1.2.14. Neither reproduces on macOS. Both need the Windows machine.

## 1. Deleting a video in a batch hangs

- Symptom: confirming "Xóa video" leaves the dialog on "Đang xóa…" indefinitely. Screenshot shows the v1.2.14 dialog, so the request is pending, not failing silently.
- Ruled out on macOS:
  - `WorkerLock` uses `msvcrt.LK_NBLCK` (non-blocking) on Windows, so the temporary lock can't hang.
  - The database lock gives up after 15 s with DATABASE_BUSY and doesn't hang.
  - The delete reproduces correctly on macOS (engine test via the API).
- Added for diagnosis (v1.2.15): `services/deletion.py` logs each step of `delete_workspace`: waiting for the DB, start, reference-scan time, number of files planned, records removed, finished. The next Windows log shows where it stops.
- Mitigation shipped: the video delete dialog has "Tiếp tục xóa ở chế độ nền". A failure while running in the background still produces a notification.
- To collect: `%APPDATA%\app.frameflow.desktop\logs\sidecar-stderr.log` and `sidecar.log`, right after reproducing a stuck delete (wait ~1 min).
- Suspects to check in the log: the reference scan over large JSON tables while holding the write lock; slow unlink of many work files (Defender, OneDrive placeholders); a uvicorn thread pool exhausted by other blocking requests.

## 2. Thumbnails and video preview missing after "Open project"

- Symptom: after reconnecting a moved project ("Mở dự án"), batch cards show the film placeholder instead of thumbnails, and the editor stage shows only the "720 × 1280" placeholder. Seen on the project "Lữ Khách Đồng Quê".
- Ruled out on macOS: the engine's `POST /media-access` works after `open_project_folder`, including a folder path with Vietnamese diacritics (`ổ khác/Lữ Khách Đồng Quê`).
- Path: `request_media_url` (src-tauri/src/commands.rs:49) → engine `/media-access` → `grant_file` (src-tauri/src/media_scope.rs:67, `asset_protocol_scope().allow_file`) → `convertFileSrc` in the UI.
- Native scope coverage: the Rust test renames an ASCII project folder to a Unicode path and grants one file under its new root. This exercises canonicalization and exact-file scope. Windows WebView2 playback remains unverified.
- After reproducing the problem on Windows, record the app version, approximate time with time zone, whether thumbnails and previews worked before the move, and whether the drive changed. Share redacted old and new folder paths that preserve the drive, path structure, spaces, and Unicode characters needed for reproduction. Compare with an ASCII destination on the same drive, then one on another drive if available.
- Collect `sidecar-stderr.log` and `sidecar.log` from `%APPDATA%\app.frameflow.desktop\logs`. A build with native media diagnostics also writes `desktop-media.log` there on `request_media_url` failure. The native file records the failure stage, numeric engine HTTP status when available, and Unix time in seconds. The release GUI has no registered native logger, and the sidecar stderr file captures the engine process.
- If the native command succeeds and media still fails, capture the asset request status (`403`, `404`, or a successful response such as `200` or `206`), content type, and any media decode error in WebView2 Network and Console using a diagnostic build with DevTools enabled. Remove paths, query strings, and tokens from the capture. Check whether the affected source and thumbnail artifact rows are present, their status (`ready` or `stale`), and the expected versus actual file sizes in a copy of the project database and files.

## 3. Next, after tonight's check: GPU for vocal separation and TTS on Windows (agreed 2026-12-30)

- Do it only after OCR (DirectML) and Whisper (CUDA pack) are confirmed working on the Windows machine.
- Agreed approach: an on-demand "GPU pack" with CUDA builds of torch and torchaudio (about 2.5 GB, from the PyTorch index, win32 only). It is downloaded only when an NVIDIA GPU is detected and enabled only after a self-test passes on the machine. Any failure falls back to CPU torch. The main installer and the release build stay unchanged.
- Risks to handle: exact torch/torchaudio/TTS version pins; DLL load failures must not break the CPU path; 6 GB of VRAM shared with Whisper and DirectML OCR, so a VRAM budget is needed for separation and F5/ViZip; a minimum NVIDIA driver version for CUDA 12.
