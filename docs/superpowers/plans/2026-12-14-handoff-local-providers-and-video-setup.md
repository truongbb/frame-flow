# FrameFlow — Handoff plan: free local translation/voice + per-video setup flow

This plan hands two pieces of work to another team. Part A (local providers) is mostly implemented
and needs review fixes plus its desktop UI. Part B (per-video setup flow) is designed, not started.
Recommended order: finish Part A, merge it into `feat/phase1-integration`, then build Part B on top.

# Part A — Free local providers (Ollama translation, F5-TTS voice)

## A1. State (2026-12-14)
- Branch `feat/local-providers` (pushed to GitHub), base `15c1589` = integration `f40021c` + design
  docs. Spec (converged in three Codex design rounds):
  `docs/superpowers/specs/2026-12-13-local-providers-design.md` — read "Amendments v3" first.
- Implemented and committed (engine + packaging), `make check` green at `eed8146`
  (pytest 1256 passed / 20 skipped, packaging 86, vitest 227, cargo ok):
  - `e301c88` migration 0007 (voice_reference kinds, preset-asset transcript), SCHEMA_VERSION 7.
  - `e0f9fad` keyless local adapters, seeded `ollama`/`f5` providers, `effective_provider_id`.
  - `94d4ef1` shared local call path (fence + currency check, no ledger/spend/key).
  - `4142eda` `ollama_local` adapter, loopback-only client, job-owned model alias pinning,
    `LocalResourcePolicy`/`HeavyModelLease`.
  - `6556a75` local voice never shortens through a paid translator.
  - `71472b2` F5-TTS (`f5_local`), catalog entry `f5-tts-vi-vivoice`, static synthesis identity.
  - `481b4b1` reference voices (upload + transcript + normalize, freeze into project at intake).
  - `eed8146` `tts-local` packaging extra, diagnostics for local providers.
- Verified for real: opt-in `FRAMEFLOW_TEST_OLLAMA=1` test passed against Ollama 0.40.22 +
  `qwen3:8b` on M1 (15.5 s; job alias created and deleted). F5 real inference was verified earlier
  in feasibility (`docs/feasibility/f5-new-stack/`), not through the new adapter.
- NOT done: desktop UI for Part A, the Codex round-1 fixes below, re-review, a packaged build.

## A2. Codex review round 1 findings to fix (base `15c1589`, all verified as real by reading code)
| # | Sev | Area | Finding → required fix |
|---|---|---|---|
| 1 | P1 | packaging | `tts-local` pulls `antlr4-python3-runtime==4.9.3` (via hydra-core) and `encodec==0.1.1` (via vocos), which ship only sdists; `build_runtime.py` installs with `--only-binary :all:` → clean builds fail. Fix: build and pin wheels for these two (hash-pinned, built once in CI/locally and stored as pinned inputs) or add a narrowly scoped source-build allowance for exactly these packages; keep everything else wheel-only. |
| 2 | P1 | desktop | Preset editor cannot set a reference voice: `PresetEditor.tsx` voice section, `PresetAssetField` and `uploadPresetAsset` only know watermark/font and send no transcript, so `voice.reference_asset_id` is never set and F5 synthesis is rejected. Fix = task A3.2. |
| 3 | P2 | desktop | `ModelsSection.tsx` renders only OCR/ASR/separation; the `tts` (F5) model is never shown, so it cannot be installed. Fix = task A3.3. |
| 4 | P2 | engine | `requests.py:71-73` checks availability of `config.model` instead of the effective model (`effective_model(profile.model, config.model)`) the worker runs → false `LOCAL_MODEL_MISSING`. Fix and test with a source-selected model differing from the provider default. |
| 5 | P2 | engine | `jobs.py:123-125` memory hook unloads Ollama only at the default endpoint; providers with a non-default loopback `base_url` stay resident. Fix: unload every configured/used Ollama endpoint; test with two ports. |
| 6 | P2 | packaging | `pyinstaller` mechanism: `frameflow-sidecar.spec` indexes `backend_packages[extra]` without `tts-local` → KeyError. Fix: add the collection entry or reject `pyinstaller` + `tts-local` explicitly (the selected mechanism is `pbs-uv`). |
| 7 | P2 | desktop | `ProvidersSection.tsx` shows key form, price/cap inputs and the "no cap" warning for local providers (which forbid caps and keys) and ignores availability. Fix = task A3.1. |
After fixing: `make check`, then Codex review rounds per the project's review rule (max 3).

