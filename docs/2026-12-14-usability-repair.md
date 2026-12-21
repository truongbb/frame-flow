# Usability repair — 14 December 2026

Scope: resume feedback from thread 01a27519-740a-7a41-8d05-67c96c53cbdd, including slow Xiaohongshu downloads.

- [x] Compact shell, readable controls, shared selects, sidebar collapse/hide.
- [x] Named batches, searchable paginated batch table, sources inside batches.
- [x] Source navigation with setup/extraction/editor tabs and clear job states.
- [x] Setup workspace and editor workspace with independent panel scrolling.
- [x] Save selected reference audio with setup; verify persistence after navigation.
- [x] Background engine startup, model consent and persistent installation progress.
- [x] Shared error/warning toasts and actionable error copy.
- [x] Retry failed pipeline step without repeating completed steps.
- [x] Measure Xiaohongshu download and expose transfer progress.
- [x] Validate UI, API, migrations, and production build.

Baseline: 247 UI tests and 94 focused engine tests pass. No prior code changes from the interrupted turn.

Observed local evidence: TTS failures say “Local voice needs a reference voice; add one to the preset”. A running download has passed inspection and has an increasing partial file; network transfer must be measured separately from proxy generation.

Deferred as requested: subtitle regions that change over time (see phase-2 backlog).

## Implemented behavior

The shell uses the full workspace with larger controls, collapsible/hidden navigation and settings submenus. Named batches have server-side search/cursor pagination. Source cards live inside batches and open a common source workspace with setup/extraction/editor tabs. Setup and editor have independent panes and persistent actions. Selecting reference audio and saving setup now persists the clip and transcript; local voice cannot start without a saved reference.

Queued jobs use an animated indeterminate bar. Downloads stream bytes, speed and ETA from the managed downloader. The supplied Xiaohongshu link exposed a 313,717,288-byte original and a 74,090,343-byte published stream; normal downloads now prefer the published stream with original fallback. A Bilibili failure was HTTP 403; later bounded managed-tool probes succeeded, so the intermittent host denial is not claimed fixed.

Retry retains completed stages. A failed local TTS checkpoint frozen without a reference can be resumed after a reference is saved: a fresh TTS job reuses the extraction, translations and downstream preview, while preserving the old checkpoint. A durable mapping makes repeat retry requests idempotent.

System safeguards and remaining restart uncertainty are documented in [the TTS investigation](2026-12-14-tts-resource-investigation.md). No real heavy-model inference or system stress test was run. The production application/database was not replaced or migrated during development. The web production build is verified; the installed Tauri application still needs a new native bundle before these changes appear there.

Validation includes the complete UI/engine suites, targeted retry and resource-pressure regressions, TypeScript/build, Ruff, mypy and packaging tests. Final counts are recorded in the chat after completion.

Completed validation: complete engine suite 1,316 passed / 21 skipped; complete UI suite 257 passed, followed by passing replacement-job and source-navigation regressions; packaging 88 passed; additional final reference/legacy-provider tests 12 passed; resource/retry regression group 14 passed. Production web build and mypy (221 source files) passed; Ruff passed and ESLint reported zero errors with existing warnings. No real F5 inference was run. Native app packaging/install remains outside the completed validation.

## Native bundle — 15 December 2026

Built the Mac Apple Silicon app and DMG with the current engine wheel. Runtime and packaged-app smoke checks completed their health probes and exited cleanly. Verified 231 Python/SQL files inside the DMG against source, checked the local ad-hoc app signature and the DMG checksum. The optional Finder decoration script stalled, so it was stopped and the completed disk image was compressed with hdiutil; app installation content is unchanged. The installed /Applications app and production database were not replaced.

Installer: `apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/FrameFlow_0.1.0_aarch64.dmg` (857,372,833 bytes).
SHA-256: `b097bee15f46d0121beb5ea087b38a51f4cd519b6f4184eb988660662a1f8b64`.

Cleanup before packaging removed approximately 16.19 GiB of inactive Claude/Claude-3p VM bundles, VM runtimes and disposable project experiments/caches. A snapshot comparison confirmed all 614 tracked/nonignored source/document files unchanged by cleanup. Personal Claude chat/login state and FrameFlow project/model data were preserved.
