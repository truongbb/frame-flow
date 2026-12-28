# AI Recap Studio release checklist

This gate covers the project-scoped recap workflow introduced by the AI Recap Studio plan. Attach command logs and a short compatibility note to the release record.

## Automated gates

- [x] Offline vertical slice passes with a synthetic H.264 MP4, deterministic fake ASR, fake AI connection, fake TTS/audio adapter, real recap worker, and FFmpeg clip and assembly. Run `uv run --project . pytest tests/engine/e2e/test_recap_vertical_slice.py -q`.
- [ ] Full engine suite passes. Run `make engine-test`. Record any pre-existing failures separately from failures introduced by recap changes.
- [ ] Engine lint passes. Run `make engine-lint`.
- [ ] Engine typecheck passes. Run `make engine-typecheck`.
- [ ] Desktop typecheck passes. Run `make ui-typecheck`.
- [ ] Desktop lint passes. Run `make ui-lint`.
- [ ] Desktop tests pass. Run `make ui-test`. The optional UI e2e file is omitted until the checkout's Vitest/jsdom dependency can execute reliably.
- [ ] Generated API artifacts are current. Run `make api-types-check` after the final API route and schema changes land.
- [ ] Packaging tests pass. Run `make packaging-test`.
- [ ] Sidecar Rust tests pass. Run `make rust-test`.

## Manual compatibility pass

Use one existing project in the same desktop session. Complete its current source, editor, and render flow before enabling the `ai_recap_studio` capability. Then run a one-item recap through import, understanding, script approval, narration, clip render, and assembly.

Record the following evidence in the release report.

- Existing project identifiers and their pre-pass source/editor/render revisions.
- Existing output artifact paths and SHA-256 values before and after the recap run.
- Recap project and artifact paths. Every recap artifact must stay under `recap/<recap_project_id>/`.
- The recap feature flag state before and after the pass.
- Any worker, API, or UI errors with their diagnostic IDs.

## Rollout and rollback

- [ ] Confirm `FRAMEFLOW_AI_RECAP_STUDIO` is disabled by default in the packaged settings.
- [ ] Confirm the disabled capability hides the recap entry point and rejects recap mutations with the stable capability error.
- [ ] Confirm a rollback to the previous binary leaves existing source/editor projects readable. Recap data may remain in the new schema and can be removed by the recap cleanup path.
- [ ] Confirm the package contains the runtime imports needed by recap handlers and no new dependency is unpinned.