## A3. Desktop tasks for Part A
1. Providers section: branch on `capabilities.local` / `requires_key`; hide key, price, cap and the
   cap warning for local adapters; show availability (Ollama not running → "Start Ollama"; model
   not pulled → `ollama pull qwen3:8b`; F5 model not installed → link to Models).
2. Preset voice section for `f5_local`: upload reference audio (3–15 s) + required transcript,
   playback, select/replace/remove, persist `voice.reference_asset_id`; inline validation errors;
   non-commercial licence note for the F5 model and "use only voices you have the right to use".
3. Models section: add the TTS group; NC licence notice before install.
4. Tests: vitest for 1–3 with the mock API; engine API test preset-with-reference → batch → frozen
   reference on the source.
5. Build the Mac app (`make bundle TARGET=aarch64-apple-darwin`, `make verify-bundle`) and run one
   video end to end with local translation + F5 voice.

# Part B — Per-video setup flow (download first, set up each video on its own frames)

Date: 2026-12-14. Status: plan for handoff (not implemented). Base: `feat/phase1-integration`
(`9b0e650` or later). Owner decision (user, 2026-12-14): no automatic region detection; the user
chooses every region on the real video. Reference: a Vietnamese tool demo
(youtube.com/watch?v=Wmf7gwbz_ag) — paste many links → download all → pick a downloaded video →
scrub the preview → drag a box over the Chinese subtitles (blurred, Vietnamese subtitles placed in
the same box) → drag boxes over logos (blurred) → font size, original volume, mirror, colour shift,
remove music, choose voice with a sample, watermark text/logo (optionally scrolling) → Render.

## B1. Problems with the current flow
- The preset requires an OCR subtitle region before any video exists, so it is drawn on a blank
  "Neutral frame" (`PresetEditor.tsx`, `preset-form.ts`: "Draw the subtitle region for OCR").
- Per-video controls exist but are split: the OCR region is on `sources/:id/extraction`
  (`ExtractionSetupPage.tsx`, draws on the real video with a "Frame time" slider), while masks,
  watermarks, subtitle style, audio mix and mirror are in the editor (`features/editor/*`), which is
  oriented to subtitle editing after extraction.
- The Vietnamese subtitles are placed by ASS `alignment` + margins (`SubtitleStyle`,
  `media/render/subtitles.py::serialize_ass`), not by the box the user drew, so "cover the Chinese
  line with the Vietnamese line" needs manual margin fiddling.
- There is no per-source "run the rest of the pipeline" action; chains are only built at batch
  start (`jobs/chains.py::chain_kinds`).

## B2. Target flow
1. **Intake** (`batches/new`): paste many links (Bilibili, Douyin, RedNote) or add files → **Download
   all**. The batch runs download (+ proxy) only. A preset is optional here; if chosen it only
   pre-fills each video's setup (it never needs regions).
2. **Library / batch list**: every source shows thumbnail, duration and a setup status:
   `downloading → needs setup → ready to start → processing → review → done` (+ failed).
3. **Video setup** page (`sources/:id/setup`, new; the main per-video screen):
   - Player with scrubber (proxy video), frame-accurate pause; overlays drawn on the paused frame in
     source coordinates (reuse `RegionEditor`, `FramePicker`, editor `preview/geometry`).
   - **Subtitle box** (exactly one, required to start when the extraction mode uses OCR; optional
     for ASR-only): drag/resize on the video. It drives three things: the OCR region, a blur mask over
     the original subtitles, and the box the Vietnamese subtitles are rendered into.
   - **Logo boxes** (0..n): drag boxes; each is blur or solid fill (existing `Mask`).
   - **Watermark** (0..n, existing `Watermark`): text or image, drag to place, opacity; optional
     scrolling text (new, §4.5).
   - **Look & sound**: subtitle font size/colour/outline/background, original volume and Vietnamese
     voice volume separately (existing `AudioMix`), remove background music (existing music mode +
     separation), mirror (existing `Transform.mirror`), colour shift (new, §4.6), output aspect/crop
     (existing `Transform`).
   - **Voice**: pick provider voice with a play-sample button (for the local F5 voice: pick the
     reference voice — depends on the local-providers branch, §7).
   - **Apply preset** (fill everything except boxes, or including boxes when the preset has them)
     and **Save as preset** (stores boxes too, so a channel whose videos share a layout needs only
     a check per video).
   - **Start**: saves, then enqueues extract → translate → voice → preview render for this source
     (§4.4). A batch-level **Start all ready** does the same for every source in `ready to start`.
