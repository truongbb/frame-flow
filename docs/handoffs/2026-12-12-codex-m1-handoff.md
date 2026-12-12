# FrameFlow Codex handoff — M1 complete, ready for M2

The user stopped Codex's Claude Desktop delegation attempt and will instruct Claude Desktop manually.

## Current checkout

- Path: `/Users/buibatruong/Documents/Projects/frame-flow`
- Branch: `feat/m2-sources`
- HEAD: `a89df7b fix: complete M1 websocket and schema verification`
- Previous commits: `c615138 test: harden persistence contracts and preset freezing`, `53302bb feat: implement FrameFlow desktop foundation and local engine`, `6243cf0 docs: baseline reviewed FrameFlow implementation plans`
- Working tree was clean when handed off.
- M1 worktree used by Codex: `/Users/buibatruong/.codex/worktrees/frameflow-m1/frame-flow` (branch `feat/m1-foundation`); do not edit it concurrently.

## M1 delivered

- Python 3.12 FastAPI loopback sidecar with token/origin checks, redaction, readiness handshake, health/capabilities, projects and media-access routes, WebSocket events.
- SQLite WAL/FK migrations, strict domain models, repository layer, transactions/after-commit events, job/attempt fences, provider spend reservations/acknowledgement semantics, preset freeze/CAS/media snapshot contracts.
- Tauri 2 native lifecycle, child process termination, per-file asset scope, media grant command, restart token rotation.
- React/TypeScript desktop shell with Projects/System/Settings, project create/open, authenticated API client/events/media helpers, honest unavailable future workflow states.
- UI palette: canvas `#F7F6FA`, white surfaces, accent `#7868A6`, sage `#EAF1EB`, dark readable text.

## Verification evidence

- `uv run --extra dev pytest -q`: 129 passed (one Starlette deprecation warning).
- `uv run --extra dev mypy`: passed for 81 source files.
- `uv run --extra dev ruff check engine tests/engine`: passed.
- `PATH=/opt/homebrew/bin:$PATH pnpm --filter desktop typecheck`: passed.
- `PATH=/opt/homebrew/bin:$PATH pnpm --filter desktop test -- --run`: 18 passed.
- `PATH=/opt/homebrew/bin:$PATH pnpm --filter desktop lint` and `build`: passed. Node 24.15.0 is required; `/usr/local/bin/node` is obsolete Node 18.
- `cargo test --manifest-path apps/desktop/src-tauri/Cargo.toml -- --nocapture`: 19 passed, including real Python sidecar smoke; Clippy `-D warnings` passed.
- A headless screenshot was captured at `work/ui-preview/projects.png` (ignored artifact); clean pastel project shell rendered.
- Windows native/ML runtime remains unverified. No production ML pipeline or paid provider calls were added.

## Next work for Claude Desktop

Start M2 from `docs/superpowers/plans/2026-12-11-phase-1-m2-sources.md`; do not rewrite plans or redo M1. Implement source tooling in the current checkout: managed yt-dlp baseline/update/rollback, cookie keychain import and lock-safe temporary files, local/Bilibili/Douyin adapters, RedNote adapter using the existing isolated probe contract, immutable generation-qualified source/proxy/thumbnail promotion, media probing/stream selection, batch intake/source review APIs, and tests. Keep live access failures classified honestly; no CAPTCHA/access-control bypass and no fake success. Then checkpoint with commit(s), `work/coordination/claude-status.json`, `claude-checkpoint.md`, `claude-report.md`, and stop for Codex review before M3.

Phase 0 evidence remains in `docs/phase-1-feasibility-results.md`; unrun OCR/ASR quality, full 5-minute pipeline, Windows packaging and 10-video acceptance gates are not passed. Phase 2 remains backlog-only.
