# Plan: watermark library and subtitle style library (parallel execution)

Date: 2026-12-30. Design: `docs/superpowers/specs/2026-12-30-watermark-and-subtitle-style-library-design.md`
(sections 7.6 and 7.7 override earlier sections). Status: draft. The design is still waiting for user
approval and a Codex round-2 review, so a contract may still change. Phase 0 is the only place a
contract changes. After Phase 0, a contract change needs the coordinator, who then re-runs the
openapi regeneration (see "Hotspots").

Paths are relative to the repo root `/Users/buibatruong/Documents/Projects/frame-flow`.
Engine tests: `uv run --extra dev pytest <file>`. UI tests: `pnpm --filter desktop test -- <file>`.
Types: `make api-types`, `make ui-typecheck`, `make engine-typecheck`.

---

## How to run this plan

- **Before Phase 0:** the working tree already holds a large uncommitted change set (see
  `git status`). Ask the user whether to commit or branch it first. Commit only if the user says so.
  Until then, every unit works **in the same working tree**. Do not use worktrees: they would start
  from `HEAD` without that work.
- **File ownership is strict.** Each unit edits only the files it OWNS. It may read any file. If a
  unit needs a change in a file it does not own, it stops and writes the request in its report. It
  does not make the edit.
- **TDD inside each unit.** For each step, write the failing test first, run it and see it fail,
  then implement and see it pass.
- **During Phase 1,** each unit runs only its own test files, ruff/mypy on its own files, and
  `make ui-typecheck` (UI units). The full suites run in Phase 2, because other units are still
  editing at the same time.
