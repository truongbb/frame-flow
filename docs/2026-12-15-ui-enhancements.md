# UI feedback completion — 15 December 2026

Continues Claude CLI session `8fdc3812-cfa1-4777-b4bf-cac82863ab26`, interrupted while updating tests for the latest interface changes.

## Completed behavior

- Engine startup is shown in the top bar. Projects, settings and navigation remain visible; engine-dependent form controls unlock when the connection is ready.
- The sidebar has one icon toggle beside the logo, with the collapsed state remembered.
- The batch library has a grouped name/status filter, readable status labels and distinct colors. Shared pagination shows totals, editable rows per page and first/previous/next/last controls. Batch videos use the same pager.
- Appearance supports system, light and dark, with a saved preference.
- Batch statistics have separate tiles. Compact video cards truncate titles, show pipeline icons in colored pills and put detailed errors in a hover/focus tooltip above the thumbnail.
- Setup uses independently scrolling panes, full-width volume sliders and a frame-time control directly below the video. Save, start, retry and the preset menu live in the workspace header.
- Reference voice has a larger transcript field and `.txt`, `.srt`, `.vtt` import. Import removes timings, cue identifiers, formatting and WebVTT metadata. F5 still needs the exact spoken text to align the reference clip.
- Saving other settings no longer requires completing the reference transcript. An incomplete reference remains pending on the current screen, and cannot start the pipeline until saved with its transcript.
- Extraction options live in the Subtitle extraction tab. The duplicate Advanced extraction link is removed.
- Editor cleanup tolerates unavailable/full draft storage. Source changes remount the workspace to keep one video's draft from leaking into another.

## Validation

Browser checks used Chromium with the isolated existing `/tmp/ff-dev-data` project, at 1440×900 and 1120×720. Setup → extraction → editor → setup → editor → Back to batch → Projects completed without a page error or horizontal overflow. Both themes, the preset menu, media loading and header action placement were inspected. Screenshots are in `/tmp/frameflow-finish`.

Automated coverage includes saving settings with a pending reference, importing SRT for that reference, SRT/WebVTT parsing, numbered paging/filtering/page size, startup action gating, editor navigation with full storage, and batch navigation through engine restart. OpenAPI/TypeScript declarations were regenerated for the new paging/filter parameters.

Final checks: 267 UI tests passed; 1,319 engine tests passed and 21 skipped; 88 packaging tests passed. TypeScript/production web build, Ruff, mypy (221 files) and `git diff --check` passed. ESLint has zero errors and 29 warnings. All 231 Python/SQL source files match the rebuilt wheel and staged runtime exactly.

This verifies interface behavior and packaging. No heavy-model inference or complete real-video render was run as part of this UI completion. The installed application and production database were not replaced.

## Verified Mac installer

Installer: `apps/desktop/src-tauri/target/aarch64-apple-darwin/release/bundle/dmg/FrameFlow_0.1.0_aarch64-ui-enhancements.dmg` (881,766,310 bytes).

SHA-256: `cfbeef70787f878bf4a9f3da7881653fd43c11b31ddbf3ed6657fe9f4abe00b7`.

The app has a local ad-hoc signature and passes `codesign --verify --deep --strict`. Both staged-runtime and packaged-app sidecar smoke checks reached ready/healthy and exited with code 0. `hdiutil verify` passed. The DMG was mounted read-only: its application binary matches the signed app, all 231 Python/SQL files match current source, and its Applications shortcut points to `/Applications`. The image was then unmounted.
