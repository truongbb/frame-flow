# FrameFlow Phase 1 operations

Phase 1 is an unsigned personal build. Record the exact commit, platform and packaging mechanism before installing. Do not place cookies, API keys, media or evidence in the repository.

## Install and uninstall

On macOS open the DMG and move FrameFlow to Applications. For a personal unsigned build use Finder's Open action when Gatekeeper asks; record the prompt in the acceptance evidence. On Windows extract the portable ZIP from the GitHub release into its own folder, run `frameflow-desktop.exe` and record the SmartScreen choice. Uninstall from Applications or Windows Installed apps after quitting FrameFlow; retain the app-data folder only if you need projects, logs or credentials.

## Language and appearance

The app starts in Vietnamese. Switch to English in Settings → General → Language (Cài đặt → Chung → Ngôn ngữ); the change applies at once and is remembered on this computer. The theme is light, dark or the system's. Errors show a translated headline with the engine's own English text under it; an error the UI does not recognise shows only the engine's text. The paths in this document use the English labels.

## Data locations

`$AD` is `~/Library/Application Support/app.frameflow.desktop` on macOS and `$env:APPDATA\app.frameflow.desktop` on Windows. The database is `$AD/frameflow.db`; logs are `$AD/logs`; temporary work and credentials are under `$AD/tmp`; the default models folder is `$AD/models`. Project folders remain where you choose them. A diagnostics Copy report is evidence, not a backup.

## Diagnostics and doctor

Open Diagnostics after every install or engine restart. Confirm the runtime mechanism, bundled FFmpeg source/integrity, yt-dlp version, models directory and actionable issues. Use the bundled CLI from the app resources:

```sh
"${CLI[@]}" doctor > work/acceptance/<run-id>/doctor.json
```

The command exits 1 when diagnostics contains an error. Keep the JSON and the recorded exit code; an exit code alone is never acceptance evidence.

## yt-dlp update and rollback

Settings → Download tool → Update yt-dlp. Wait for the job to finish and confirm the previous version remains available. Roll back only after the active version is known; smoke-test failures keep the current version active. Preserve the update/rollback job evidence and never paste cookies into logs.

## Moving a project

Quit the app first. Move the project folder to an existing writable path outside app-data, then run:

```sh
"${CLI[@]}" relocate-project --app-data "$AD" --project-id <id> --new-root "<new-root>"
```

Exit 0 with `updated: true` means every ready artifact was present and verified. Exit 1 is a refusal because an artifact is missing or mismatched; the database still points to the old root. Exit 2 is a validation error (bad path, duplicate root, busy project or invalid app database). Retry only after fixing the reported condition.

## Models folder

Choose a writable folder outside the app bundle in Diagnostics. Install the selected model from Settings and confirm files appear in that folder. Choosing a file or an app-bundle path is rejected and leaves the previous setting unchanged. Returning to the default path requires reinstalling or moving models before extraction.

## Optional local engines

Release builds ship only hashed lock files for the OCR, ASR, separation and F5-TTS libraries (`runtime/optional/` in the app resources). On first launch the engine installs any lock entry missing from `$AD/runtime-packages` with `pip --require-hashes --only-binary :all:` in the background and records `.installed.json`; later launches reuse it and install only what an app update adds. Until the install finishes, those backends report that their library is not installed. To reinstall from scratch, quit FrameFlow and delete `$AD/runtime-packages`.

## Backup and recovery

Quit FrameFlow before copying `$AD/frameflow.db*` (including WAL/SHM files) and each project folder. Copy the complete project folders, not only rendered outputs. Restore the database and projects together. Never copy credentials or logs to a shared location without redaction.

## Spend caps and provider uncertainty

Set a daily cap before enabling translation/TTS. `SPEND_CAP_REACHED` blocks sending and should leave no provider request in `sent`. `PROVIDER_OUTCOME_UNKNOWN` means a request may have charged: acknowledge that uncertainty before retrying. Do not delete the original evidence.

## Interrupted jobs and integrity errors

For `SIDECAR_INTERRUPTED`, relaunch and inspect the job history. Local attempts with retries left may be requeued; exhausted attempts remain failed. For `PROVIDER_OUTCOME_UNKNOWN`, follow the acknowledgement flow and compare provider request IDs before retrying. For `FFMPEG_INTEGRITY_FAILED`, reinstall the application from a verified build; do not replace files inside the app bundle.
