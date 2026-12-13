# FrameFlow implementation checkpoint — 2026-12-13

Integration branch: `feat/phase1-integration`. Local implementation and integration only; no release or push is implied.

## Integrated work

- M1–M4 inherited implementation retained, including local project/preset/source persistence, download adapters, extraction/separation, and localization/provider request accounting.
- M5 render snapshots, execution, job chains, worker lease/recovery, reference-aware retention, API routes and headless commands integrated. Review fixes cover stop during claim, slow shutdown lock retention, current source identity and preview insertion-order ties. Scratch-file scans run outside write transactions.
- M6 Settings integrated. Provider configuration survives unknown adapters, save prevents concurrent edits, cookie imports merge safely, pending-charge scans respect their cap. App-wide job lists reconcile missed completion during reconnect and initial WebSocket authentication.
- M7 editor integrated: draft persistence/conflicts, segment commands, timeline, subtitle/overlay/audio inspectors, source/output/rendered preview, JASSUB, media URL renewal and AV sync. Preview resources follow current source paths; transient ASS cues do not weaken persisted UUID4 validation.
- M8 project relocation and acceptance tools integrated. Runtime build/verification supports both planned mechanisms behind an undecided configuration. Production worker bundle builds successfully as ES modules. Native runtime/settings/diagnostics is integrated at its initial checkpoint and undergoing final review repairs.

## Verification evidence

`work/coordination/codex-final-check.log` records 1,188 engine tests passed, one skipped and one expected failure; 73 packaging tests passed; 223 UI tests passed; native 18 unit and 11 lifecycle tests passed. Ruff, mypy, generated API checks and TypeScript checks passed. ESLint reports warnings but no errors. This log predates final native review repairs; those require their own checks and an integrated rerun.

Production UI build succeeded after configuring Vite's worker format as ES modules. Editor API integration tests exercise authenticated GET → split/save → persisted IDs → preview/ASS, rollback, revision conflicts and scope/authentication guards. These checks establish local code behavior, not installed WebView, Windows GPU or provider quality acceptance.

## Remaining release gates

- Record the Phase-0 packaging mechanism and selected runtime extras; replace placeholder third-party pins and PyInstaller requirements with verified inputs.
- Supply the verified bundled Noto Sans font and license; populate the production model catalog with verified sources and hashes. Tests using local stand-ins do not satisfy these gates.
- Build and verify a real Mac bundle, then check installed playback, subtitle rendering, seeking/audio sync and process shutdown in WKWebView.
- Build/install on Windows and verify WebView2, path/encoding behavior, CUDA inference and NVENC on the RTX 2060 machine.
- Run provider, recognition, translation, voice-quality and measured batch acceptance with real inputs. Acceptance report rows remain unverified until their evidence exists.

Phase 2 web/VPS management remains backlog scope.