4. **Review**: existing editor (`sources/:id/editor`) and batch review for subtitle text, timing,
   voice and preview; **Render** as today.

## B3. Data model changes (engine)
- `RenderSpecValue.subtitle_box: NormalizedRect | None = None` (source-normalized, display
  orientation, same space as `Mask.rect`). Default `None` keeps today's alignment/margin behaviour,
  so stored specs and frozen snapshots stay valid (RenderSnapshot schema unchanged: the field is
  inside `render_spec`; old snapshots parse with the default).
- `RenderSpecValue.subtitle_box_mask_id: UUIDStr | None = None` links the box to the blur mask it
  created, so moving the box moves that mask and deleting the box deletes it; other masks are the
  user's logo boxes.
- `SubtitleStyle.background_rgba: Color | None = None` (box background for the Vietnamese line; ASS
  BorderStyle 3 when set).
- `Transform.color_shift: ColorShift | None` (§4.6) and `Watermark.scroll: WatermarkScroll | None`
  (§4.5) — both defaulted, optional tasks.
- The extraction config region stays the source of truth for OCR; the setup page writes it from
  the same box (see §4.3 for the single-save rule).
- `PresetValue`: `extraction_defaults.region` becomes optional for OCR (remove the validator that
  raises "OCR requires region"); presets may carry `render_spec_defaults.subtitle_box`. No
  migration is needed for presets (JSON values; new fields are defaulted). Existing presets with a
  region keep it and still pre-fill.

## B4. Engine work
### 4.1 Subtitle placement in the box (render + preview)
`serialize_ass` gains a `subtitle_box` path: compute the box in output pixels with the same
geometry as masks (`media/render/geometry.py`, crop/aspect/mirror aware — mirror flips the box);
emit the style with `Alignment=2`, `MarginL/R` = box left/right insets, and position the line
inside the box with `\an2\pos(x_center, box_bottom - padding)`; wrap width = box width (ASS
`WrapStyle 0` and margins); font size defaults to a value derived from box height when the user has
not set one. The editor/JASSUB preview uses the same serializer through `POST
/sources/{id}/preview/ass`, so preview and render agree. Golden tests: 16:9 and 9:16 sources, crop
to 9:16, mirror, two-line wrap, long Vietnamese line, box near the top.

### 4.2 Blur of the original subtitles
Creating the subtitle box creates/updates a `Mask(mode="blur")` with the same rect (id stored in
`subtitle_box_mask_id`); option "solid fill" switches the mask mode. Render already applies masks
before subtitles (`media/render/plan.py`), so the Vietnamese line is drawn over the blurred area.

### 4.3 One save for the setup page
New `PUT /sources/{id}/setup` (or extend the editor save) that, in one transaction with the
editor-revision CAS: updates `RenderSpecValue` (subtitle box, its mask, logo masks, watermarks,
style, audio, transform) and the extraction config region (only when it changed; bumps the
extraction config revision like `PUT /sources/{id}/extraction-config`). Rejects a box outside
[0,1] or smaller than 1% of the frame. Returns the new revisions. Rationale: two separate saves
could leave OCR region and render box disagreeing.

### 4.4 Per-source start
New `POST /sources/{id}/start` `{expected_editor_revision, until: "voiced" | "preview_rendered"}`:
requires the source downloaded and, for OCR modes, a region; builds the chain with the existing
`jobs/chains.py` machinery from `extract` onward (separation inserted when music mode ≠ original);
idempotent while a chain is active (returns the active job ids). `POST /batches/{id}/start-ready`
applies it to every `ready to start` source. Setup status (`needs setup`, `ready to start`) is
derived in `SourceDetail`/list views from: downloaded, region present (OCR modes), no active chain.