- **Models** (from the user's SUBAGENTS.md): Phase 0 runs on `opus`/`medium`, because it makes
  contract decisions. Engine units A–D and UI units D-UI, E, G run on `sonnet`/`high`. F1 runs on
  `sonnet`/`high`, with an `opus`/`medium` reviewer if the store logic gets tangled. F2 runs on
  `sonnet`/`medium`. The Phase 2 adversarial check runs on `opus`/`high`.
- **Every unit's report** lists: files changed, tests added, test commands run with their results,
  and any cross-unit requests.

### Dependency graph

```
Phase 0 (contracts) ──┬─> A  engine library CRUD + to-library (from-source, presets/from-source)
                      ├─> B  engine preset<->project (freeze, materialize, add/apply, cleanup)
                      ├─> C  engine field ownership (library_style_fields)
                      ├─> D  engine render placement + drawtext metric + image aspect
                      ├─> G  UI placement + preview parity (WatermarkContent, OverlayLayer, ...)
                      ├─> DU UI library pages + nav/routes + SubtitleStyleFields extraction
                      ├─> E  UI preset editor slots + preset-status resolution
                      ├─> F1 UI studio data layer (store, setup model, editor model)
                      └─> F2 UI studio components (RegionsPanel, StyleLibraryActions, PresetDialog)
Soft dependencies inside Phase 1 (code against the contract, tests turn green when the other lands):
  F2 -> F1 (store actions), G <- D (text-metrics fixture values), DU/E -> G (WatermarkContent src props behaviour)
Phase 2: merge i18n check, regenerate api types if any contract moved, full suites, Codex, live check, DB backup.
```

---

## Phase 0: shared contracts (one agent, short)

Goal: every Phase 1 unit can code against fixed types, signatures, routes and fixtures. Phase 0
stops at stubs, except where noted (pure resolvers and repositories). Those are contracts that
several units call.

### Decisions Phase 0 fixes (flag each in the report, so Codex round 2 and the user can object)

1. **Units:** `margin_x_pct`, `margin_y_pct` and `width_pct` are **percent** (0–100), as their names
   say. Defaults: margins 3, `width_pct` 15. Bounds: margins 0–50, width 1–100.
2. **Legacy presets:** the new `presets.watermark_slots_json` column is **NULL** for old rows.
   Domain: `watermark_slots: list[WatermarkSlot] | None = None`. `None` means "legacy: derive the
   slots from `render_spec_defaults.watermarks`, one inline slot each, in order,
   `slot_id = watermark.id`". A validator rejects a preset that has `watermark_slots is not None`
   **and** a non-empty `render_spec_defaults.watermarks`, so there is one source of truth. The
   migration does not rewrite any preset data (anti-goal: losing preset data). The first save from
   the new preset editor writes slots and clears the inline list.
3. **Text box metric** (drawtext-compatible, design 7.7). `TextMetrics = {advance, top, bottom}` in
   output pixels at `font_size_px`. `top` and `bottom` are the actual glyph extents of *this* text
   (drawtext sets y=0 at the tallest glyph's top, so this is not the font's hhea ascent).
   - Box: `w = ceil(advance + 2*outline + 0.2*font_size_px)`, `h = ceil((bottom - top) + 2*outline)`.
   - Text inset inside the box: `x = outline + 0.1*font_size_px`, `y = outline`. The inset applies
     **only when `placement` is set**, so legacy free-rect renders do not move.
4. **Image aspect, only with `placement`:** a watermark with `placement` has a rect that already
   has the image's aspect. Render and preview then **fit inside the rect, keep the aspect, and
   center** (CSS `object-contain`; FFmpeg `force_original_aspect_ratio=decrease` plus a centered
   overlay). A rect-only (legacy or free) image watermark keeps today's behavior: `scale=w:h` and
   `object-fill`, with **byte-identical legacy argv**, tested the same way as for text.
8. **Which `enabled` wins:** a slot becomes a `Watermark` with
   `enabled = slot.enabled and inline.enabled` for an inline slot, and `enabled = slot.enabled` for
   a library slot. Disabled slots are **kept** (as `enabled=false` watermarks), as freeze does
   today. Render skips them.
9. **No dual-write (decided).** Dual-write would mean also writing the slots into the old inline
   list `render_spec_defaults.watermarks` for one release, so a downgraded build still sees them.
   It is not cheap:
   - a library slot has no preset asset, so an old build could not render its image or font;
   - it breaks the one-source-of-truth validator (decision 2).

   So a preset re-saved in the new format loses its watermarks if the app is downgraded. The DB
   backup (Phase 2 step 6) is the only rollback.
5. **Anchor math** (`resolve_watermark_rect`, the same in both languages):
   - The frame is the full output frame, padding included: `(0, 0, out_w, out_h)`.
   - Margins: `mx = margin_x_pct/100*out_w` and `my = margin_y_pct/100*out_h`.
   - Size:
     - image: `w = width_pct/100*out_w`, `h = w*img_h/img_w`;
     - text: the box from decision 3.
     - Then `w = min(w, out_w)` and `h = min(h, out_h)`.
   - Column: left gives `x = mx`, center gives `x = (out_w - w)/2` (margin ignored), right gives
     `x = out_w - mx - w`. Rows use the same rule on the y axis.
   - Clamp: `x` to `[0, out_w - w]` and `y` to `[0, out_h - h]`.
   - Returns a `NormalizedRect` (fractions), so the existing `output_rect_to_pixels` path is
     unchanged.
   - No placement returns `w.rect`. Placement with missing input (an image size or metrics not yet
     known) also returns `w.rect`, the last resolved value.
   - Anchor names: `top_left, top_center, top_right, middle_left, center, middle_right,
     bottom_left, bottom_center, bottom_right`.
6. **Library style fields:** `LIBRARY_STYLE_FIELDS` = the `SubtitleStyle` fields minus
   `font_artifact_id`, `alignment`, `margin_left_px`, `margin_right_px` and `margin_vertical_px`.
   `STYLE_POSITION_FIELDS` = the last four.
   `merge_library_style(base: SubtitleStyle, lib: LibraryStyleValue, font_artifact_id) -> SubtitleStyle`
   takes the library style's presentation fields and the font, and keeps `base`'s position fields.
7. **Migration number:** `0024_watermark_style_library.sql`, the next after 0023.

### Files Phase 0 OWNS (it hands them over to the named Phase 1 owner afterwards)

| File | Phase 0 work | Owner after Phase 0 |
|---|---|---|
| `engine/frameflow/db/migrations/0024_watermark_style_library.sql` (new) | tables `watermark_library` and `subtitle_style_library` (design 7.1 columns plus `created_by_preset_id TEXT NULL`; `name` UNIQUE, with CHECKs like 0019); `ALTER TABLE presets ADD watermark_slots_json TEXT NULL`, `ADD subtitle_style_id TEXT NULL` | frozen |
| `engine/frameflow/db/rows.py` | add `watermark_slots` and `placement` to `JSON_FIELDS`. **Do not add `style` globally:** `is_json` matches by field name for every row model, and `RecapScript.style` (`domain/recap.py:59`) is a plain TEXT column. Scope it by model, the way `voice` is scoped (`rows.py:33`): `style` is JSON only when `model.__name__ == "SubtitleStyleLibraryItem"` (the column stays `style_json`). Grep every row model (every model passed to `insert`/`get`/`select`) to confirm that no other row model has a `placement` or `watermark_slots` field; today only the new models do (`SubtitleRegion.style` is nested, not a row) | frozen |
| `engine/frameflow/domain/library.py` (new) | `WatermarkPlacement` (`mode: "anchor"`, anchor, margins, `width_pct`); `LibraryPlacement` (`anchor` or `{mode:"free", rect}`); `LibraryStyleValue`; `WatermarkLibraryItem`; `SubtitleStyleLibraryItem`; `WatermarkSlot` (`slot_id`, `source`, `inline`, `library_id`, `enabled`, with a validator: inline needs `inline`, library needs `library_id`); `LIBRARY_STYLE_FIELDS`, `STYLE_POSITION_FIELDS`, `merge_library_style()` (implemented, pure); `effective_watermark_slots(preset_value)` (implemented, pure, decision 2) | B (A may read) |
| `engine/frameflow/domain/render.py` | `Watermark.placement: WatermarkPlacement \| None = None`; validator: a text watermark with `placement` needs `font_size_px` | C |
| `engine/frameflow/domain/preset.py` | `PresetValue.watermark_slots`, `subtitle_style_id: UUIDStr \| None`, plus the decision-2 validator | B |
| `engine/frameflow/errors.py` | `ErrorCode.LIBRARY_ITEM_IN_USE`; `class LibraryItemInUse(FrameFlowError)` (409, `details={"presets": [names]}`) | frozen |
| `engine/frameflow/db/repositories/watermark_library.py`, `subtitle_style_library.py` (new) | implemented (mechanical, like `repositories/voices.py`): insert, get, list, `update(expected_revision)`, delete, `presets_using_*(conn, id) -> list[Preset]` (via `effective_watermark_slots` / `subtitle_style_id`), `find_same_content(conn, item) -> Item \| None` | A |
| `engine/frameflow/db/repositories/library_refs.py` (new) | `validate_library_refs(conn, value: PresetValue) -> None`: every `library_id` / `subtitle_style_id` exists, otherwise `ValidationFailed` | B |
| `engine/frameflow/services/library_files.py` (new) | `LIBRARY_ROOTS = {"watermarks": "library/watermarks", "styles": "library/styles"}`; `safe_library_file(app_data_dir, rel_path, root) -> Path \| None` (same rules as `safe_voice_file`). Implemented with tests. | A |
| `engine/frameflow/media/render/watermark_placement.py` (new) | `ImageSize`, `TextMetrics` dataclasses; `TextMeasure = Callable[[Watermark], TextMetrics \| None]`; `resolve_watermark_rect(w, out_w, out_h, *, image_size: ImageSize \| None, measure: TextMeasure \| None) -> NormalizedRect`; `text_inset(w) -> tuple[float, float]`. **Implemented** (pure, decision 5) | D |
| `engine/frameflow/api/schemas/library.py` (new) | `WatermarkLibraryView/Create/Update` (`expected_revision`), `SubtitleStyleLibraryView/Create/Update`, `WatermarkFromSourceRequest {source_id, watermark: Watermark, name}`, `StyleFromSourceRequest {source_id, style: SubtitleStyle, name}`, `PresetFromSourceRequest {source_id, preset: PresetValue, name}` → `PresetFromSourceResponse {preset: Preset, created_library_items: list[{kind: "watermark"\|"subtitle_style", id, name}]}`, `AddLibraryWatermarkRequest {library_id}` → `Watermark`, `ApplyLibraryStyleRequest {library_id, overwrite_all}` → `ApplyLibraryStyleResponse {style: SubtitleStyle, applied_fields: list[str]}`, `MaterializePresetRequest {preset_id}` → `MaterializePresetResponse {watermarks: list[Watermark], subtitle_style: SubtitleStyle}` | A (library CRUD and from-source schemas), B (source and materialize schemas); edits after Phase 0 go through the coordinator |
| `engine/frameflow/api/schemas/setup.py`, `api/schemas/editor.py` | `SetupPut.library_style_fields: list[str] = []`, `EditorSaveRequest.library_style_fields: list[str] = []` (validated against `LIBRARY_STYLE_FIELDS`, plus the position fields, so "apply preset" can use the same list) | C |
| `engine/frameflow/api/routes/watermark_library.py`, `subtitle_style_library.py`, `library_from_source.py`, `source_library.py` (new) | every route from design 7.1/7.6/7.7, with the final `response_model` and `responses=ERROR_RESPONSES`; bodies `raise NotImplementedError` (or 501). `library_from_source.py` holds `POST /watermark-library/from-source`, `POST /subtitle-style-library/from-source`, `POST /presets/from-source`. `source_library.py` holds `POST /sources/{id}/materialize-preset`, `POST /sources/{id}/library/watermarks`, `POST /sources/{id}/library/subtitle-style` | A: first three; B: `source_library.py` |
| `engine/frameflow/api/routes/__init__.py` | register the four routers. Register `library_from_source.router` **before** `presets.router` and the two library routers, so the literal `/…/from-source` paths can never be captured by a `/{id}` route. Today only GET/PUT/DELETE use `/{id}`, so nothing collides, but add a route test that `POST /presets/from-source` reaches the new handler | frozen |
| `tests/fixtures/watermark-placement.json` (new) | about 20 cases: `{name, watermark, out_w, out_h, image_size?, text_metrics?, expected: {x, y, width, height}}`. Covers all 9 anchors; 1080×1920 and 1920×1080; clamp; center-ignores-margin; no placement (rect passthrough); missing image size (fallback); text with outline. `text_metrics` is **given** here (no font needed). | frozen |
| `tests/fixtures/watermark-text-metrics.json` (new) | schema only: `{font: "NotoSans-Regular.ttf", cases: [{text, font_size_px, advance, top, bottom}]}`, with `cases: []` | D fills it |
| `tests/engine/test_watermark_placement.py` (new) | reads the fixture JSON and asserts each `expected` within 1e-6 | D |
| `tests/engine/test_library_contracts.py` (new) | migration applies on a copy of a DB at 0023 that holds a preset with inline watermarks; old preset reads back unchanged with `watermark_slots is None` and `effective_watermark_slots` gives one slot per watermark, in order; repo round-trips; `safe_library_file` rejects traversal and symlink escape; `merge_library_style` keeps position fields; slot validator; a `RecapScript` round trip through `rows.py` keeps `style` as plain text (guards the scoped `style` JSON mapping); `SubtitleStyleLibraryItem.style` round-trips as JSON | A |
| `engine/frameflow/services/preset_validation.py` (new) | `validate_preset_value(conn, value: PresetValue) -> None`: the existing private checks in `api/routes/presets.py` (`_validate_asset_refs` and the others) are moved here unchanged and called from the routes, plus `validate_library_refs`. A and B both call it, so A does not wait for B | B |
| `apps/desktop/src/features/editor/preview/watermark-placement.ts` (also) | `rectChanged(resolved, next, eps = 1e-4): boolean`, implemented with the resolver | G |
| `tests/engine/test_db_migrations.py` | bump the expected latest version, if the test pins it | frozen |
| `apps/desktop/src/features/editor/preview/watermark-placement.ts` (new) | `resolveWatermarkRect(w, outW, outH, {imageSize?, metrics?})` and `textInset(w)`, **implemented**, a mirror of the engine | G |
| `tests/ui/features/editor/watermark-placement.test.ts` (new) | reads `tests/fixtures/watermark-placement.json` (relative import `../../../fixtures/...`; if Vite refuses the path, read it with `node:fs`) | G |
| `apps/desktop/src/lib/api/openapi.json`, `schema.d.ts` | `make api-types` after the engine stubs exist | coordinator only (Phase 2 regen) |
| `apps/desktop/src/lib/api/types.ts` | aliases: `WatermarkPlacement`, `WatermarkSlot`, `WatermarkLibraryItem` (the view), `SubtitleStyleLibraryItem`, `ApplyLibraryStyleResponse`, `MaterializePresetResponse`, and the request types | coordinator only |
| `apps/desktop/src/features/watermark-library/api.ts`, `features/subtitle-style-library/api.ts` (new) | thin typed wrappers for CRUD, content URL, from-source, like `features/voices/api.ts` | DU |
| `apps/desktop/src/features/studio/library-api.ts` (new) | `materializePreset`, `addLibraryWatermark`, `applyLibraryStyle`, `presetFromSource` wrappers | F1 |
| `apps/desktop/src/i18n/vi.ts`, `en.ts` | add `nav.watermarks` and `nav.subtitleStyles`; add **namespace import lines** for new part files (see Hotspots): `watermarkLibrary`, `subtitleStyleLibrary`, `presetLibrary`, `studioLibrary` | coordinator only |
| `apps/desktop/src/i18n/parts/{watermark-library,subtitle-style-library,preset-library,studio-library}.{vi,en}.ts` (new) | one placeholder key each (`title`), so the namespaces exist | DU (the first two), E (`preset-library`), F2 (`studio-library`) |
| `apps/desktop/src/i18n/engine.ts` | message for `LIBRARY_ITEM_IN_USE` with a `{presets}` param (engine-codes test) | frozen |
| `apps/desktop/src/features/studio/panels/StyleLibraryActions.tsx` (new) | stub `export function StyleLibraryActions(): null` | F2 |

### Phase 0 steps

1. Write `tests/engine/test_library_contracts.py` and `test_watermark_placement.py` (failing).
2. Migration, rows, domain (library, render, preset), errors, repos, `library_refs`,
   `library_files`, `watermark_placement.py`, until both test files pass.
3. Schemas and route stubs, registered. Run `make engine-typecheck` and `make engine-lint`.
4. Fill `watermark-placement.json` by computing the cases **by hand from decision 5** (do not paste
   the code's output: the fixture is the spec). Then check the engine test passes.
5. `make api-types`; aliases in `types.ts`; UI API wrappers; i18n scaffolding; `engine.ts`; the
   UI resolver; the UI fixture test.
6. Run the full engine suite and the full UI suite once. Existing tests must still pass, since
   stubs are unreachable from the old code paths.

**Done when:** the full engine and UI suites are green. Both resolver fixture tests pass in both
languages. `make api-types-check` is clean after regeneration. The report lists the decisions
(1–9) and every route with its status (stub or implemented).

---

## Phase 1: parallel units

### Unit A: engine library CRUD and the to-library direction

- **OWNS:**
  - `engine/frameflow/services/watermark_library.py` (new)
  - `engine/frameflow/services/subtitle_style_library.py` (new)
  - `engine/frameflow/services/library_from_source.py` (new)
  - `engine/frameflow/api/routes/watermark_library.py`, `subtitle_style_library.py`, `library_from_source.py`
  - `engine/frameflow/db/repositories/watermark_library.py`, `subtitle_style_library.py`
  - `engine/frameflow/services/library_files.py`
  - `tests/engine/test_library_contracts.py`
  - `tests/engine/test_api_watermark_library.py`, `test_api_subtitle_style_library.py`, `test_library_from_source.py` (new)
- **Reads:** `services/voices.py`, `api/routes/voices.py`, `services/presets.py` (`copy_library_file`), `services/editor/save.py` (`validate_render_spec_assets`), `db/repositories/library_refs.py`, `domain/library.py`.
- **Depends on:** Phase 0.
- **Steps (each test first):**
  1. List, get and create (`POST /watermark-library` as multipart: JSON fields plus an optional
     image and font file; same for styles with a font). Storage:
     - files are written to `library/watermarks/<item id>-<uuid>.<ext>` or
       `library/styles/<id>-<uuid>.<ext>`;
     - sha256 and size are recorded;
     - image validation by PIL (format png/jpg/webp, size cap like the preset asset upload);
     - font validation like the preset font upload;
     - a duplicate name gives `ValidationFailed` (the UI suffixes).
  2. `PUT /{id}` with `expected_revision`:
     - the edit writes a **new** file name and the row update bumps `revision`;
     - the old file is deleted in `tx.after_commit`;
     - a failed commit removes the new file.
     - Test: a stale revision gives `RevisionConflict`, and no orphan file is left.
  3. `DELETE /{id}`:
     - inside the same write transaction, `presets_using_*` is non-empty → raise
       `LibraryItemInUse(details.presets=[names])`;
     - otherwise delete the row, and delete the files after commit.
     - Test: in use → 409, and the row and file still exist.
  4. `GET /{id}/content?part=image|font`: `FileResponse` through `safe_library_file`. A missing or
     corrupt row gives 404 or `PresetAssetCorrupt`.
  5. `POST /watermark-library/from-source` and `/subtitle-style-library/from-source`:
     - the body carries the **draft value** (design 7.6);
     - every artifact id must be a ready project artifact (reuse `validate_render_spec_assets`
       rules);
     - files are copied project → library;
     - dedupe: `find_same_content` (same sha256 and the same fields) returns the existing item;
     - a name clash gets " (2)", " (3)";
     - a style keeps only `LIBRARY_STYLE_FIELDS`.
  6. `POST /presets/from-source`, **in one transaction:**
     - turn **every** draft watermark into a slot, in draft order:
       - image watermarks and watermarks with their own font become library slots named
         "<preset> – watermark N";
       - plain text watermarks (bundled font) become inline slots;
     - clear `render_spec_defaults.watermarks`, since the slots are now the only source;
     - a custom subtitle font becomes the style "<preset> – kiểu chữ" and sets
       `subtitle_style_id`;
     - set `created_by_preset_id`;
     - validate with the Phase 0 `validate_preset_value(conn, value)` (in
       `services/preset_validation.py`, which B owns; do not edit it);
     - insert the preset;
     - return `{preset, created_library_items}`.
     - Tests:
       - a failure mid-way leaves no rows and no files;
       - **mixed watermarks** (text, image, text with its own font, text) give 4 slots in that
         order (inline, library, library, inline), an empty inline list, and 2 created items;
       - a disabled draft watermark keeps `enabled=false` on its slot.
- **Done when:** all A tests pass, ruff and mypy are clean on A's files, and the routes return the
  Phase 0 schemas unchanged (no openapi diff).

### Unit B: engine preset ↔ project (freeze, materialize, add, apply, cleanup)

- **OWNS:**
  - `engine/frameflow/services/presets.py`
  - `engine/frameflow/services/library_materialize.py` (new)
  - `engine/frameflow/api/routes/presets.py`, `api/routes/source_library.py`
  - `engine/frameflow/db/repositories/presets.py`, `db/repositories/library_refs.py`, `services/preset_validation.py`
  - `engine/frameflow/domain/library.py`, `domain/preset.py`
  - `engine/frameflow/jobs/cleanup.py`
  - tests: `tests/engine/test_preset_freeze.py`, `test_api_presets.py`, `test_cleanup.py` (extend); `tests/engine/test_source_library.py` (new)
- **Reads:** `services/voices.py`, `services/library_files.py`, `db/repositories/*_library.py`, `services/workflow_start.py`, `services/source_start.py`.
- **Depends on:** Phase 0. Uses the A-owned repos as delivered by Phase 0. Does not need A's services.
- **Steps (each test first):**
  1. **Preset validation:**
     - `POST /presets` and `PUT /presets/{id}` call Phase 0's
       `services/preset_validation.validate_preset_value` (the checks moved there), which also
       runs `validate_library_refs`. B extends it for slots;
     - inline slots go through the existing `_validate_asset_refs`;
     - `_refs` / `preset_asset_referenced` in the repo include inline-slot watermark assets, so
       deleting a preset asset that an inline slot uses is still blocked.
     - Test: an unknown `library_id` gives 422; a legacy preset (slots None) still validates.
  2. **Freeze** (`prepare_preset_freeze` / `commit_preset_freeze`):
     - iterate `effective_watermark_slots` in order. Keep **every** slot, disabled ones included,
       as today: `enabled` follows decision 8. Render skips the disabled ones;
     - inline slots go the old way (preset assets);
     - library slots: read the row, copy the image and font with `copy_library_file`
       (producer_step `preset_freeze`), and build a `Watermark`:
       - a new `id` per slot;
       - `placement` kept from `placement_json` mode anchor;
       - `rect` = the free rect, or a placeholder resolved at the frozen 1080×1920 reference
         (`rect` is required; render re-resolves it). For an image, the placeholder needs the
         image size: read it with PIL from the library file at freeze time. For text, use the
         drawtext metric from D's `watermark_measure` if it is available; otherwise use a
         `font_size_px`-based estimate (only the placeholder; render re-measures);
     - `subtitle_style_id`: copy the font, then `merge_library_style` into
       `render_spec_defaults.subtitle_style`;
     - the frozen preset holds no library ids (design 7.6 says `watermark_ids=[]`; with slots this
       becomes): the expanded watermarks go into `render_spec_defaults.watermarks` in slot order,
       `watermark_slots=None` (the frozen form is a plain render spec), and
       `subtitle_style_id=None`;
     - `PreparedFreeze` records `(library kind, id, revision)` for each item read;
     - `commit_preset_freeze` re-reads each one: missing or a different revision gives
       `RevisionConflict`;
     - the copy wrapper is like `_copy_voice`: on a file error, re-read the row; gone or a new
       revision gives `RevisionConflict`, otherwise the original error is kept (7.7).
     - Tests:
       - order is kept for mixed slots (inline, library, inline);
       - the same library item in two slots gives two distinct ids;
       - a disabled slot is kept as an `enabled=false` watermark at its position (an inline slot
         with `slot.enabled=true` and `inline.enabled=false` also gives `enabled=false`);
       - an image placeholder rect has the image's aspect at 1080×1920;
       - a revision bump between prepare and commit gives a conflict;
       - the row is deleted mid-copy gives a conflict;
       - a file error with the same revision gives the original error;
       - the style keeps the preset's position fields.
  3. **`library_materialize.py`:**
     - `copy_library_item_into_project` sets producer_step **`library_materialize`**;
     - `materialize_preset(db, source, preset_id)`: copy legacy `preset_assets` and library items
       in one transaction, and return `MaterializePresetResponse` (same watermark-building rules as
       freeze: new ids, every slot kept, `enabled` per decision 8);
     - `rematerialize_watermark(source, library_id)` is the same as add, for F1's draft restore
       (F1 step 8); it reuses the add endpoint, so no new route is needed;
     - `add_library_watermark(source, library_id)` returns a `Watermark` with a new id;
     - `apply_library_style(source, library_id, overwrite_all)` is **pure**: it copies the font
       and returns `{style, applied_fields}`. `applied_fields` = `LIBRARY_STYLE_FIELDS` that the
       library sets. The engine ignores `overwrite_all`; the UI decides what to keep. Keep the
       field in the request for the response contract.
     - Tests: `test_source_library.py` covers each endpoint, that no spec is written, and that
       artifacts are inserted with the right producer_step.
  4. **Routes** in `source_library.py`: replace the stubs and map errors.
  5. **`jobs/cleanup.py`:**
     - in `plan_cleanup`, `assets/` files whose artifact has producer_step `library_materialize`
       become eligible when they are not referenced by any render spec value of the project's
       sources (current spec, plus `pinned_artifact_ids` for snapshots) and `created_at` is older
       than **30 days** (the grace period covers drafts that were left unsaved);
     - the eligibility query and the artifact row deletion run **inside the cleanup write
       transaction**, so a save that references the artifact at the same moment either wins or
       sees it gone; files are deleted after commit;
     - other `assets/` files stay excluded, and batch-freeze copies (`preset_freeze`) are never
       cleaned;
     - Test: referenced → kept; unreferenced and 29 days old → kept; unreferenced and 31 days old
       → deleted; a `preset_freeze` asset → never deleted.
  6. **Missing asset on save:** C implements the clear refusal (C step 3). B only adds an
     end-to-end test in `test_source_library.py` once C lands: a cleaned copy makes the save
     fail with that message.
- **Done when:** all B tests pass. The old freeze tests still pass (voice path unchanged). Ruff and
  mypy are clean.

### Unit C: engine field ownership

- **OWNS:**
  - `engine/frameflow/domain/render.py`
  - `engine/frameflow/services/setup.py`, `services/editor/save.py`
  - `engine/frameflow/api/schemas/setup.py`, `api/schemas/editor.py` (validators only; no new fields after Phase 0)
  - tests: `tests/engine/test_style_ownership.py` (new); extend `test_api_setup.py` and the editor save tests under `tests/engine/editor/`
- **Reads:** `domain/library.py`, `ai/tools.py` (ensure the AI path is unchanged).
- **Steps (each test first):**
  1. `carry_user_ownership(stored, incoming, library_style_fields=())`:
     - a field named in `library_style_fields` is removed from the owned list and is not counted
       as "changed", even if it differs;
     - the other fields behave as today.
     - Tests: a field applied from the library is not owned after save; a field changed by the user
       in the same save but not in the list is owned; a field previously owned and re-set by the
       library is released.
  2. `save_setup` and editor `save` pass `request.library_style_fields`. Test both API paths.
  3. **Missing asset message:** in `validate_render_spec_assets`, a missing `library_materialize`
     artifact (it may have been cleaned) raises `ValidationFailed` with a message that names the
     watermark or the style font and says to add it again. Test it on both save paths.
  4. Confirm the AI writes (`ai/tools.py`) cannot pass the list (they do not call these paths with
     it). Add a regression test that an AI write leaves `user_style_fields` unchanged.
- **Done when:** the C tests and the existing setup, editor and subtitle-style tests pass.

### Unit D: engine render placement, drawtext metric, image aspect

- **OWNS:**
  - `engine/frameflow/media/render/plan.py`, `media/render/execute.py`
  - `engine/frameflow/media/render/watermark_placement.py`
  - `engine/frameflow/media/render/watermark_measure.py` (new)
  - `tests/fixtures/watermark-text-metrics.json`
  - tests: `tests/engine/test_watermark_placement.py`, `test_watermark_measure.py` (new); extend `test_render_plan.py`, `test_render_execute.py`
- **Reads:** `media/render/geometry.py`, `media/render/fonts.py`, `media/render/text_layout.py` (do NOT use `font_measure`: it measures libass cells, design 7.7).
- **Steps (each test first):**
  1. `watermark_measure.measure_drawtext(font_path, text, size) -> TextMetrics`:
     - PIL `ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)`;
     - `advance = font.getlength(text)`;
     - `top` / `bottom` from `font.getbbox(text, anchor="ls")`.
     - Fill `watermark-text-metrics.json` for the bundled Noto Sans: 4–6 strings (ASCII, Vietnamese
       with diacritics, digits, a long string) at sizes 24, 48 and 96.
  2. **Empirical check** (skip if ffmpeg is missing, like the other media tests): render a text
     watermark with `placement` on a black frame, find the non-black bbox, and assert it lies
     inside the resolved rect and touches the inset within ±2 px. If it fails, fix the metric and
     tell the coordinator. Decision 3 then needs revisiting in Phase 0 terms: update both resolvers
     and the fixture together.
  3. `RenderInputs` adds:
     - `watermark_image_sizes: Mapping[str, tuple[int, int]]` (read in `execute` materialize with
       `PIL.Image.open(...).size`);
     - `watermark_text_metrics: Mapping[str, TextMetrics]` (measured in materialize with the same
       font file that drawtext gets).
     - `build_render_plan` stays pure.
  4. `build_render_plan`: replace `wm.rect` with
     `resolve_watermark_rect(wm, out_w, out_h, image_size=..., measure=lambda w: metrics.get(w.id))`.
     - Text with placement: drawtext `x`/`y` = `text_inset(wm)` rounded.
     - Image **with placement**: scale to fit inside the rect, keeping the aspect, and center
       (decision 4). Image without placement: unchanged `scale=w:h`.
     - Tests:
       - a placement watermark lands at the right corner for both 1080×1920 and 1920×1080 from the
         same spec;
       - a legacy rect-only watermark gives byte-identical argv, for **both text and image**;
       - an image with placement shows `force_original_aspect_ratio=decrease` and centered
         coordinates in the argv;
       - disabled watermarks are skipped;
       - order is kept.
  5. A preview render (the downscale step) uses final-geometry placement. Test the preview argv.
- **Done when:** the D tests and all `test_render_*` pass. The text-metrics fixture is filled.
  The empirical test passes, or was skipped with a stated reason.

### Unit G: UI placement and preview parity

- **OWNS:**
  - `apps/desktop/src/features/editor/preview/watermark-placement.ts`
  - `apps/desktop/src/features/editor/preview/watermark-measure.ts` (new)
  - `apps/desktop/src/features/editor/preview/WatermarkContent.tsx`, `OverlayLayer.tsx`, `VideoCanvas.tsx` (only if `object-fill` there is the watermark)
  - `apps/desktop/src/features/editor/OverlayFields.tsx`
  - `apps/desktop/src/features/studio/StageRegionEditor.tsx`, `features/studio/setup-boxes.ts`
  - `apps/desktop/src/lib/ui/RegionEditor.tsx` (only if needed)
  - tests: `tests/ui/features/editor/watermark-placement.test.ts`, `watermark-measure.test.ts` (new), `watermark-content.test.tsx`, `preview-components.test.tsx`, `tests/ui/features/studio/stage.test.tsx`
- **Reads:** `tests/fixtures/watermark-text-metrics.json`, `features/editor/preview/bundled-fonts.ts`, `cover.ts`.
- **Steps (each test first):**
  1. `watermark-measure.ts`:
     - `measureWatermarkText(family, text, size) -> TextMetrics | null` with canvas:
       `advance = measureText.width`, `top = -actualBoundingBoxAscent`,
       `bottom = actualBoundingBoxDescent`;
     - returns null until the font is loaded.
     - jsdom has no canvas metrics: unit-test the composition with a stubbed context, and a test
       that the fixture schema parses. **Real parity is checked live in Phase 2**, within ±2 px of
       the fixture.
  2. `WatermarkContent`:
     - new props `imageSrc?: string` and `fontSrc?: string`, which win over the artifact lookup, so
       library pages can pass `/watermark-library/{id}/content` (design 7.6);
     - the image uses `object-contain` **only when `placement` is set**; a rect-only image keeps
       `object-fill`;
     - text is positioned by `textInset` when `placement` is set (legacy layout is unchanged).
     - Tests: `src` override; `object-contain` with placement and `object-fill` without; inset
       applied only with placement.
  3. `OverlayLayer`, `OverlayFields` and `StageRegionEditor` read the rect through
     `resolveWatermarkRect` (image size from `naturalWidth/Height` via an `onLoad` callback; metrics
     from `watermark-measure`).
     - `OverlayFields`: typing a rect that differs from the resolved rect drops `placement`; typing
       the same value keeps it.
     - Test both cases.
  4. `setup-boxes.ts`: a drag or resize that changes the rect drops `placement`; a no-op drag
     keeps it. Use `rectChanged(resolved, next, eps)` (implemented in Phase 0). F1 uses the same
     helper in `applyBoxes`.
- **Done when:** the G tests pass, `make ui-typecheck` is clean, and the fixture test is green.

### Unit DU: UI library pages, navigation, SubtitleStyleFields

- **OWNS:**
  - `apps/desktop/src/features/watermark-library/*` (new: `WatermarkLibraryPage.tsx`, `WatermarkLibraryEditor.tsx`, `AnchorGrid.tsx`, `watermark-form.ts`, plus the Phase 0 `api.ts`)
  - `apps/desktop/src/features/subtitle-style-library/*` (new: `SubtitleStyleLibraryPage.tsx`, `style-form.ts`, plus `api.ts`)
  - `apps/desktop/src/features/studio/panels/SubtitleStyleFields.tsx` (new, extracted), `features/studio/panels/TextStylePanel.tsx`
  - `apps/desktop/src/app/AppShell.tsx`, `app/paths.ts`, `app/router.tsx`, `app/routes.tsx`
  - `apps/desktop/src/i18n/parts/watermark-library.*.ts`, `subtitle-style-library.*.ts`
  - tests: `tests/ui/features/watermark-library/*.test.tsx`, `tests/ui/features/subtitle-style-library/*.test.tsx` (new); extend `tests/ui/app/sidebar-navigation.test.tsx`, `router.test.tsx`, `tests/ui/features/studio/text-style-panel.test.tsx`
- **Reads:** `features/voices/*` (pattern), `WatermarkContent.tsx`, `watermark-placement.ts`.
- **Steps (each test first):**
  1. Nav and routes: "Watermark" and "Kiểu phụ đề" next to "Giọng mẫu"; `paths.watermarks` and
     `paths.subtitleStyles`; page titles in `AppShell`. Test the sidebar entries and the routes
     (lazy pages).
  2. Extract `SubtitleStyleFields` from `TextStylePanel` with no behavior change. The existing
     `text-style-panel.test.tsx` must pass unchanged. `TextStylePanel` renders
     `<StyleLibraryActions />` (an F2 stub) in the panel header.
  3. Watermark page:
     - list cards with a small preview;
     - create, rename, edit, duplicate, delete;
     - the editor has kind, text or image upload, font upload, size, colors, outline, opacity, the
       3×3 `AnchorGrid`, margin sliders (default 3), width (image only), and a "free" mode;
     - preview on fixed 1080×1920 and 1920×1080 frames using `WatermarkContent` with
       `imageSrc`/`fontSrc` and `resolveWatermarkRect`;
     - delete in use shows `LIBRARY_ITEM_IN_USE` with the preset names;
     - edit sends `expected_revision`, and a conflict reloads.
  4. Style page: list, create, rename, edit (using `SubtitleStyleFields` without the position
     fields), duplicate, delete, and a one-line sample preview on both frames.
  5. Tests mirror `voices-page.test.tsx`: list, create, edit with revision, delete blocked,
     duplicate naming, anchor grid selection writes `placement`.
- **Done when:** the DU tests and the existing app and text-style tests pass. Typecheck is clean.

### Unit E: UI preset editor slots and preset-status resolution

- **OWNS:**
  - `apps/desktop/src/features/presets/PresetEditor.tsx`, `preset-form.ts`, `labels.ts`
  - `apps/desktop/src/features/presets/PresetWatermarkSlots.tsx`, `PresetSubtitleStyleField.tsx` (new)
  - `apps/desktop/src/features/studio/preset-status.ts`, `features/studio/PresetChip.tsx`
  - `apps/desktop/src/i18n/parts/preset-library.*.ts`
  - tests: `tests/ui/features/presets/preset-editor.test.tsx`, `preset-form.test.ts`; `tests/ui/features/studio/preset-status.test.ts`, `preset-chip.test.tsx`
- **Reads:** the library `api.ts` files, `WatermarkContent.tsx`, `watermark-placement.ts`.
- **Steps (each test first):**
  1. `preset-form.ts`:
     - the form value holds an ordered slot list;
     - loading a legacy preset (`watermark_slots` null) derives inline slots, mirroring
       `effective_watermark_slots`;
     - saving writes `watermark_slots` and clears `render_spec_defaults.watermarks`;
     - `subtitle_style_id` is kept.
     - Tests: a legacy round trip keeps order and content; saving an unchanged legacy preset
       changes nothing beyond the slot conversion.
  2. `PresetWatermarkSlots`:
     - add from library (multi-select; one item can be added twice);
     - inline slots are labelled "riêng của preset", editable and deletable;
     - reorder, enable or disable;
     - an "Open library" link.
  3. `PresetSubtitleStyleField`:
     - pick one or "Không dùng";
     - when one is selected, the preset's inline style section shows **only the position fields**
       (7.6).
  4. **Preset preview:**
     - the preset editor's watermark preview iterates the slots (enabled ones) and reads each
       rect through `resolveWatermarkRect`, on fixed 1080×1920 and 1920×1080 frames;
     - library slots render with `WatermarkContent` using
       `imageSrc`/`fontSrc = /watermark-library/{id}/content?part=…`;
     - inline slots keep the preset-asset URLs, as today.
     - Test: a library slot with anchor bottom-right is drawn at the resolved rect, with the
       library content URL.
  5. `preset-status.ts`:
     - `presetGroups` gets an optional `libraryStyle`;
     - the style group compares the video against `merge_library_style`-equivalent resolution
       (the library wins for presentation fields);
     - without it, the behavior is the old one;
     - `PresetChip` fetches the library style when `subtitle_style_id` is set.
     - Test: a video made from a preset with a library style shows "same".
- **Done when:** the E tests pass. Old preset-editor tests still pass, or were updated with a
  reason given in the report.

### Unit F1: UI studio data layer

- **OWNS:**
  - `apps/desktop/src/features/studio/studio-store.ts`, `features/studio/apply-library-preset.ts`, `features/studio/library-api.ts`
  - `apps/desktop/src/features/sources/video-setup-model.ts`
  - `apps/desktop/src/features/editor/model.ts`, `features/editor/store.ts`
  - tests: `tests/ui/features/studio/studio-store.test.ts`, `save-model.test.ts`, `tests/ui/features/editor/model.test.ts`, `store.test.ts`, `history.test.ts`
- **Reads:** `features/editor/history.ts`, `watermark-placement.ts`, `preset-status.ts`.
- **Store contract** (fixed here, so F2 can code against it):
  - `addLibraryWatermark(libraryId: string): Promise<void>`
  - `applyLibraryStyle(libraryId: string, opts: { overwriteAll: boolean }): Promise<{ kept: number }>`
  - `saveWatermarkToLibrary(watermarkId: string, name: string): Promise<void>`
  - `saveStyleToLibrary(name: string): Promise<void>`
- **Steps (each test first):**
  1. `completeRenderSpec` and `sameDraft` carry `placement`. Test: a round trip from server state
     → draft → server state is not dirty when `placement` is set.
  2. **Pending applied-field set:**
     - `SetupDraft.library_style_fields: string[]` and `EditorDraft.library_style_fields: string[]`;
     - `sameDraft` / `isDirty` count it, so an ownership-only change counts as unsaved;
     - `updateSubtitleStyle` removes any field the user edits from the set;
     - editor history records it, so undo and redo restore it;
     - `serializeDraft` / `migrateDraft` keep it (an old stored draft gets `[]`; do not bump the
       schema version unless `migrateDraft` requires it);
     - `setupPayload` and `toSaveRequest` send it, and it is cleared after a successful save.
  3. `applyLibraryStyle`:
     - call the API;
     - keep the fields in `user_style_fields` unless `overwriteAll` is set;
     - merge the rest into the draft, without touching `subtitle_box` or the position fields;
     - add the applied fields to the pending set;
     - with `overwriteAll`, also clear `user_style_fields` locally and send every applied field;
     - return the kept count.
  4. `addLibraryWatermark` appends the returned `Watermark` to the draft (the owner draft: setup
     or editor).
  5. `applyPreset` / `applyLibraryPreset`:
     - call `materializePreset(source, preset)` first, so no image or font is dropped;
     - replace the watermarks;
     - apply the preset style as today (it overwrites all fields) and put the fields the preset
       set into the pending set, so they are not counted as user-owned (7.6 fix);
     - a failure changes nothing.
  6. `presetFromDraft` callers switch to `presetFromSource`: `presetFromDraft` builds the
     `PresetValue`, and the engine creates the library items. Keep `presetFromDraft` pure.
  7. `applyBoxes` drops `placement` on a real change (via `rectChanged` in `watermark-placement.ts`,
     which Phase 0 implements).
  8. **Draft restore with a cleaned copy:**
     - when a stored draft is restored (`migrateDraft` / rebase), find each watermark whose
       artifact is no longer in the project's assets (the editor state's asset list);
     - if the watermark came from the library (keep `library_id` on the draft watermark as a
       UI-only field; it is never sent to the engine: strip it in every engine call, including `presetFromSource`, watermark/style from-source and both save paths (setup and editor), with a test that asserts no request body contains `library_id`) and the library item still exists, call
       `addLibraryWatermark` again and swap in the new artifact ids, keeping the watermark's own
       id and edits;
     - otherwise leave it, and the save refusal (C step 3) tells the user to re-add it.
     - Test: a restored draft with a missing copy is re-materialized; with the library item gone,
       the draft is unchanged and the save error is shown.
- **Done when:** the F1 tests pass, including undo/redo of the pending set and a dirty state on an
  ownership-only change. Typecheck is clean.

### Unit F2: UI studio components

- **OWNS:**
  - `apps/desktop/src/features/studio/panels/RegionsPanel.tsx`, `panels/StyleLibraryActions.tsx`
  - `apps/desktop/src/features/studio/PresetDialog.tsx`
  - `apps/desktop/src/features/studio/LibraryPickerDialog.tsx` (new)
  - `apps/desktop/src/i18n/parts/studio-library.*.ts`
  - tests: `tests/ui/features/studio/regions-panel.test.tsx`, `style-library-actions.test.tsx` (new), `preset-chip.test.tsx` only if `PresetDialog` changes break it (coordinate with E)
- **Depends on:** F1's store contract. Write against it; the tests go green once F1 lands.
- **Steps (each test first):**
  1. `RegionsPanel` Watermark section: a "Từ thư viện" button opens `LibraryPickerDialog` and calls
     `addLibraryWatermark`; "Lưu vào thư viện" for the selected watermark asks for a name and calls
     `saveWatermarkToLibrary`.
  2. `StyleLibraryActions`:
     - "Áp dụng kiểu từ thư viện" opens the picker and calls `applyLibraryStyle`;
     - a toast "Đã giữ N chỉnh sửa của bạn" with a "Ghi đè tất cả" action, which calls it again
       with `overwriteAll`;
     - "Lưu kiểu này vào thư viện".
  3. `PresetDialog` "save as preset" uses `presetFromSource` and shows the created library items'
     names in the success notice.
- **Done when:** the F2 tests pass and typecheck is clean.

### File ownership matrix (no file has two owners)

| Area | Owner |
|---|---|
| migration, `rows.py`, `errors.py`, `api/routes/__init__.py`, `engine.ts` | Phase 0 (frozen afterwards) |
| `openapi.json`, `schema.d.ts`, `lib/api/types.ts`, `i18n/vi.ts`, `i18n/en.ts` | coordinator only |
| library repos, `library_files.py`, the library services and routes, `library_from_source.py`, `presets/from-source` | A |
| `services/presets.py`, `services/preset_validation.py`, `routes/presets.py`, repo `presets.py`, `library_refs.py`, `domain/library.py`, `domain/preset.py`, `library_materialize.py`, `source_library.py`, `jobs/cleanup.py` | B |
| `domain/render.py`, `services/setup.py`, `services/editor/save.py`, schemas `setup.py` and `editor.py` | C |
| `plan.py`, `execute.py`, `watermark_placement.py`, `watermark_measure.py`, the text-metrics fixture | D |
| preview resolver and measure, `WatermarkContent`, `OverlayLayer`, `OverlayFields`, `StageRegionEditor`, `setup-boxes.ts` | G |
| library feature folders, `SubtitleStyleFields`, `TextStylePanel`, `app/*` | DU |
| `features/presets/*`, `preset-status.ts`, `PresetChip.tsx` | E |
| `studio-store.ts`, `apply-library-preset.ts`, `library-api.ts`, `video-setup-model.ts`, editor `model.ts` and `store.ts` | F1 |
| `RegionsPanel`, `StyleLibraryActions`, `PresetDialog`, `LibraryPickerDialog` | F2 |

---

## Hotspots and how they are kept conflict-free

- **`i18n/en.ts` / `vi.ts`** (2,385 lines, one object each): only Phase 0 edits them. It adds
  `nav.*` and four namespace entries, each importing a part file
  (`watermarkLibrary: watermarkLibraryVi`, …). Each unit owns its own `i18n/parts/<ns>.{vi,en}.ts`.
  The `Messages = Widen<typeof vi>` type and `parity.test.ts` keep working, because the parts are
  plain object literals. A unit that needs a key under an **existing** namespace (for example
  `studio.*`) uses its own namespace instead. If that is impossible, it lists the key in its report
  and the coordinator adds it in Phase 2.
- **`schema.d.ts` / `openapi.json` / `lib/api/types.ts`:** Phase 0 generates them once, from the
  complete schemas and stubs. Phase 1 units do **not** change the API schema. If one must, it
  reports the change, and the coordinator runs `make api-types` once in Phase 2 and re-runs
  `make ui-typecheck`.
- **`studio-store.ts`:** F1 only. F2, E and G reach the store through the action contract above,
  or through selectors that already exist.
- **`video-setup-model.ts` / editor `model.ts`:** F1 only. G gives helpers in its own files, which
  F1 calls.
- **`TextStylePanel.tsx`:** DU only. F2's buttons enter through the `StyleLibraryActions` stub
  created by Phase 0.
- **`domain/render.py`:** Phase 0 first (placement), then C (ownership). They never run at the
  same time.
- **Preset validation:** Phase 0 moves the checks into `services/preset_validation.py` (B owns it). A only calls `validate_preset_value`, so A never edits `api/routes/presets.py` and never waits for B.

---

## Phase 2: integration, verification, review, migration safety

1. **Merge check** (coordinator): `git status` lists only owned files per unit. Collect the
   cross-unit requests from the reports and apply them, each by its owner.
2. **Regenerate** if any contract moved: `make api-types`, then `make api-types-check` must be
   clean.
3. **Full suites:** `make engine-lint engine-typecheck engine-test`, `make ui-typecheck ui-lint ui-test`,
   `make packaging-test`. Fix by owner; rerun until green.
4. **Codex review** (CODEX-REVIEW.md):
   - the working tree also holds unrelated WIP, so use the §2.1 read-only `task` with the explicit
     file list from the ownership matrix and "Do NOT edit any files.";
   - focus: placement parity between engine and UI, freeze and revision races, delete-in-use
     transaction scope, ownership of `library_style_fields` on both save paths, the legacy-preset
     path (slots None), the cleanup eligibility query;
   - run the §3 loop, up to 3 rounds; escalate open points to the user;
   - if Codex is out of quota, use the documented fallback: an independent `opus`/`high` reviewer
     agent, reported as the fallback.
5. **Live check** (memory: drive the app after the build without asking):
   - build with the runtime bundle step (memory: `tauri build` alone ships the old engine);
   - create a text and an image watermark with anchor bottom-right;
   - put them in a preset with a library style;
   - batch-create one 9:16 and one 16:9 video; check that the preview and the rendered output put
     the watermark in the same corner within ±2 px;
   - apply a library style over a user-edited field and check "Đã giữ 1 chỉnh sửa";
   - try to delete an in-use item and check that the preset names are shown.
6. **DB backup before the migration on the user's machine** (project memory; migration 0024 runs
   when the sidecar starts):
   - this backup is the **only rollback**. Migration 0024 has no down step;
   - there is no dual-write (decision 9), so a preset re-saved in the new slot format loses its
     watermarks if the app is downgraded to an older build. Restoring this backup is the way back,
     and it also loses everything done after the upgrade. Tell the user this before upgrading;
   - quit FrameFlow;
   - `cp "$HOME/Library/Application Support/FrameFlow/frameflow.db" "$HOME/Library/Application Support/FrameFlow/frameflow.db.bak-0023-$(date +%Y%m%d%H%M)"`,
     plus the `-wal`/`-shm` files if present;
   - keep **one** backup only (memory: the disk is nearly full) and delete older `.bak-*` first;
   - then launch the new build, or run `make migrate`;
   - verify that `SELECT max(version)` reports 24, that the old presets list unchanged in the UI,
     and that a legacy preset with watermarks still renders them.
7. **Report** to the user: units done, the test totals, the Codex block (§5), and the open
   decisions from Phase 0 (1–9) if the user has not confirmed them.

## Open points to confirm with the user or Codex round 2

- Decisions 1–9 in Phase 0, especially 2 (legacy slots kept as NULL, not migrated), 3 (text box
  constants) and 9 (no dual-write: a downgrade after a re-save loses that preset's watermarks).
- Freeze writes a placeholder `rect` for anchor-placed library watermarks (resolved at 1080×1920).
  Render always re-resolves it, so the placeholder only matters to old code that ignores
  `placement`. No such code is expected after units D and G.