### 4.5 Scrolling watermark text (optional)
`Watermark.scroll = {direction: "left", speed_px_s}` rendered with FFmpeg `drawtext` `x` expression
(needs the libass/freetype FFmpeg already pinned); preview approximates with CSS animation and the
existing approximation notice.

### 4.6 Colour shift (optional, "né trùng")
`Transform.color_shift = {hue_deg ∈ [-30,30], saturation ∈ [0.8,1.2], brightness ∈ [-0.1,0.1]}` →
FFmpeg `hue`/`eq` filters in the fixed filter order after crop/mirror and before masks/subtitles.

### 4.7 Batch intake without regions
Batch creation with a preset whose `auto_run_until` is not `none` but has no region in an OCR
mode: the chain stops after download/proxy and the source shows `needs setup` instead of failing.

## B5. Desktop work
- New `features/sources/VideoSetupPage.tsx` with sub-panels: Player+Stage, Boxes (subtitle box,
  logo boxes list), Watermarks, Look & sound, Voice, Preset (apply/save), footer Start.
  Reuse: `FramePicker`, `RegionEditor` (extend to several rect kinds with colours and labels:
  subtitle box, logo, watermark), editor `preview/geometry`, `OverlayInspector`, `AudioInspector`,
  JASSUB `SubtitleLayer` with a sample line ("Phụ đề tiếng Việt mẫu…") so the user sees the
  Vietnamese line inside the box before extraction.
- Library and batch review: setup status chip and actions `Set up` / `Start` / `Start all ready`.
- Intake: button text "Download all"; preset select labelled "Pre-fill setup (optional)".
- Preset editor: region no longer required; frame picker lists downloaded project videos first
  and explains that boxes are best drawn on each video.
- Route `sources/:sourceId/setup`; the old `extraction` route stays reachable from setup
  ("Advanced extraction") and keeps working.

## B6. Tasks (TDD, one commit each)
1. Domain fields + defaults + compatibility tests (old specs/snapshots/presets parse; preset OCR
   without region validates).
2. ASS placement in box (`serialize_ass`) + geometry + golden tests; preview/ass route uses it.
3. Subtitle-box mask linkage (create/move/delete) in the save path.
4. `PUT /sources/{id}/setup` single-transaction save (+ CAS conflict, validation, extraction config
   revision bump only on change).
5. Setup status derivation in source detail/list; batch chain stop for OCR-without-region.
6. `POST /sources/{id}/start` and `POST /batches/{id}/start-ready` (+ idempotency, separation
   insertion, preconditions, events).
7. Regenerate API types.
8. `RegionEditor` multi-kind boxes (subtitle/logo/watermark) with keyboard nudge and min size.
9. `VideoSetupPage` (player, stage, panels, apply/save preset, Start) + route + tests with the
   mock API (draw box → save payload; Start → start request; conflict handling).
10. Library/batch status chips and actions; intake/preset copy changes.
11. Optional: scrolling watermark (engine + preview) and colour shift.
12. Manual acceptance on the Mac build: paste 5 links (incl. RedNote) → download all → set up two
    videos with different subtitle positions → start all ready → previews show Vietnamese lines in
    each video's box, originals blurred, logos blurred, watermark placed.

## B7. Dependencies and coordination
- Translation and voice for the Start chain come from Part A. The Voice panel reuses the Part A
  reference-voice picker (task A3.2) instead of building a second one.
- Touch points shared with that branch: `domain/preset.py`, `api/schemas/*`, generated API types,
  `PresetEditor.tsx`. Merge order: local-providers first, or rebase this work onto it.
- Rules for implementers: `make check` green per commit; generated types never hand-edited; no paid
  API calls or model downloads in tests; every route sync `def`, `ERROR_RESPONSES`, project scoping
  as existing routes.

## B8. Out of scope
Automatic subtitle-region detection (user decision), speaker-split voices, multi-language output,
uploading to platforms.
