# FrameFlow Phase 1 — M7 Editor Backend, Editor Model and Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the user open one source, edit its Vietnamese subtitles (text, timing, split, merge, delete, line breaks), style, masks, watermarks, crop/mirror/speed and audio mix in an unsaved, undoable draft. Each save is one atomic, revision-checked operation. Preview plays the source-time video with the generated voice track, JASSUB subtitles built by the renderer's own ASS serializer, and canvas/CSS overlays drawn in the correct coordinate spaces.

**Architecture:** The backend part (Python) is a pure command engine (`services/editor/commands.py`) plus a pure invalidation planner (`services/editor/invalidation.py`). Both are driven by one save service. That service runs M1's `cas_editor_revision` first inside a single `db.transaction()`, writes segments, the RenderSpec, optional localization_settings and invalidations, and returns the full editor state and the ID map. The read side builds `EditorState` and `PreviewManifest` from M1 repositories, and it builds draft ASS through M5's serializer. The frontend part (React/TS) keeps an immutable `EditorDraft` (committed base + command log + RenderSpec) inside a bounded, coalescing history. A zustand store owns load, save, conflict and stash. The preview stage maps the server-computed render geometry to nested CSS boxes: source layer (video + masks, cropped and mirrored), then output layer (JASSUB canvas, then watermarks). `AvSync` keeps the voice and stem audio elements slaved to the video clock.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, sqlite3, pytest; React, TypeScript, Vite, Zustand, Vitest, React Testing Library, `@testing-library/user-event`, JASSUB (pinned exact version), Tauri 2 asset protocol through M1's `requestMediaUrl`.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` (canonical; read in particular the "Segment" rules, "RenderSpec", "API contract → EditorDraft save", "Preview, media transport and events", "Geometry, timing and invalidation", "Contract amendments", "API route ownership", Tasks 10 and 11). Also read the M1 plan `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` → "Shared interfaces for later milestones", whose names are imported verbatim. `docs/frame-flow-phase-1-design.md` → "Editor" provides background.

**Milestone mapping:** full-plan Task 10 → M7 Tasks 7–9. Full-plan Task 11 → M7 Tasks 10–13. The canonical "API route ownership" items for M7 → M7 Tasks 1–6.

## Global Constraints

- Media positions and durations are integer milliseconds in **source time**. Output time = source time / speed, and speed is 0.5–2.0.
- Mask and crop rectangles are normalized to the orientation-correct **source display frame**, applied before crop/mirror. Watermark rectangles are normalized to the **output frame**. Both use a top-left origin, `(x, y, width, height)`, finite values, positive area and frame containment. Reject out-of-frame saved rectangles. Clamp pointer drags in the UI before saving.
- Filter order: orientation → source-space blur/solid masks → crop → horizontal mirror → scale/pad → Vietnamese ASS subtitles → output-space watermark → global speed. Watermarks and subtitles are never mirrored. A mask outside the crop is clipped away.
- One revision per source: `SourceVideo.editor_revision`. Every editor change goes through one atomic save. That save performs the CAS on the expected editor_revision **and** the active extraction ID, applies the segment commands, the RenderSpec and the optional localization_settings, writes invalidations, and increments editor_revision **once**. A mismatch returns 409 `REVISION_CONFLICT` with `details.current_revision`.
- PATCH keeps the segment ID. Split creates two new IDs, takes both source and translated text partitions explicitly, and tombstones the parent. The split time must be strictly inside the parent. Merge requires temporally adjacent, ordered, active IDs, creates a new ID and tombstones the parents. Delete tombstones. There are no per-segment mutation endpoints.
- Segments: `0 <= start_ms < end_ms <= duration`, with no overlap in the single dialogue track.
- Invalidation: a source-text change invalidates that segment's translation, voice and render. A translated-text/voice/model change invalidates voice and render. A timing change invalidates voice fitting/assembly and render, but raw TTS is reused. Style, blur, watermark, crop, mirror, speed, audio gain and music mode changes invalidate only preview and render. Create/split/merge/delete and source-text changes mark `context_stale` on the translations of segments within N=2 positions in **both the old and new ordering**. A localization_settings voice change invalidates raw TTS and voice. A translation profile or glossary change marks translations stale. A fitting change invalidates fitting.
- Undo/redo affects only the unsaved draft. While saving, every draft mutation (apply, undo, redo, drag, split/merge/delete and shortcuts) is locked; no edit may be accepted after the submitted snapshot until the response settles. A successful save resets history to the returned committed state. Enqueueing render, preview-render, voice or translate first saves a dirty draft, and a conflict blocks the enqueue.
- Preview: the video is the source-time master clock. Voice (and stems) follow it. Resync when drift exceeds **80 ms**. Rate changes apply to all elements with pitch preserved. "No voice track" is shown as visibly unavailable, never as silent success. JASSUB renders **the same ASS** the renderer burns in, with pinned fonts. The preview is an approximation, and a snapshot-backed preview render is the verification path.
- Media is accessed only through M1's `requestMediaUrl(projectId, artifactId)` (asset protocol, or the ticket-stream fallback). The token never appears in a URL.
- Route handlers are sync `def`, declare `responses=ERROR_RESPONSES`, and use `ProjectDep`. An ID from another project returns 404 `NOT_FOUND`.
- Wire payloads use the server's snake_case. TS types come only from `src/lib/api/schema.d.ts` (`components["schemas"][...]`), regenerated by `pnpm --filter desktop api:types`.

## Review Focus

1. **Unsaved draft lost on a conflict, a reload or a crash.** A dirty draft must survive a `REVISION_CONFLICT`, a page reload and an app restart. If restored against a newer server revision, it must come back flagged as conflicted and must never be applied silently. Pinned by `restores a persisted dirty draft after remount and flags it conflicted when the server revision moved` (Task 9).
2. **Dragging a mask on a mirrored, cropped stage.** The pointer moves right, so the mask must visually move right: in source space that is *left* when mirrored. The mask must also stay inside the source frame even when it is partly outside the crop. Pinned by `drag on a mirrored, cropped stage moves the mask in source space and clamps to the frame` (Task 10).
3. **Voice drifting after a rate change, buffering or a seek.** Voice must follow the video after `ratechange`, `waiting`→`playing` and `seeked`. It must correct a drift of 81 ms but leave one of 79 ms alone. Pinned by `resyncs voice after ratechange, buffering and seek; threshold is 80 ms` (Task 11).
4. **A timing edit that moves a segment past its neighbours.** No text changes, but the translation context changes for neighbours in both the old and new ordering. Pinned by `test_timing_move_marks_context_stale_in_old_and_new_ordering` (Task 3).
5. **Undo across a save boundary, and redo after a new edit.** Undo after a save must not bring back pre-save state. A new edit after an undo must clear redo. Pinned by `undo after save cannot resurrect pre-save state; a new edit clears redo` (Task 9).

---

## File Structure

Paths are relative to the repository root `/Users/buibatruong/Documents/Projects/frame-flow`.

**Engine (`engine/frameflow/`)**
- (No migration, domain model or repository: voice-track state is M4's `source_voice_tracks` (R8); job inputs are M3's `jobs.input_json` (R3).)
- `api/schemas/editor.py` — EditorDraft wire models: commands, save request/response, `EditorState`, `DependencyStatus`, `PreviewManifest`, `PreviewAss*`.
- `services/editor/__init__.py`
- `services/editor/commands.py` — pure application of segment commands to the active set.
- `services/editor/invalidation.py` — pure invalidation planning (context_stale, settings diff).
- `services/editor/state.py` — `load_editor_state`, `compute_dependencies`.
- `services/editor/save.py` — `save_editor_draft` (the one transaction).
- `services/editor/preview.py` — `build_preview_manifest`, `build_preview_ass`, `to_preview_geometry`.
- `api/routes/editor.py` — `GET/PUT /sources/{source_id}/editor`, `GET /sources/{source_id}/preview`, `POST /sources/{source_id}/preview/ass` (the module is M1's empty router).

**Desktop (`apps/desktop/`)**
- `package.json` — add `jassub` (exact version); `scripts/copy-jassub.mjs` copies the JASSUB worker/wasm into `public/jassub/` at `predev`/`prebuild`.
- `public/fonts/` — byte-identical copy of M5's `bundled_font_path(DEFAULT_FONT_FAMILY)` (verified by hash test).
- `src/features/editor/model.ts` — `EditorDraft` schema_version 1, immutable update functions, command log, save-request builder, draft (de)serialization/migration.
- `src/features/editor/history.ts` — bounded undo/redo with coalescing.
- `src/features/editor/project-persistence.ts` — load/save through `ApiLike`, conflict outcome, local draft stash.
- `src/features/editor/invalidation.ts` — segment and output stale markers.
- `src/features/editor/store.ts` — zustand editor store (load, apply, undo/redo, save, ensureSaved, conflict, events).
- `src/features/editor/actions.ts` — enqueue actions (re-translate, regenerate voice, preview-render) guarded by `ensureSaved`.
- `src/features/editor/preview/geometry.ts` — stage layout, coordinate mapping, rect clamping.
- `src/features/editor/preview/sync.ts` — `AvSync`.
- `src/features/editor/preview/useMediaUrl.ts` — media URL resolution, renewal and proxy fallback.
- `src/features/editor/preview/useDraftAss.ts` — debounced draft ASS fetch.
- `src/features/editor/preview/VideoCanvas.tsx` — stage, video, audio slaves, layer stack.
- `src/features/editor/preview/SubtitleLayer.tsx` — JASSUB wrapper (`SubtitleRenderer`).
- `src/features/editor/preview/OverlayLayer.tsx` — masks (source space) and watermarks (output space), drag/resize handles.
- `src/features/editor/SubtitleTimeline.tsx` — virtualized segment list.
- `src/features/editor/SubtitleInspector.tsx` — text/timing/split/merge/line break/voice/re-translate/style.
- `src/features/editor/OverlayInspector.tsx` — masks, watermarks, crop/aspect, mirror, speed.
- `src/features/editor/AudioInspector.tsx` — music mode, volumes, localization settings.
- `src/features/editor/ApproximationNotice.tsx` — approximation status and preview-render.
- `src/features/editor/EditorPage.tsx` — layout, shortcuts, focus order, wiring.

**Tests**
- `tests/engine/editor/conftest.py` — `make_segment`, `make_active_set`, `make_voice`.
- `tests/engine/editor/test_editor_fixtures.py`, `test_editor_commands.py`, `test_editor_invalidation.py`, `test_editor_state.py`, `test_editor_save.py`, `test_api_editor.py`, `test_preview.py`.
- `tests/fixtures/preview/geometry_cases.json` — golden geometry/point mappings shared by Python and TS.
- `tests/ui/features/editor/model.test.ts`, `history.test.ts`, `persistence.test.ts`, `store.test.ts`, `invalidation.test.ts`, `geometry.test.ts`, `sync.test.ts`, `VideoCanvas.test.tsx`, `SubtitleLayer.test.tsx`, `OverlayLayer.test.tsx`, `SubtitleTimeline.test.tsx`, `SubtitleInspector.test.tsx`, `OverlayInspector.test.tsx`, `AudioInspector.test.tsx`, `EditorPage.test.tsx`.

## Additions to shared contract

- **No migration** (R13). M7 adds no table or column. Voice-track state (`source_voice_tracks`, `VoiceTrackRef`, `record_voice_track`, `mark_voice_track_stale`, `get_voice_track`) belongs to M4 (R8). M7 only reads it and calls `mark_voice_track_stale` from the editor save.
- **Route (new)** `POST /sources/{source_id}/preview/ass` (M7, `api/routes/editor.py`). It is a pure computation with no DB writes and returns the renderer's ASS for draft segments and style. It exists so the JASSUB preview of an *unsaved* draft still uses M5's serializer.
- **Route placement**: `GET /sources/{source_id}/preview` lives in `api/routes/editor.py`. M1's ownership table put it in `render.py`, but the canonical ownership assigns it to M7.
- **OpenAPI schemas** (through FastAPI response/request models): `SegmentCommand` (discriminated on `op`: `CreateCommand`, `PatchCommand`, `SplitCommand`, `MergeCommand`, `DeleteCommand`), `EditorSaveRequest`, `EditorSaveResponse`, `EditorState`, `EditorSegment`, `DependencyStatus`, `PreviewManifest`, `PreviewGeometry`, `PreviewAssRequest`, `PreviewAssResponse`.
- No new `ErrorCode`. Semantic validation uses `ValidationFailed` with these field-error keys: `commands[<i>].<field>`, `segments[<id or draft id>].<field>`, `render_spec.<path>`, `localization_settings.<path>`.

## Consumed interfaces from other milestones

Owners are authoritative (cross-milestone reconciliation R3, R8, R9, R11, R16). M7 imports these names exactly as their owners define them. If an owner's final module path differs from the one shown, change only the import line.

```python
# M3 — frameflow/db/repositories/job_inputs.py   (R3)
def get_job_input(conn: sqlite3.Connection, job_id: str) -> dict[str, object] | None
    # render / preview_render jobs: {"snapshot_id": str | None, "purpose": "final" | "preview"}
    # a chain preview job has snapshot_id None until it runs

# M4 — voice-track state (R8); repository module as named in the M4 plan (expected frameflow/db/repositories/voice_tracks.py)
class VoiceTrackRef: source_video_id: str; artifact_id: str; stale: bool; updated_at: str
def record_voice_track(tx: Transaction, source_video_id: str, artifact_id: str) -> VoiceTrackRef   # M7 tests use it to arrange state
def mark_voice_track_stale(tx: Transaction, source_video_id: str) -> None                          # called by the editor save
def get_voice_track(conn: sqlite3.Connection, source_video_id: str) -> VoiceTrackRef | None

# M4 — translation context (R9)
from frameflow.media.localization.translation import CONTEXT_WINDOW_N          # == 2
from frameflow.media.localization.context import SegmentKey, compute_context_stale_ids
@dataclass(frozen=True)
class SegmentKey: id: str; source_text: str
def compute_context_stale_ids(before: Sequence[SegmentKey], after: Sequence[SegmentKey], *, n: int = CONTEXT_WINDOW_N) -> set[str]
    # changed = absent from the other side or text differs; returns ids within n positions of every changed
    # position in before and in after, present in after, not themselves changed

# M5 — re-exported from frameflow.media.render (R11; defined in subtitles.py / geometry.py / fonts.py)
def serialize_ass(segments: Sequence[SnapshotSegment], style: SubtitleStyle, *, play_res: tuple[int, int],
                  font_family: str | None = None) -> str
    # source-time events (burned before the speed step); font name = font_family or style.font_family or DEFAULT_FONT_FAMILY
@dataclass(frozen=True)
class RenderGeometry:
    source_width: int; source_height: int
    crop_x: int; crop_y: int; crop_width: int; crop_height: int              # source px, rounded outward, even w/h
    output_width: int; output_height: int
    content_x: int; content_y: int; content_width: int; content_height: int  # scaled crop inside the padded output
def resolve_render_geometry(source_width: int, source_height: int, transform: Transform, *, preview: bool = False) -> RenderGeometry
@dataclass(frozen=True)
class BundledFont: family: str; file_name: str; sha256: str
BUNDLED_FONTS: Mapping[str, BundledFont]          # keyed by family; contains "Noto Sans"
DEFAULT_FONT_FAMILY = "Noto Sans"
def bundled_font_path(family: str) -> Path        # KeyError for an unknown family
# M5 — frameflow/services/render.py
class RenderJobInput: snapshot_id: str | None; purpose: Literal["final", "preview"]
def get_render_job_input(conn: sqlite3.Connection, job_id: str) -> RenderJobInput | None   # parses M3 get_job_input; None for non-render jobs
# M1 — SnapshotSegment (domain/render.py), unchanged
```

Font-family rule for ASS: M5's materialize step calls `serialize_ass(..., play_res=(geometry.output_width, geometry.output_height))` **without** `font_family`, so the font name is `style.font_family or DEFAULT_FONT_FAMILY`. M7 calls it the same way, omitting `font_family`. Preview always uses `preview=False` geometry, because the editor previews the final output frame.

```ts
// M4 (R16) — POST /sources/{id}/translate  body TranslateRequest {expected_editor_revision, segment_ids?: string[] | null,
//             scope?: "stale" | null, acknowledge_possible_charge?: false}  -> 202 LocalizationJobCreated {job_id, segment_ids}
// M4 (R16) — POST /sources/{id}/voice      body VoiceRequest {expected_editor_revision, segment_ids: string[],
//             acknowledge_possible_charge?: false}                        -> 202 LocalizationJobCreated {job_id, segment_ids}
// M5 (R16) — POST /sources/{id}/preview-render body RenderEnqueueRequest {expected_editor_revision, voice_artifact_ids?: null}
//                                                                         -> 202 RenderEnqueueResponse {snapshot_id, job_id, job_revision}
// M2 — POST /projects/{project_id}/assets  multipart fields kind="watermark" and file         -> Artifact
// M6 — event bus handed to EditorPage: { subscribe(cb: (e: JobEvent) => void): () => void }
```

TS types for these bodies come from the generated schema (`Schemas["TranslateRequest"]`, `Schemas["VoiceRequest"]`, `Schemas["LocalizationJobCreated"]`, `Schemas["RenderEnqueueRequest"]`, `Schemas["RenderEnqueueResponse"]`), never from hand-written interfaces.

---

## Task 1: Editor test fixtures

**Files:**
- Create: `tests/engine/editor/__init__.py`, `tests/engine/editor/conftest.py`
- Test: `tests/engine/editor/test_editor_fixtures.py`

No migration, model or repository (R8, R13): voice-track state is M4's. These fixtures are the shared base for Tasks 2–6.

**Interfaces:**
- Consumes: `Database`, `Transaction`, `make_artifact`, `make_source_video`, `make_job`, `insert_extraction`, `insert_segments`, `cas_editor_revision`, `set_active_extraction`, `insert_voice_artifact`, `insert_render_snapshot` (M1); `set_job_input` (M3); `record_voice_track` (M4); `get_render_job_input` (M5).
- Produces (in `tests/engine/editor/conftest.py`):
  - `make_segment(**overrides) -> Segment`: a pure model with a valid `content_hash`. Defaults: `translation_status="complete"`, `review_status="untouched"`.
  - `make_active_set(texts: Sequence[str] = ("A","B","C","D","E","F","G"), *, slot_ms: int = 1000, gap_ms: int = 0, duration_ms: int = 60000, batch: Batch | None = None) -> ActiveSet`. `ActiveSet(source: SourceVideo, extraction_id: str, segments: list[Segment])`. Segment *i* spans `[i*(slot+gap), i*(slot+gap)+slot)` with `translated_text=f"vi-{text}"` and status `complete`. The source is 1920×1080 with `editor_revision == 1`.
  - `make_voice(segment: Segment, *, status: str = "ready") -> VoiceArtifact`: registers raw and fitted Artifacts with current M4 raw_key/fit_key and provider/settings fixtures; a ready fixture must satisfy `check_voice_dependencies`.
  - `make_voice_track(source: SourceVideo) -> Artifact`: registers an Artifact of kind `voice_track` and calls M4's `record_voice_track`.
  - `completed_render_job(source: SourceVideo, *, kind: Literal["render", "preview_render"]) -> Job`: inserts a snapshot at the current editor_revision, creates the job with `make_job(kind=..., state="completed", source_video_id=...)`, and stores `set_job_input(tx, job.id, {"snapshot_id": snap.id, "purpose": "final" if kind == "render" else "preview"})` (R3).

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/editor/test_editor_fixtures.py
def test_make_active_set_builds_an_active_revision_1_set(app_db, make_active_set):
    s = make_active_set(gap_ms=200)
    src = get_source_video(app_db.connection(), s.source.id)
    assert src.editor_revision == 1 and src.active_extraction_id == s.extraction_id
    assert [(x.start_ms, x.end_ms) for x in s.segments[:2]] == [(0, 1000), (1200, 2200)]
    assert list_active_segments(app_db.connection(), s.extraction_id) == s.segments

def test_completed_render_job_links_snapshot_through_job_input(app_db, make_active_set, completed_render_job):
    s = make_active_set(); job = completed_render_job(s.source, kind="preview_render")
    inp = get_render_job_input(app_db.connection(), job.id)
    assert inp.purpose == "preview" and get_render_snapshot(app_db.connection(), inp.snapshot_id).body.editor_revision == 1
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_editor_fixtures.py -v`
Expected: FAIL — fixture `make_active_set` not found.

- [ ] **Step 3: Implement** the conftest fixtures. `make_active_set` builds its data through M1 repositories only: `insert_extraction` with status `complete` and an artifact from `make_artifact(kind="extraction", ...)`, then `insert_segments`, then `cas_editor_revision` + `set_active_extraction`. Finally it resets `editor_revision` to 1 with a raw UPDATE in the fixture, so tests start from revision 1.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor/test_editor_fixtures.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add tests/engine/editor
git commit -m "test(engine): add editor fixtures (active sets, voice, render job inputs)"
```

---

## Task 2: EditorDraft wire schemas and pure command application

**Files:**
- Create: `engine/frameflow/api/schemas/editor.py` (command and request models only; response models in Task 4), `engine/frameflow/services/editor/__init__.py`, `engine/frameflow/services/editor/commands.py`
- Test: `tests/engine/editor/test_editor_commands.py`

**Interfaces:**
- Consumes: `ApiModel`, `Segment`, `segment_content_hash`, `validate_active_segments`, `ValidationFailed`, `new_id`, `ReviewStatusField`, `RenderSpecValue`, `LocalizationSettings`, `Ms`, `UUIDStr`.
- Produces:

```python
# api/schemas/editor.py
DraftId = Annotated[str, StringConstraints(pattern=r"^draft:[A-Za-z0-9_-]{1,64}$")]
SegmentRef = Annotated[str, StringConstraints(pattern=r"^(draft:[A-Za-z0-9_-]{1,64}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")]
SegmentText = Annotated[str, StringConstraints(max_length=2000)]
class TextPart(ApiModel): draft_id: DraftId; source_text: SegmentText; translated_text: SegmentText | None
class CreateCommand(ApiModel): op: Literal["create"]; draft_id: DraftId; start_ms: Ms; end_ms: Ms; source_text: SegmentText; translated_text: SegmentText | None = None; voice_enabled: bool = True
class PatchCommand(ApiModel):
    op: Literal["patch"]; id: SegmentRef
    start_ms: Ms | None = None; end_ms: Ms | None = None; source_text: SegmentText | None = None
    translated_text: SegmentText | None = None; voice_enabled: bool | None = None; review_status: ReviewStatusField | None = None
    # only model_fields_set is applied; explicit null is allowed only for translated_text
class SplitCommand(ApiModel): op: Literal["split"]; id: SegmentRef; at_ms: Ms; left: TextPart; right: TextPart
class MergeCommand(ApiModel): op: Literal["merge"]; ids: Annotated[list[SegmentRef], Field(min_length=2)]; draft_id: DraftId; source_text: SegmentText; translated_text: SegmentText | None
class DeleteCommand(ApiModel): op: Literal["delete"]; id: SegmentRef
SegmentCommand = Annotated[CreateCommand | PatchCommand | SplitCommand | MergeCommand | DeleteCommand, Field(discriminator="op")]
class EditorSaveRequest(ApiModel):
    expected_editor_revision: Annotated[int, Field(ge=1)]
    expected_active_extraction_id: UUIDStr | None
    commands: Annotated[list[SegmentCommand], Field(max_length=5000)] = []
    render_spec: RenderSpecValue
    localization_settings: LocalizationSettings | None = None     # None/omitted = unchanged

# services/editor/commands.py
@dataclass(frozen=True)
class CommandResult:
    segments: list[Segment]          # final active set, sorted by start_ms, ordinals 0..n-1
    created: list[Segment]           # new rows that survive the save
    updated: list[Segment]           # pre-existing rows whose fields or ordinal changed
    tombstoned_ids: list[str]        # pre-existing ids removed by delete/split/merge
    id_map: dict[str, str]           # surviving draft_id -> new UUID
    source_text_changed: frozenset[str]       # pre-existing ids
    translated_text_changed: frozenset[str]
    timing_changed: frozenset[str]
    voice_enabled_changed: frozenset[str]
    review_status_changed: bool
def apply_segment_commands(active: Sequence[Segment], commands: Sequence[SegmentCommand], *, extraction_id: str,
                           source_video_id: str, duration_ms: int | None, now_iso: str,
                           id_factory: Callable[[], str] = new_id) -> CommandResult      # ValidationFailed
```

Rules the tests pin (the implementer writes the body):
- Commands apply in order to an in-memory working set of the active segments. A command may reference a durable ID or a `draft_id` created by an *earlier* command in the same list. An unknown, removed or already-consumed reference → `commands[i].id` (`ids` for merge).
- A duplicate `draft_id` across commands → `commands[i].draft_id`.
- Patch: explicit `null` for `start_ms`, `end_ms`, `source_text` or `voice_enabled` → `commands[i].<field>`. A text or timing change sets `review_status="edited"` unless the patch sets `review_status`. A source-text change sets `translation_status="stale"` unless the same patch sets `translated_text`. A non-null `translated_text` sets `"complete"`, and `null` sets `"pending"`.
- Split: `start_ms < at_ms < end_ms`, else `commands[i].at_ms`. The children get `[start, at)` and `[at, end)`, inherit `voice_enabled`, and take their text from `left`/`right`. Each child gets `translation_status="complete"` if its translated text is non-null, else `"pending"`, and `review_status="edited"`.
- Merge: the IDs must be in ascending working order and consecutive (no other active segment between them), else `commands[i].ids`. The result spans the first start to the last end, uses the given texts, sets `voice_enabled = any(parents)`, applies the status rule above, and gets `review_status="edited"`.
- Create: a new segment with `review_status="edited"` and the status rule above.
- At the end: sort by `start_ms`, renumber ordinals, recompute `content_hash` with `segment_content_hash`, and build every new/changed row through `Segment.model_validate({...})` (never `model_copy`, which skips validators). Run `validate_active_segments(sorted, duration_ms)` and re-key its `segments[<index>]` errors to `segments[<id>]`, using the draft ID for new rows.
- Collect **all** command errors into one `ValidationFailed`, and do not stop at the first one.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/editor/test_editor_commands.py
def ids(n): it = iter([f"00000000-0000-4000-8000-{i:012d}" for i in range(1, n + 1)]); return lambda: next(it)
def run(active, cmds, duration_ms=60000, n=10):
    return apply_segment_commands(active, [TypeAdapter(SegmentCommand).validate_python(c) for c in cmds],
                                  extraction_id=active[0].extraction_id, source_video_id=active[0].source_video_id,
                                  duration_ms=duration_ms, now_iso="2026-12-11T08:00:00.000Z", id_factory=ids(n))

def test_patch_preserves_identity_and_recomputes_hash(seven):
    r = run(seven, [{"op": "patch", "id": seven[1].id, "translated_text": "mới"}])
    b = next(s for s in r.segments if s.id == seven[1].id)
    assert b.translated_text == "mới" and b.translation_status == "complete" and b.review_status == "edited"
    assert b.content_hash == segment_content_hash(b.source_text, "mới", b.start_ms, b.end_ms, b.voice_enabled)
    assert r.translated_text_changed == {seven[1].id} and r.tombstoned_ids == []

def test_approve_patch_sets_review_status_only(seven):
    # M5 blocks render while a voice-enabled segment is needs_review (e.g. after M4's shortened re-translation)
    s0 = seven[0].model_copy(update={"review_status": "needs_review"})          # review_status is not in content_hash
    r = run([s0, *seven[1:]], [{"op": "patch", "id": s0.id, "review_status": "approved"}])
    a = r.segments[0]
    assert a.review_status == "approved" and a.translation_status == s0.translation_status and a.content_hash == s0.content_hash
    assert r.review_status_changed and r.translated_text_changed == r.source_text_changed == r.timing_changed == frozenset()

def test_source_text_patch_marks_own_translation_stale(seven):
    r = run(seven, [{"op": "patch", "id": seven[2].id, "source_text": "改"}])
    assert next(s for s in r.segments if s.id == seven[2].id).translation_status == "stale"

def test_split_creates_two_new_ids_tombstones_parent_and_takes_text_parts(seven):
    p = seven[0]  # 0..1000
    r = run(seven, [{"op": "split", "id": p.id, "at_ms": 400,
                     "left": {"draft_id": "draft:l", "source_text": "前", "translated_text": "trước"},
                     "right": {"draft_id": "draft:r", "source_text": "后", "translated_text": None}}])
    l, rt = r.segments[0], r.segments[1]
    assert (l.start_ms, l.end_ms, rt.start_ms, rt.end_ms) == (0, 400, 400, 1000)
    assert {l.id, rt.id}.isdisjoint({p.id}) and r.tombstoned_ids == [p.id]
    assert r.id_map == {"draft:l": l.id, "draft:r": rt.id}
    assert (l.translation_status, rt.translation_status) == ("complete", "pending")

@pytest.mark.parametrize("at", [0, 1000, 1500])
def test_split_time_must_be_strictly_inside(seven, at):
    with pytest.raises(ValidationFailed) as e:
        run(seven, [{"op": "split", "id": seven[0].id, "at_ms": at,
                     "left": {"draft_id": "draft:l", "source_text": "a", "translated_text": None},
                     "right": {"draft_id": "draft:r", "source_text": "b", "translated_text": None}}])
    assert "commands[0].at_ms" in e.value.field_errors

def test_merge_requires_adjacent_ordered_ids(seven):
    bad = [[seven[0].id, seven[2].id], [seven[1].id, seven[0].id]]
    for i, pair in enumerate(bad):
        with pytest.raises(ValidationFailed) as e:
            run(seven, [{"op": "merge", "ids": pair, "draft_id": "draft:m", "source_text": "x", "translated_text": None}])
        assert "commands[0].ids" in e.value.field_errors

def test_merge_creates_new_id_spanning_parents(seven_with_gaps):  # slots 1000, gaps 200
    a, b = seven_with_gaps[0], seven_with_gaps[1]
    r = run(seven_with_gaps, [{"op": "merge", "ids": [a.id, b.id], "draft_id": "draft:m", "source_text": "AB", "translated_text": "ab"}])
    m = r.segments[0]
    assert (m.start_ms, m.end_ms) == (a.start_ms, b.end_ms) and m.id == r.id_map["draft:m"]
    assert set(r.tombstoned_ids) == {a.id, b.id} and len(r.segments) == 6

def test_delete_tombstones_and_renumbers(seven):
    r = run(seven, [{"op": "delete", "id": seven[3].id}])
    assert r.tombstoned_ids == [seven[3].id] and [s.ordinal for s in r.segments] == list(range(6))

def test_commands_may_reference_draft_ids_created_earlier(seven_with_gaps):
    g = seven_with_gaps  # gap 200 ms after each slot
    r = run(g, [
        {"op": "create", "draft_id": "draft:n", "start_ms": g[0].end_ms + 50, "end_ms": g[0].end_ms + 150, "source_text": "新"},
        {"op": "patch", "id": "draft:n", "translated_text": "mới"},
        {"op": "split", "id": "draft:n", "at_ms": g[0].end_ms + 100,
         "left": {"draft_id": "draft:n1", "source_text": "新", "translated_text": "m"},
         "right": {"draft_id": "draft:n2", "source_text": "", "translated_text": "ới"}},
    ])
    assert set(r.id_map) == {"draft:n1", "draft:n2"} and len(r.created) == 2   # draft:n was consumed by the split

def test_unknown_and_consumed_refs_collect_all_errors(seven):
    with pytest.raises(ValidationFailed) as e:
        run(seven, [{"op": "delete", "id": seven[0].id},
                    {"op": "patch", "id": seven[0].id, "source_text": "x"},
                    {"op": "delete", "id": "draft:nope"}])
    assert {"commands[1].id", "commands[2].id"} <= set(e.value.field_errors)

def test_overlap_and_duration_rejected_with_segment_keys(seven):
    with pytest.raises(ValidationFailed) as e:
        run(seven, [{"op": "patch", "id": seven[1].id, "start_ms": 900},
                    {"op": "patch", "id": seven[6].id, "end_ms": 9000}], duration_ms=7000)
    assert f"segments[{seven[1].id}].start_ms" in e.value.field_errors
    assert f"segments[{seven[6].id}].end_ms" in e.value.field_errors

def test_patch_rejects_explicit_null_for_required_fields(seven):
    with pytest.raises(ValidationFailed) as e:
        run(seven, [{"op": "patch", "id": seven[0].id, "source_text": None}])
    assert "commands[0].source_text" in e.value.field_errors

def test_create_then_delete_leaves_no_trace(seven_with_gaps):
    g = seven_with_gaps
    r = run(g, [{"op": "create", "draft_id": "draft:t", "start_ms": g[0].end_ms + 10, "end_ms": g[0].end_ms + 20, "source_text": "x"},
                {"op": "delete", "id": "draft:t"}])
    assert r.created == [] and r.id_map == {} and r.tombstoned_ids == []
```

(`seven` and `seven_with_gaps` are local fixtures that build seven pure segments A–G with `make_segment` and `gap_ms` 0 / 200.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_editor_commands.py -v`
Expected: FAIL — import error for `frameflow.services.editor.commands`.

- [ ] **Step 3: Implement** the schemas and `apply_segment_commands(...)` following the rules above.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor/test_editor_commands.py -v && uv run mypy`
Expected: all passed; mypy `Success`.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/api/schemas/editor.py engine/frameflow/services/editor tests/engine/editor/test_editor_commands.py
git commit -m "feat(engine): add EditorDraft command schemas and pure segment command engine"
```

---

## Task 3: Pure invalidation planning

**Files:**
- Create: `engine/frameflow/services/editor/invalidation.py`
- Test: `tests/engine/editor/test_editor_invalidation.py`

**Interfaces:**
- Consumes: `CommandResult` (Task 2), `Segment`, `LocalizationSettings`, `TranslationStatus`; M4 `CONTEXT_WINDOW_N`, `SegmentKey`, `compute_context_stale_ids` (R9). M7 defines no context-radius constant of its own.
- Produces:

```python
@dataclass(frozen=True)
class InvalidationPlan:
    translation_status: dict[str, TranslationStatus]   # final status overrides for surviving segments
    stale_voice_segment_ids: frozenset[str]            # their ready VoiceArtifacts become stale
    voice_track_stale: bool
def moved_segment_ids(old: Sequence[Segment], result: CommandResult) -> frozenset[str]
def plan_invalidations(old: Sequence[Segment], result: CommandResult, *,
                       old_settings: LocalizationSettings | None, new_settings: LocalizationSettings | None) -> InvalidationPlan
```

M4's `compute_context_stale_ids` treats an ID as changed only when it is absent or its text differs. A timing patch that moves a segment past its neighbours changes no text, but it does change the context in both orderings. M7 therefore wraps the call. The tests do not determine this algorithm alone:

```
moved = moved_segment_ids(old, result)
    # common = ids in both old and result.segments; moved = {id in result.timing_changed
    #   whose index in common-by-old-order != its index in common-by-new-order}
key(s, side) = SegmentKey(s.id + "#moved:" + side if s.id in moved else s.id, s.source_text)
    # side-distinct IDs make each moved segment absent from the opposite side
before = [key(s, "before") for s in old]; after = [key(s, "after") for s in result.segments]
candidates = compute_context_stale_ids(before, after, n=CONTEXT_WINDOW_N)        # ids from `after`
candidates |= moved                                                              # a moved segment's own context changed
for id in candidates (strip side-specific "#moved:after"): if pre-existing, not in source_text_changed, and status == complete -> context_stale
if new_settings is given and != old_settings:
    if translation_profile changed: every surviving segment with status in {complete, context_stale} -> stale
    if voice changed: stale_voice += all surviving ids; voice_track_stale = True
    if fitting changed: voice_track_stale = True
stale_voice += source_text_changed | translated_text_changed
voice_track_stale |= any(created, tombstoned, timing_changed, voice_enabled_changed, stale_voice)
```

- [ ] **Step 1: Write the failing tests**

```python
def ctx_stale(plan): return {i for i, s in plan.translation_status.items() if s == "context_stale"}
def by_text(segs): return {s.source_text: s.id for s in segs}

def test_source_text_patch_marks_neighbors_within_two_context_stale(seven):
    t = by_text(seven)
    r = run(seven, [{"op": "patch", "id": t["D"], "source_text": "D2"}])
    p = plan_invalidations(seven, r, old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"], t["E"], t["F"]}
    assert t["D"] not in ctx_stale(p)          # D itself is stale (set by the command engine), not context_stale
    assert p.stale_voice_segment_ids == {t["D"]} and p.voice_track_stale

def test_delete_marks_context_stale_in_both_orderings(seven):
    t = by_text(seven)
    p = plan_invalidations(seven, run(seven, [{"op": "delete", "id": t["D"]}]), old_settings=None, new_settings=None)
    assert ctx_stale(p) == {t["B"], t["C"], t["E"], t["F"]}

def test_merge_and_split_mark_context_stale(seven):
    t = by_text(seven)
    r = run(seven, [{"op": "merge", "ids": [t["C"], t["D"]], "draft_id": "draft:m", "source_text": "CD", "translated_text": None}])
    assert ctx_stale(plan_invalidations(seven, r, old_settings=None, new_settings=None)) == {t["A"], t["B"], t["E"], t["F"]}

def test_timing_move_marks_context_stale_in_old_and_new_ordering(seven_with_gaps_for_move):
    # A..G at 0,2000,...,12000 (slot 1000, gap 1000); move B into the gap after F (11000..11500)
    s = seven_with_gaps_for_move; t = by_text(s)
    r = run(s, [{"op": "patch", "id": t["B"], "start_ms": 11000, "end_ms": 11500}])
    p = plan_invalidations(s, r, old_settings=None, new_settings=None)
    # old order A B C D E F G: B's old neighbours A,C,D; new order A C D E F B G: B's new neighbours E,F,G
    assert ctx_stale(p) == {t["A"], t["B"], t["C"], t["D"], t["E"], t["F"], t["G"]}
    assert p.stale_voice_segment_ids == frozenset() and p.voice_track_stale   # raw TTS reused, fitting/assembly stale

def test_moved_segment_ids_flags_only_timing_patched_reorders(seven_with_gaps_for_move):
    s = seven_with_gaps_for_move; t = by_text(s)
    assert moved_segment_ids(s, run(s, [{"op": "patch", "id": t["B"], "start_ms": 11000, "end_ms": 11500}])) == {t["B"]}
    assert moved_segment_ids(s, run(s, [{"op": "patch", "id": t["B"], "end_ms": 2500}])) == frozenset()   # no reorder
    assert moved_segment_ids(s, run(s, [{"op": "delete", "id": t["C"]}])) == frozenset()

def test_only_complete_translations_become_context_stale(seven_mixed_status): ...  # pending/failed/stale neighbours keep their status

def test_translated_text_patch_stales_voice_not_neighbors(seven):
    t = by_text(seven)
    p = plan_invalidations(seven, run(seven, [{"op": "patch", "id": t["C"], "translated_text": "x"}]), old_settings=None, new_settings=None)
    assert ctx_stale(p) == set() and p.stale_voice_segment_ids == {t["C"]}

def test_voice_enabled_toggle_stales_track_only(seven):
    p = plan_invalidations(seven, run(seven, [{"op": "patch", "id": seven[0].id, "voice_enabled": False}]), old_settings=None, new_settings=None)
    assert p.stale_voice_segment_ids == frozenset() and p.voice_track_stale and p.translation_status == {}

def test_localization_settings_diff(seven, localization):
    voice = localization.model_copy(update={"voice": localization.voice.model_copy(update={"voice_id": "other"})})
    prof = localization.model_copy(update={"translation_profile": localization.translation_profile.model_copy(update={"glossary": {"猫": "mèo"}})})
    fit = localization.model_copy(update={"fitting": localization.fitting.model_copy(update={"max_speed": 1.1})})
    none = run(seven, [])
    pv = plan_invalidations(seven, none, old_settings=localization, new_settings=voice)
    assert pv.stale_voice_segment_ids == {s.id for s in seven} and pv.voice_track_stale and pv.translation_status == {}
    pp = plan_invalidations(seven, none, old_settings=localization, new_settings=prof)
    assert set(pp.translation_status.values()) == {"stale"} and len(pp.translation_status) == 7 and not pp.voice_track_stale
    pf = plan_invalidations(seven, none, old_settings=localization, new_settings=fit)
    assert pf.voice_track_stale and pf.stale_voice_segment_ids == frozenset() and pf.translation_status == {}

def test_approve_plans_no_invalidation(seven):
    s0 = seven[0].model_copy(update={"review_status": "needs_review"}); old = [s0, *seven[1:]]
    r = run(old, [{"op": "patch", "id": s0.id, "review_status": "approved"}])
    assert plan_invalidations(old, r, old_settings=None, new_settings=None) == InvalidationPlan(
        translation_status={}, stale_voice_segment_ids=frozenset(), voice_track_stale=False)

def test_no_change_plans_nothing(seven, localization):
    p = plan_invalidations(seven, run(seven, []), old_settings=localization, new_settings=localization)
    assert p == InvalidationPlan(translation_status={}, stale_voice_segment_ids=frozenset(), voice_track_stale=False)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_editor_invalidation.py -v`
Expected: FAIL — import error.

- [ ] **Step 3: Implement** `moved_segment_ids` and `plan_invalidations` per the algorithm, importing M4's `compute_context_stale_ids` and `CONTEXT_WINDOW_N`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor/test_editor_invalidation.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services/editor/invalidation.py tests/engine/editor/test_editor_invalidation.py
git commit -m "feat(engine): plan translation/voice invalidations for editor saves"
```

---

## Task 4: Editor state, dependency status and GET /sources/{source_id}/editor

**Files:**
- Create: `engine/frameflow/services/editor/state.py`
- Modify: `engine/frameflow/api/schemas/editor.py` (response models), `engine/frameflow/api/routes/editor.py`
- Test: `tests/engine/editor/test_editor_state.py`, `tests/engine/editor/test_api_editor.py` (GET part)

**Interfaces:**
- Consumes: `get_source_video_for_project`, `get_extraction`, `list_active_segments`, `get_render_spec`, `default_render_spec_value`, `list_voice_artifacts`, `get_artifact`, `list_artifacts`, `list_jobs`, `get_render_snapshot`, M5 `get_render_job_input` (R3, wraps M3's `get_job_input`), M4 `get_voice_track` and `check_voice_dependencies` (R8), `ProjectDep`, `DbDep`, `ERROR_RESPONSES`.
- Produces:

```python
class SegmentVoiceState(ApiModel):
    state: Literal["ready", "stale", "failed", "missing", "disabled"]
    voice_artifact_id: str | None; artifact_id: str | None; duration_ms: int | None
class EditorSegment(ApiModel):
    id: str; ordinal: int; start_ms: int; end_ms: int; source_text: str; translated_text: str | None
    source_confidence: float | None; translation_status: TranslationStatusField; review_status: ReviewStatusField
    voice_enabled: bool; content_hash: str; voice: SegmentVoiceState
class VoiceTrackState(ApiModel): artifact_id: str | None; state: Literal["current", "stale", "missing"]
class OutputState(ApiModel):
    state: Literal["none", "current", "stale"]; job_id: str | None; job_state: JobStateField | None
    snapshot_id: str | None; editor_revision: int | None; artifact_id: str | None
class DependencyStatus(ApiModel):
    media: Literal["ready", "missing"]
    translation_pending: list[str]; translation_stale: list[str]; translation_context_stale: list[str]; translation_failed: list[str]
    voice_missing: list[str]; voice_stale: list[str]; voice_failed: list[str]; needs_review: list[str]
    voice_track: VoiceTrackState
    separation: Literal["not_needed", "ready", "missing"]
    render: OutputState; preview_render: OutputState
class ExtractionSummary(ApiModel): id: str; mode: ExtractionModeField; status: ExtractionStatusField
class AssetRef(ApiModel): artifact_id: str; kind: Literal["watermark", "font"]; sha256: str; size_bytes: int; file_name: str; created_at: str
class EditorState(ApiModel):
    source_id: str; project_id: str; editor_revision: int; active_extraction_id: str | None
    extraction: ExtractionSummary | None; duration_ms: int | None; width: int | None; height: int | None; frame_rate: float | None
    segments: list[EditorSegment]; render_spec: RenderSpecValue; render_spec_revision: int | None
    localization_settings: LocalizationSettings | None; dependencies: DependencyStatus; assets: list[AssetRef]
class EditorSaveResponse(ApiModel): state: EditorState; id_map: dict[str, str]

def compute_dependencies(conn: Connection, *, project: Project, source: SourceVideo, segments: Sequence[Segment],
                         render_spec: RenderSpecValue) -> DependencyStatus
def load_editor_state(conn: Connection, *, project: Project, source_id: str) -> EditorState          # NotFound
# route: GET /sources/{source_id}/editor -> EditorState
```

Derivation rules (pinned by tests):
- Obtain M4 `check_voice_dependencies(conn, source_id)` once. Per-segment voice: disabled → `disabled`; a segment in `report.voice_artifacts` → `ready` using exactly that current fitted VoiceArtifact and its ready Artifact. In `overflow_segment_ids` → `failed`. In `missing_segment_ids` with obsolete voice rows → `stale`, otherwise → `missing`. Never infer readiness from timestamp/status alone: raw_key, fit_key and Artifact readiness are M4's authority. Stale/failed previews must not expose an obsolete artifact as current.
- `voice_track`: `report.voice_track` present → `current` and expose its artifact ID. Otherwise an existing track row → `stale` with `artifact_id=None`; no row → `missing`. Do not bypass M4's track configuration hash and Artifact readiness checks.
- `media`: `ready` if a `ready` Artifact of kind `source` or `proxy` exists for the source.
- `separation`: if `music_mode == "original"` → `not_needed`. Otherwise `ready` iff both `separation_artifact_ids` artifacts exist with status `ready`.
- `render`/`preview_render`: take the newest job of kind `render`/`preview_render` for the source. If there is none, or it is not `completed`, the state is `none` (but `job_id`/`job_state` are still reported). Otherwise read `get_render_job_input(conn, job.id)` (R3: `RenderJobInput(snapshot_id, purpose)`) and load `get_render_snapshot(conn, snapshot_id)`. `input_snapshot_hash` is never used for this. A missing input or a `snapshot_id` of `None` gives state `none`. The state is `current` if `snapshot.body.editor_revision == source.editor_revision`, else `stale`. `artifact_id` = `job.output_artifact_id`.
- `needs_review` = active segments with `review_status == "needs_review"`.
- With no RenderSpec row, use `default_render_spec_value()` and `render_spec_revision=None`.
- `assets` = the project's `ready` watermark and font artifacts. `file_name` is the basename of `path`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/editor/test_editor_state.py
def test_state_lists_active_segments_with_hashes_and_voice(app_db, project, make_active_set, make_voice):
    s = make_active_set(texts=("A", "B", "C"))
    make_voice(s.segments[0]); make_voice(s.segments[1], status="stale") # fixture config/keys match current localization settings
    st = load_editor_state(app_db.connection(), project=project, source_id=s.source.id)
    assert [x.content_hash for x in st.segments] == [x.content_hash for x in s.segments]
    assert [x.voice.state for x in st.segments] == ["ready", "stale", "missing"]
    assert st.dependencies.voice_missing == [s.segments[2].id] and st.dependencies.voice_stale == [s.segments[1].id]
    assert st.editor_revision == 1 and st.dependencies.voice_track.state == "missing"

def test_render_state_current_then_stale_after_revision_moves(app_db, project, make_active_set, completed_render_job):
    s = make_active_set()
    job = completed_render_job(s.source, kind="render")          # snapshot at editor_revision 1, linked via jobs.input_json
    assert load_editor_state(app_db.connection(), project=project, source_id=s.source.id).dependencies.render.state == "current"
    with app_db.transaction() as tx:
        bump_editor_revision(tx, s.source.id)
    d = load_editor_state(app_db.connection(), project=project, source_id=s.source.id).dependencies
    assert d.render.state == "stale" and d.render.job_id == job.id and d.preview_render.state == "none"

def test_timing_or_fitting_change_cannot_report_obsolete_fitted_voice_ready(...): ...
    # old ready VoiceArtifact remains, but raw/fit keys no longer match -> stale, track artifact_id None
def test_voice_track_wrong_config_hash_or_nonready_artifact_is_not_current(...): ...
def test_chain_preview_job_without_snapshot_is_none(app_db, project, make_active_set, make_job): ...
    # completed preview_render job whose job input is {"snapshot_id": None, "purpose": "preview"} -> preview_render.state == "none"
def test_separation_dependency_follows_music_mode(...): ...   # original -> not_needed; background_only without artifacts -> missing; with ready stems -> ready
def test_cross_project_source_is_not_found(app_db, make_project, make_active_set): ...   # NotFound
```

```python
# tests/engine/editor/test_api_editor.py (GET part)
def test_get_editor_returns_state(api_client, project_headers, make_active_set):
    s = make_active_set()
    r = api_client.get(f"/sources/{s.source.id}/editor", headers=project_headers)
    assert r.status_code == 200 and r.json()["editor_revision"] == 1 and len(r.json()["segments"]) == 7
def test_get_editor_cross_project_404(api_client, make_project, make_active_set): ...  # header of another project -> 404 NOT_FOUND
```

`completed_render_job` is the Task 1 conftest helper. It links the snapshot through `set_job_input`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_editor_state.py tests/engine/editor/test_api_editor.py -v`
Expected: FAIL — import error / 404 route.

- [ ] **Step 3: Implement** the models, `compute_dependencies`, `load_editor_state` (reads inside `db.read()` for the route) and the GET route.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor/test_editor_state.py tests/engine/editor/test_api_editor.py -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services/editor/state.py engine/frameflow/api tests/engine/editor
git commit -m "feat(api): add editor state with dependency status (GET /sources/{id}/editor)"
```

---

## Task 5: Atomic EditorDraft save and PUT /sources/{source_id}/editor

**Files:**
- Create: `engine/frameflow/services/editor/save.py`
- Modify: `engine/frameflow/api/routes/editor.py`
- Test: `tests/engine/editor/test_editor_save.py`, `tests/engine/editor/test_api_editor.py` (PUT part)

**Interfaces:**
- Consumes: `cas_editor_revision`, `attach_segment_result`, `SegmentResultUpdate`, `list_active_segments`, `tombstone_segments`, `update_segment`, `insert_segments`, `list_voice_artifacts`, `set_voice_artifact_status`, `get_render_spec`, `upsert_render_spec`, `RenderSpec`, `set_localization_settings`, M5 `refresh_batch_status` from `frameflow.jobs.batch_status`, `get_artifact_for_project`, M4 `mark_voice_track_stale` (R8), `apply_segment_commands` (Task 2), `plan_invalidations` (Task 3), `load_editor_state` (Task 4).
- Produces:

```python
def validate_render_spec_assets(conn: Connection, *, project_id: str, spec: RenderSpecValue) -> None   # ValidationFailed
def save_editor_draft(db: Database, *, project: Project, source_id: str, request: EditorSaveRequest) -> EditorSaveResponse
# route: PUT /sources/{source_id}/editor  body EditorSaveRequest -> 200 EditorSaveResponse | 404 | 409 REVISION_CONFLICT | 422
```

Transaction order (one `db.transaction()`; no filesystem I/O):

```
src = get_source_video_for_project(tx.conn, source_id, project.id)           -> NotFound
new_rev = cas_editor_revision(tx, source_id, expected_editor_revision=..., expected_active_extraction_id=...)
active = list_active_segments(tx.conn, src.active_extraction_id) if src.active_extraction_id else []
if request.commands and src.active_extraction_id is None: ValidationFailed({"commands": ["no active extraction"]})
result = apply_segment_commands(active, request.commands, ...)
validate_render_spec_assets(...)      # image_artifact_id: ready kind=watermark in project; font_artifact_id: ready kind=font; mask/watermark ids unique
plan = plan_invalidations(active, result, old_settings=src.localization_settings, new_settings=request.localization_settings)
for tombstoned segments from delete/split/merge: preserve/set user_edited_at before tombstoning (R30)
tombstone_segments(result.tombstoned_ids)
for each surviving pre-existing row whose ordinal changes: update_segment with ordinal + 1_000_000   # phase 1 avoids (extraction_id, ordinal) collisions
for each row in updated ∪ status-overridden: update_segment(final row with plan.translation_status applied)   # phase 2
insert_segments(created with plan statuses applied)
set_voice_artifact_status(ready voice artifacts of plan.stale_voice_segment_ids, "stale")
if plan.voice_track_stale: mark_voice_track_stale(tx, source_id)
for every surviving user-edited segment (text/timing/voice patch or create/split/merge): preserve/set user_edited_at = prior value or tx.now_iso
status-only changes preserve user_edited_at as-is; automatic updates and review overrides never clear this sticky R30 provenance
upsert_render_spec(RenderSpec(id=existing.id or new_id(), source_video_id, revision=new_rev, value=request.render_spec, updated_at=tx.now_iso))
if request.localization_settings is not None and != src.localization_settings: set_localization_settings(...)
if source belongs to a batch and review derivation may change (review_status patch, create/delete/split/merge or active-set effects):
    refresh_batch_status(tx, src.batch_id)  # frameflow.jobs.batch_status; R23: counters/status/revision via compute_source_review
return EditorSaveResponse(state=load_editor_state(tx.conn, ...), id_map=result.id_map)
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/editor/test_editor_save.py
def req(s, *, rev=1, commands=(), spec=None, loc=None):
    return EditorSaveRequest.model_validate({"expected_editor_revision": rev, "expected_active_extraction_id": s.extraction_id,
        "commands": list(commands), "render_spec": (spec or default_render_spec_value()).model_dump(mode="json"),
        **({"localization_settings": loc.model_dump(mode="json")} if loc else {})})

def test_save_applies_all_command_kinds_and_bumps_revision_once(app_db, project, make_active_set, localization):
    s = make_active_set(gap_ms=200); g = s.segments
    out = save_editor_draft(app_db, project=project, source_id=s.source.id, request=req(s, loc=localization, commands=[
        {"op": "patch", "id": g[0].id, "translated_text": "sửa"},
        {"op": "split", "id": g[1].id, "at_ms": g[1].start_ms + 500,
         "left": {"draft_id": "draft:l", "source_text": "B1", "translated_text": None},
         "right": {"draft_id": "draft:r", "source_text": "B2", "translated_text": None}},
        {"op": "merge", "ids": [g[3].id, g[4].id], "draft_id": "draft:m", "source_text": "DE", "translated_text": None},
        {"op": "delete", "id": g[6].id},
        {"op": "create", "draft_id": "draft:n", "start_ms": g[5].end_ms + 10, "end_ms": g[5].end_ms + 150, "source_text": "N"}]))
    assert out.state.editor_revision == 2
    assert get_source_video(app_db.connection(), s.source.id).editor_revision == 2
    assert set(out.id_map) == {"draft:l", "draft:r", "draft:m", "draft:n"}
    assert get_render_spec(app_db.connection(), s.source.id).revision == 2
    assert get_source_video(app_db.connection(), s.source.id).localization_settings == localization
    assert get_segment(app_db.connection(), g[1].id).deleted_at is not None      # tombstone kept for snapshots

def test_atomic_editor_save_with_one_invalid_command_rolls_back_everything(app_db, project, make_active_set, localization):
    s = make_active_set(); g = s.segments
    before = [(x.id, x.content_hash) for x in list_active_segments(app_db.connection(), s.extraction_id)]
    spec = default_render_spec_value().model_copy(update={"transform": default_render_spec_value().transform.model_copy(update={"mirror": True})})
    with pytest.raises(ValidationFailed) as e:
        save_editor_draft(app_db, project=project, source_id=s.source.id, request=req(s, spec=spec, loc=localization, commands=[
            {"op": "patch", "id": g[0].id, "source_text": "改"},
            {"op": "delete", "id": g[2].id},
            {"op": "split", "id": g[3].id, "at_ms": g[3].end_ms,          # invalid: not strictly inside
             "left": {"draft_id": "draft:a", "source_text": "a", "translated_text": None},
             "right": {"draft_id": "draft:b", "source_text": "b", "translated_text": None}}]))
    assert "commands[2].at_ms" in e.value.field_errors
    conn = app_db.connection()
    assert get_source_video(conn, s.source.id).editor_revision == 1
    assert [(x.id, x.content_hash) for x in list_active_segments(conn, s.extraction_id)] == before
    assert get_render_spec(conn, s.source.id) is None or get_render_spec(conn, s.source.id).value.transform.mirror is False
    assert get_source_video(conn, s.source.id).localization_settings != localization

def test_save_conflict_after_background_translation_attached(app_db, project, make_active_set):
    s = make_active_set(); seg = s.segments[0]
    with app_db.transaction() as tx:
        attach_segment_result(tx, segment_id=seg.id, expected_content_hash=seg.content_hash,
                              update=SegmentResultUpdate(translated_text="Xin chào", translation_status="complete"))
    with pytest.raises(RevisionConflict) as e:
        save_editor_draft(app_db, project=project, source_id=s.source.id,
                          request=req(s, rev=1, commands=[{"op": "patch", "id": seg.id, "translated_text": "cũ"}]))
    assert e.value.details["current_revision"] == 2
    assert get_segment(app_db.connection(), seg.id).translated_text == "Xin chào"

def test_save_conflict_on_changed_active_extraction(...): ...   # expected_active_extraction_id = other id -> RevisionConflict, details current_active_extraction_id

def test_save_writes_invalidations(app_db, project, make_active_set, make_voice, make_voice_track):
    s = make_active_set(); t = {x.source_text: x for x in s.segments}
    vd = make_voice(t["D"]); vb = make_voice(t["B"])
    make_voice_track(s.source)                                   # M4 record_voice_track via the Task 1 fixture
    save_editor_draft(app_db, project=project, source_id=s.source.id,
                      request=req(s, commands=[{"op": "patch", "id": t["D"].id, "source_text": "D2"}]))
    conn = app_db.connection()
    assert get_segment(conn, t["D"].id).translation_status == "stale"
    assert {get_segment(conn, t[k].id).translation_status for k in "BCEF"} == {"context_stale"}
    assert get_segment(conn, t["A"].id).translation_status == "complete"
    assert [v.status for v in list_voice_artifacts(conn, [t["D"].id])] == ["stale"]
    assert [v.status for v in list_voice_artifacts(conn, [t["B"].id])] == ["ready"]
    assert get_voice_track(conn, s.source.id).stale is True

def test_user_edited_at_is_sticky_for_text_timing_voice_and_segment_set_edits(...): ...
    # all command paths record provenance; later automatic translation/voice flags cannot erase it; style-only save leaves it unchanged
def test_render_spec_only_save_touches_no_segment_or_voice(app_db, project, make_active_set, make_voice): ...
    # mirror/speed/music_mode change: revision 1->2, every segment translation_status and VoiceArtifact.status unchanged,
    # voice track not stale, dependencies.render.state becomes "stale" when a completed render existed

def test_save_rejects_foreign_or_wrong_kind_watermark_artifact(app_db, project, make_project, make_active_set, make_artifact): ...
    # image_artifact_id of another project -> ValidationFailed key "render_spec.watermarks[0].image_artifact_id"; kind=font -> same key

def test_review_status_change_refreshes_batch_review_and_revision(app_db, project, make_batch, make_active_set): ...
    # patch last needs_review segment to approved -> authoritative source review and batch status/counters refreshed, revision advances; reverse edit updates them again; render-spec-only save -> unchanged

def test_split_ordinals_shift_without_unique_collisions(app_db, project, make_active_set): ...
    # split the first of seven segments -> ordinals 0..7 persisted, list_active_segments order matches start_ms
```

```python
# tests/engine/editor/test_api_editor.py (PUT part)
def test_put_editor_returns_state_and_id_map(api_client, project_headers, make_active_set): ...   # 200, editor_revision 2, id_map keys
def test_put_editor_conflict_envelope(api_client, project_headers, make_active_set):
    s = make_active_set()
    body = {"expected_editor_revision": 9, "expected_active_extraction_id": s.extraction_id, "commands": [],
            "render_spec": default_render_spec_value().model_dump(mode="json")}
    r = api_client.put(f"/sources/{s.source.id}/editor", json=body, headers=project_headers)
    assert r.status_code == 409 and r.json()["code"] == "REVISION_CONFLICT" and r.json()["details"]["current_revision"] == 1
def test_put_editor_semantic_422_has_command_keys(...): ...      # split at end -> 422 VALIDATION_FAILED, field_errors["commands[0].at_ms"]
def test_put_editor_rejects_out_of_frame_mask(...): ...         # mask rect x=0.9,width=0.2 -> 422 (RenderSpecValue validation)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_editor_save.py tests/engine/editor/test_api_editor.py -v`
Expected: FAIL — import error / 405.

- [ ] **Step 3: Implement** `validate_render_spec_assets`, `save_editor_draft` (the transaction order above) and the PUT route.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor -v`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow/services/editor/save.py engine/frameflow/api/routes/editor.py tests/engine/editor
git commit -m "feat(api): add atomic EditorDraft save (PUT /sources/{id}/editor)"
```

---

## Task 6: PreviewManifest, draft ASS and golden geometry

**Files:**
- Create: `engine/frameflow/services/editor/preview.py`, `tests/fixtures/preview/geometry_cases.json`, `apps/desktop/public/fonts/<BUNDLED_FONTS[DEFAULT_FONT_FAMILY].file_name>` (byte copy of `bundled_font_path(DEFAULT_FONT_FAMILY)`)
- Modify: `engine/frameflow/api/schemas/editor.py`, `engine/frameflow/api/routes/editor.py`
- Test: `tests/engine/editor/test_preview.py`

**Interfaces:**
- Consumes: Task 4 helpers; M5 `resolve_render_geometry`, `RenderGeometry`, `serialize_ass`, `BUNDLED_FONTS`, `DEFAULT_FONT_FAMILY`, `bundled_font_path` from `frameflow.media.render` (R11, see "Consumed interfaces"); M1 `SnapshotSegment`, `segment_content_hash`, `sha256_file`; M4 `get_voice_track`, `check_voice_dependencies` (R8).
- Produces:

```python
class MediaRef(ApiModel): artifact_id: str; kind: Literal["source", "proxy"]; sha256: str
class PreviewGeometry(ApiModel):
    source_width: int; source_height: int; crop_x: int; crop_y: int; crop_width: int; crop_height: int
    output_width: int; output_height: int; content_x: int; content_y: int; content_width: int; content_height: int
class FontRef(ApiModel): family: str; artifact_id: str | None; sha256: str; bundled_file: str | None
class SeparationMedia(ApiModel): vocals_artifact_id: str; background_artifact_id: str
class PreviewManifest(ApiModel):
    source_id: str; editor_revision: int; active_extraction_id: str | None
    playback: MediaRef | None; source_media: MediaRef | None; proxy_media: MediaRef | None
    width: int | None; height: int | None; duration_ms: int | None; frame_rate: float | None
    voice_track: VoiceTrackState; separation: SeparationMedia | None
    render_spec: RenderSpecValue; render_spec_revision: int | None
    geometry: PreviewGeometry | None; subtitle_ass: str | None; fonts: list[FontRef]
    dependencies: DependencyStatus
class PreviewAssSegment(ApiModel): id: str; start_ms: Ms; end_ms: Ms; source_text: SegmentText; translated_text: SegmentText | None; voice_enabled: bool = True
class PreviewAssRequest(ApiModel):
    segments: Annotated[list[PreviewAssSegment], Field(max_length=5000)]; subtitle_style: SubtitleStyle; transform: Transform
class PreviewAssResponse(ApiModel): ass: str; geometry: PreviewGeometry

def to_preview_geometry(g: RenderGeometry) -> PreviewGeometry
def build_preview_ass(segments: Sequence[PreviewAssSegment] | Sequence[Segment], style: SubtitleStyle, geometry: RenderGeometry) -> str
def build_preview_manifest(conn: Connection, *, project: Project, source_id: str) -> PreviewManifest
# GET  /sources/{source_id}/preview      -> PreviewManifest
# POST /sources/{source_id}/preview/ass  -> PreviewAssResponse  (409 DEPENDENCIES_STALE affected_ids=[source_id] when width/height unknown; 422 when start_ms >= end_ms)
```

Rules: draft-only `PreviewAssSegment.id` is an opaque identifier, not a domain ID. Reject duplicate request IDs with 422. Before constructing `SnapshotSegment`, map each unsaved-request ID (including existing UUIDs, `draft:x` and `s2`) to `str(uuid5(PREVIEW_ID_NAMESPACE, "preview:" + opaque_id))` with pinned PREVIEW_ID_NAMESPACE = UUID("ad788777-134a-54ec-b7e4-cc0df74dc4f0"). Reject any mapped UUID collision; persisted UUIDs are retained only on the committed-state path. These UUIDs exist only in memory, are never persisted or returned as durable IDs, and do not relax M1 UUID validation. Test deterministic mapping, distinct draft IDs, duplicate rejection and no DB writes. `playback` is the ready proxy if one exists, else the ready source, else `None`. `build_preview_ass` sorts by `start_ms`, assigns ordinals, builds `SnapshotSegment`s with `segment_content_hash`, and calls `serialize_ass(segments, style, play_res=(geometry.output_width, geometry.output_height))` (no `font_family`, matching M5's materialize step). It does **not** check overlap, because drafts may be transiently invalid. `fonts`: the style's `font_artifact_id` (if set) as an artifact FontRef, plus one FontRef per `BUNDLED_FONTS` entry: `FontRef(family=f.family, artifact_id=None, sha256=f.sha256, bundled_file=f.file_name)`. `to_preview_geometry` is a field-for-field copy, because `PreviewGeometry` has the same twelve fields as `RenderGeometry`. `separation` is set only when both stems are `ready`.

`geometry_cases.json`: 6 cases covering crop presets `original`, `9:16`, `1:1`, `custom`, mirror on/off, portrait and landscape sources, and odd source sizes. Each case has `{source:[w,h], transform:{...}, geometry:{...PreviewGeometry}, points:[{source_norm:[x,y], output_px:[x,y]}]}`. Output point mapping (the definition the TS stage must match):

```
u = x*source_width - crop_x ; v = y*source_height - crop_y
if mirror: u = crop_width - u
output_px = (content_x + u * content_width / crop_width, content_y + v * content_height / crop_height)
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/engine/editor/test_preview.py
def test_manifest_prefers_proxy_and_reports_voice_track(app_db, project, make_active_set, make_artifact):
    s = make_active_set()
    src = make_artifact(kind="source", rel_path=f"sources/{s.source.id}/original.mp4", content=b"s", source_video_id=s.source.id)
    prx = make_artifact(kind="proxy", rel_path=f"sources/{s.source.id}/proxy.mp4", content=b"p", source_video_id=s.source.id)
    m = build_preview_manifest(app_db.connection(), project=project, source_id=s.source.id)
    assert m.playback.artifact_id == prx.id and m.source_media.artifact_id == src.id
    assert m.voice_track.state == "missing" and m.editor_revision == 1

def test_manifest_without_media_reports_missing(app_db, project, make_active_set):
    m = build_preview_manifest(app_db.connection(), project=project, source_id=make_active_set().source.id)
    assert m.playback is None and m.dependencies.media == "missing"

def test_manifest_ass_is_the_renderer_serializer_output(app_db, project, make_active_set):
    s = make_active_set()           # source width/height 1920x1080 in the fixture
    m = build_preview_manifest(app_db.connection(), project=project, source_id=s.source.id)
    spec = m.render_spec
    g = resolve_render_geometry(1920, 1080, spec.transform)
    snap = [SnapshotSegment(id=x.id, ordinal=x.ordinal, start_ms=x.start_ms, end_ms=x.end_ms, source_text=x.source_text,
                            translated_text=x.translated_text, voice_enabled=x.voice_enabled, content_hash=x.content_hash) for x in s.segments]
    assert m.subtitle_ass == serialize_ass(snap, spec.subtitle_style, play_res=(g.output_width, g.output_height))

def test_preview_ass_route_accepts_unsaved_overlapping_draft(api_client, project_headers, make_active_set):
    s = make_active_set()
    body = {"segments": [{"id": "draft:x", "start_ms": 0, "end_ms": 900, "source_text": "a", "translated_text": "{\\b1}a"},
                         {"id": "s2", "start_ms": 500, "end_ms": 1500, "source_text": "b", "translated_text": "b"}],
            "subtitle_style": default_render_spec_value().subtitle_style.model_dump(mode="json"),
            "transform": {**default_render_spec_value().transform.model_dump(mode="json"), "crop_preset": "9:16"}}
    r = api_client.post(f"/sources/{s.source.id}/preview/ass", json=body, headers=project_headers)
    assert r.status_code == 200 and r.json()["geometry"]["output_width"] < r.json()["geometry"]["output_height"]
    assert "[Events]" in r.json()["ass"]

def test_preview_ass_unknown_dimensions_409(...): ...       # width None -> 409 DEPENDENCIES_STALE, details.affected_ids == [source_id]
def test_preview_routes_cross_project_404(...): ...

@pytest.mark.parametrize("case", json.loads(Path("tests/fixtures/preview/geometry_cases.json").read_text()), ids=lambda c: c["name"])
def test_geometry_golden_cases_match_renderer(case):
    g = resolve_render_geometry(*case["source"], Transform.model_validate(case["transform"]))
    assert to_preview_geometry(g).model_dump() == case["geometry"]
    for p in case["points"]:
        assert map_source_point_to_output(to_preview_geometry(g), case["transform"]["mirror"], *p["source_norm"]) == pytest.approx(p["output_px"], abs=0.5)

def test_bundled_preview_font_matches_renderer_font():
    f = BUNDLED_FONTS[DEFAULT_FONT_FAMILY]
    assert sha256_file(Path("apps/desktop/public/fonts") / f.file_name) == f.sha256 == sha256_file(bundled_font_path(DEFAULT_FONT_FAMILY))
```

(`map_source_point_to_output` is a test-local helper that implements the mapping above.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/engine/editor/test_preview.py -v`
Expected: FAIL — import error.

- [ ] **Step 3: Implement** the models, `preview.py` and both routes. Generate `geometry_cases.json` once by running M5's `resolve_render_geometry` and the mapping above, then **check by hand** that the `9:16` case on a 1920×1080 source yields a centered 608×1080 crop (even width, rounded outward) before committing the file. Copy `bundled_font_path(DEFAULT_FONT_FAMILY)` into `apps/desktop/public/fonts/`.

- [ ] **Step 4: Run to verify pass**

Run: `uv run pytest tests/engine/editor -v && pnpm --filter desktop api:types && git diff --stat apps/desktop/src/lib/api`
Expected: all passed; `schema.d.ts` now contains `EditorState`, `EditorSaveRequest`, `PreviewManifest`, `PreviewAssResponse`.

- [ ] **Step 5: Commit**

```bash
git add engine/frameflow tests/engine/editor tests/fixtures/preview apps/desktop/public/fonts apps/desktop/src/lib/api
git commit -m "feat(api): add PreviewManifest, draft ASS preview and golden geometry cases"
```

---

## Task 7: EditorDraft model (canonical Task 10, part 1)

**Files:**
- Create: `apps/desktop/src/features/editor/model.ts`
- Test: `tests/ui/features/editor/model.test.ts`

**Interfaces:**
- Consumes: `components["schemas"]` types `EditorState`, `EditorSegment`, `RenderSpecValue`, `SubtitleStyle`, `Mask`, `Watermark`, `Transform`, `AudioMix`, `LocalizationSettings`, `EditorSaveRequest`, and the `SegmentCommand` union members.
- Produces:

```ts
export const EDITOR_DRAFT_SCHEMA_VERSION = 1 as const;
export type Schemas = components["schemas"];
export type SegmentCommand = Schemas["EditorSaveRequest"]["commands"][number];
export interface DraftSegment {
  id: string;                         // durable UUID or "draft:<n>"
  start_ms: number; end_ms: number; source_text: string; translated_text: string | null; voice_enabled: boolean;
  translation_status: Schemas["EditorSegment"]["translation_status"]; review_status: Schemas["EditorSegment"]["review_status"];
  committed: Schemas["EditorSegment"] | null;   // base row when the id is durable
}
export interface EditorDraft {
  schema_version: 1; project_id: string; source_id: string;
  base: Schemas["EditorState"];
  expected_editor_revision: number; expected_active_extraction_id: string | null;
  segments: readonly DraftSegment[];          // sorted by start_ms
  commands: readonly SegmentCommand[];
  render_spec: Schemas["RenderSpecValue"];
  localization_settings: Schemas["LocalizationSettings"] | null; localization_dirty: boolean;
  next_draft_seq: number;
}
export class DraftError extends Error { field: string }
export function draftFromState(state: Schemas["EditorState"]): EditorDraft;
export function isDirty(d: EditorDraft): boolean;
export type SegmentPatch = Partial<Pick<DraftSegment, "start_ms" | "end_ms" | "source_text" | "translated_text" | "voice_enabled" | "review_status">>;
export function patchSegment(d: EditorDraft, id: string, patch: SegmentPatch): EditorDraft;
export function createSegment(d: EditorDraft, input: { start_ms: number; end_ms: number; source_text: string; translated_text?: string | null }): { draft: EditorDraft; id: string };
export function splitSegment(d: EditorDraft, id: string, at_ms: number,
  left: { source_text: string; translated_text: string | null }, right: { source_text: string; translated_text: string | null }): { draft: EditorDraft; leftId: string; rightId: string };
export function mergeSegments(d: EditorDraft, ids: readonly string[]): { draft: EditorDraft; id: string };
export function deleteSegment(d: EditorDraft, id: string): EditorDraft;
export function proposeSplitText(text: string, fraction: number): [string, string];
export function insertLineBreak(text: string, caret: number): string;          // inserts "\n"
export function updateSubtitleStyle(d: EditorDraft, patch: Partial<Schemas["SubtitleStyle"]>): EditorDraft;
export function upsertMask(d: EditorDraft, mask: Schemas["Mask"]): EditorDraft;
export function removeMask(d: EditorDraft, id: string): EditorDraft;
export function upsertWatermark(d: EditorDraft, w: Schemas["Watermark"]): EditorDraft;
export function removeWatermark(d: EditorDraft, id: string): EditorDraft;
export function updateTransform(d: EditorDraft, patch: Partial<Schemas["Transform"]>): EditorDraft;
export function updateAudio(d: EditorDraft, patch: Partial<Schemas["AudioMix"]>): EditorDraft;
export function setLocalization(d: EditorDraft, s: Schemas["LocalizationSettings"]): EditorDraft;
export function validateDraft(d: EditorDraft): Record<string, string[]>;    // same keys as the server: segments[<id>].<field>
export function toSaveRequest(d: EditorDraft): Schemas["EditorSaveRequest"];
export function serializeDraft(d: EditorDraft): string;
export function migrateDraft(raw: unknown): EditorDraft | null;               // only schema_version 1 is accepted
export function remapId(id: string, idMap: Record<string, string>): string;
```

Rules: every function returns a new object and never mutates its input, and unchanged branches are shared by reference. Segment operations append to `commands`. `patchSegment` coalesces only consecutive patches for the same ID whose field sets are identical and limited to a single editable text field (source_text OR translated_text) or purely timing fields. It never merges across source/translation/review/voice semantic classes, and explicit review_status commands always remain separate. Undo coalescing may group keystrokes, but the wire command sequence must preserve Task 2 translation/review transitions. In particular translation edit -> source edit stays stale; approval -> text edit becomes needs_review. Draft IDs are `draft:${next_draft_seq}`. Merge joins `source_text` with `""` and non-null `translated_text` values with `" "`, and gives `null` if all are null. `proposeSplitText` splits at the whitespace nearest to `fraction * length`, or at the character index `round(fraction * length)` if there is no whitespace within 20% of the length. Splits outside `(start, end)` and non-adjacent merges throw `DraftError` with the server's field name. `translation_status`/`review_status` follow the server rules of Task 2, so the UI shows the predicted status before save.

- [ ] **Step 1: Write the failing tests**

```ts
// tests/ui/features/editor/model.test.ts
const state = fixtureEditorState();   // 3 segments a(0-1000) b(1000-2000) c(2500-3500), editor_revision 4

it("round-trips through serialize/migrate", () => {
  const d = patchSegment(draftFromState(state), "a", { translated_text: "x" });
  expect(migrateDraft(JSON.parse(serializeDraft(d)))).toEqual(d);
});
it("rejects unknown schema versions", () => {
  expect(migrateDraft({ ...JSON.parse(serializeDraft(draftFromState(state))), schema_version: 2 })).toBeNull();
  expect(migrateDraft({ foo: 1 })).toBeNull();
});
it("updates immutably and shares unchanged branches", () => {
  const d0 = draftFromState(state); const d1 = updateTransform(d0, { mirror: true });
  expect(d0.render_spec.transform.mirror).toBe(false);
  expect(d1.render_spec.subtitle_style).toBe(d0.render_spec.subtitle_style);
  expect(d1.segments).toBe(d0.segments);
});
it("coalesces same-field typing but preserves a later timing command", () => {
  let d = draftFromState(state);
  d = patchSegment(d, "a", { translated_text: "x" }); d = patchSegment(d, "a", { translated_text: "xy" }); d = patchSegment(d, "a", { end_ms: 900 });
  expect(d.commands).toEqual([{ op: "patch", id: "a", translated_text: "xy" }, { op: "patch", id: "a", end_ms: 900 }]);
});
it("emits split with explicit text partitions and two draft ids", () => {
  const { draft, leftId, rightId } = splitSegment(draftFromState(state), "a", 400, { source_text: "前", translated_text: "t" }, { source_text: "后", translated_text: null });
  expect(draft.commands.at(-1)).toEqual({ op: "split", id: "a", at_ms: 400,
    left: { draft_id: leftId, source_text: "前", translated_text: "t" }, right: { draft_id: rightId, source_text: "后", translated_text: null } });
  expect(draft.segments.map((s) => s.id)).toEqual([leftId, rightId, "b", "c"]);
});
it("refuses a split outside the interval and a non-adjacent merge", () => {
  expect(() => splitSegment(draftFromState(state), "a", 1000, p, p)).toThrow(DraftError);
  expect(() => mergeSegments(draftFromState(state), ["a", "c"])).toThrow(/ids/);
});
it("merges adjacent segments joining texts", () => {
  const { draft, id } = mergeSegments(draftFromState(state), ["a", "b"]);
  const m = draft.segments.find((s) => s.id === id)!;
  expect([m.start_ms, m.end_ms, m.source_text, m.translated_text]).toEqual([0, 2000, "甲乙", "một hai"]);
});
it("validateDraft reports overlap with server keys", () => {
  const d = patchSegment(draftFromState(state), "b", { start_ms: 900 });
  expect(validateDraft(d)).toHaveProperty(["segments[b].start_ms"]);
});
it("toSaveRequest carries revision, extraction, commands, full render spec and only dirty localization", () => {
  const r = toSaveRequest(updateAudio(draftFromState(state), { voice_volume: 1.5 }));
  expect(r).toMatchObject({ expected_editor_revision: 4, commands: [], render_spec: { audio: { voice_volume: 1.5 } } });
  expect("localization_settings" in r).toBe(false);
});
it("proposeSplitText prefers whitespace and falls back to character index", () => {
  expect(proposeSplitText("xin chào bạn nhé", 0.5)).toEqual(["xin chào", "bạn nhé"]);
  expect(proposeSplitText("你好世界", 0.5)).toEqual(["你好", "世界"]);
});
it("insertLineBreak inserts \\n at the caret", () => { expect(insertLineBreak("ab", 1)).toBe("a\nb"); });
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop test -- features/editor/model`
Expected: FAIL — cannot resolve `@/features/editor/model`.

- [ ] **Step 3: Implement** `model.ts` per the interfaces and rules.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test -- features/editor/model && pnpm --filter desktop typecheck`
Expected: all passed; no type errors.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor/model.ts tests/ui/features/editor/model.test.ts
git commit -m "feat(editor): add EditorDraft v1 model with immutable updates and command log"
```

---

## Task 8: Bounded, coalescing draft history (canonical Task 10, part 2)

**Files:**
- Create: `apps/desktop/src/features/editor/history.ts`
- Test: `tests/ui/features/editor/history.test.ts`

**Interfaces:**
- Produces:

```ts
export const HISTORY_LIMIT = 200;
export const COALESCE_WINDOW_MS = 1000;
export interface History<T> { past: readonly T[]; present: T; future: readonly T[]; lastKey: string | null; lastAt: number }
export function createHistory<T>(present: T): History<T>;
export function record<T>(h: History<T>, next: T, opts?: { coalesceKey?: string; now?: number }): History<T>;
export function undo<T>(h: History<T>): History<T>;
export function redo<T>(h: History<T>): History<T>;
export function canUndo(h: History<unknown>): boolean;
export function canRedo(h: History<unknown>): boolean;
export function resetHistory<T>(present: T): History<T>;
```

Coalescing: if `coalesceKey === h.lastKey` and the key starts with `"gesture:"` or `now - h.lastAt <= COALESCE_WINDOW_MS`, replace `present` and keep `past`. Otherwise push. `record` always clears `future`. `undo`/`redo` set `lastKey = null`. `past` keeps only the newest `HISTORY_LIMIT` entries. Recording a value `===` the present is a no-op.

- [ ] **Step 1: Write the failing tests**

```ts
it("undo/redo walk the stack", () => {
  let h = record(record(createHistory(0), 1), 2);
  h = undo(h); expect(h.present).toBe(1); h = redo(h); expect(h.present).toBe(2);
});
it("a new edit after undo clears redo", () => {
  let h = undo(record(record(createHistory(0), 1), 2)); h = record(h, 9);
  expect(canRedo(h)).toBe(false); expect(h.present).toBe(9);
});
it("coalesces typing within 1000 ms and splits after the window", () => {
  let h = createHistory("");
  h = record(h, "a", { coalesceKey: "text:s1:translated_text", now: 0 });
  h = record(h, "ab", { coalesceKey: "text:s1:translated_text", now: 900 });
  h = record(h, "abc", { coalesceKey: "text:s1:translated_text", now: 2000 });
  expect(h.past).toEqual(["", "ab"]);
});
it("coalesces a whole drag gesture regardless of time", () => {
  let h = createHistory(0);
  for (let i = 1; i <= 50; i++) h = record(h, i, { coalesceKey: "gesture:7", now: i * 5000 });
  expect(h.past).toEqual([0]); expect(h.present).toBe(50);
});
it("undo breaks coalescing", () => {
  let h = record(createHistory(""), "a", { coalesceKey: "k", now: 0 });
  h = record(undo(h), "b", { coalesceKey: "k", now: 10 });
  expect(h.past).toEqual([""]);
});
it("is bounded to 200 past entries", () => {
  let h = createHistory(0); for (let i = 1; i <= 250; i++) h = record(h, i);
  expect(h.past.length).toBe(HISTORY_LIMIT); expect(h.past[0]).toBe(50);
});
it("reset drops past and future", () => { const h = resetHistory(5); expect([canUndo(h), canRedo(h)]).toEqual([false, false]); });
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop test -- features/editor/history`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement** `history.ts`.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test -- features/editor/history`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor/history.ts tests/ui/features/editor/history.test.ts
git commit -m "feat(editor): add bounded coalescing undo/redo for drafts"
```

---

## Task 9: Persistence, editor store, invalidation markers and guarded actions (canonical Task 10, part 3)

**Files:**
- Create: `apps/desktop/src/features/editor/project-persistence.ts`, `invalidation.ts`, `store.ts`, `actions.ts`
- Test: `tests/ui/features/editor/persistence.test.ts`, `store.test.ts`, `invalidation.test.ts`

**Interfaces:**
- Consumes: `ApiLike` from M6 `src/app/providers.tsx`; `ApiError`, `isRevisionConflict`, `isApiError` from M1; model (Task 7); history (Task 8); `JobEvent` schema type.
- Produces:

```ts
// project-persistence.ts
export type SaveOutcome =
  | { kind: "saved"; state: Schemas["EditorState"]; idMap: Record<string, string> }
  | { kind: "conflict"; currentRevision: number }
  | { kind: "invalid"; fieldErrors: Record<string, string[]> };
export const draftStorageKey = (sourceId: string) => `frameflow.editor.draft.${sourceId}`;
export interface EditorPersistence {
  loadPreview(): Promise<Schemas["PreviewManifest"]>; // GET /sources/{id}/preview, independently refreshable
  load(): Promise<Schemas["EditorState"]>;                 // GET /sources/{id}/editor
  save(d: EditorDraft): Promise<SaveOutcome>;              // PUT /sources/{id}/editor; other errors rethrown
  stash(d: EditorDraft): void; readStash(): EditorDraft | null; clearStash(): void;
  readUnsupportedStash(): string | null; // raw bytes retained under a quarantine key before migrateDraft failure; clear only explicit discard
}
export function createEditorPersistence(api: ApiLike, projectId: string, sourceId: string, storage?: Storage): EditorPersistence;

// invalidation.ts
export type SegmentMarker = "unsaved" | "invalid" | "translation_pending" | "translation_stale" | "context_stale"
  | "translation_failed" | "voice_missing" | "voice_stale" | "voice_failed" | "needs_review";
export function segmentMarkers(seg: DraftSegment, d: EditorDraft, fieldErrors: Record<string, string[]>): SegmentMarker[];
export interface OutputStatus { render: "none" | "current" | "stale"; preview: "none" | "current" | "stale"; voiceTrack: "current" | "stale" | "missing" }
export function outputStatus(d: EditorDraft): OutputStatus;

// store.ts
export class EditorConflictError extends Error { currentRevision: number }
export interface EditorStoreState {
  status: "loading" | "ready" | "error"; error: ApiError | null;
  history: History<EditorDraft> | null; saving: boolean;
  derivedResources: { editor: Schemas["EditorState"]; preview: Schemas["PreviewManifest"] } | null;
  unsupportedStash: string | null; // export/discard controls; blocks autosave until resolved
  fieldErrors: Record<string, string[]>;
  conflict: { currentRevision: number } | null; serverAhead: boolean; restoredFromStash: boolean;
  selection: { segmentId: string | null; overlayId: string | null };
  load(): Promise<void>;
  apply(fn: (d: EditorDraft) => EditorDraft, coalesceKey?: string): void;
  undo(): void; redo(): void;
  save(): Promise<SaveOutcome | null>;
  ensureSaved(): Promise<{ editorRevision: number; idMap: Record<string, string> }>; // throws EditorConflictError / ValidationError
  reloadDiscardingDraft(): Promise<void>;
  copyDraftText(): string;                              // "#<ordinal> [start–end] source / translated" for every dirty segment
  onJobEvent(e: Schemas["JobEvent"]): void;
  select(sel: Partial<EditorStoreState["selection"]>): void;
}
export function createEditorStore(deps: { persistence: EditorPersistence; sourceId: string; now?: () => number;
  stashDelayMs?: number }): StoreApi<EditorStoreState>;

// actions.ts
// bodies are the owners' schemas exactly (R16)
export function retranslateWithNewContext(api: ApiLike, store: StoreApi<EditorStoreState>, projectId: string, sourceId: string, segmentIds: string[]): Promise<Schemas["LocalizationJobCreated"]>;
    // POST /sources/{id}/translate  TranslateRequest {expected_editor_revision, segment_ids, scope: null, acknowledge_possible_charge: false}
export function regenerateVoice(api: ApiLike, store: StoreApi<EditorStoreState>, projectId: string, sourceId: string, segmentIds: string[]): Promise<Schemas["LocalizationJobCreated"]>;
    // POST /sources/{id}/voice      VoiceRequest {expected_editor_revision, segment_ids, acknowledge_possible_charge: false}
export function renderPreview(api: ApiLike, store: StoreApi<EditorStoreState>, projectId: string, sourceId: string): Promise<Schemas["RenderEnqueueResponse"]>;
    // POST /sources/{id}/preview-render  RenderEnqueueRequest {expected_editor_revision, voice_artifact_ids: null}
```

Behavior:
- `save()` is a no-op returning `null` when the draft is not dirty, and it refuses when `validateDraft` has errors (it sets `fieldErrors`).
- Before any save await, snapshot the draft and set `saving=true` synchronously. While true, apply/undo/redo must refuse without mutation; UI inputs/actions/keyboard mutations are disabled. Concurrent save/ensureSaved callers await the same in-flight promise and receive its same ID map. Always clear `saving` in finally; never clear the stash on failed/conflicted requests.
- On `saved`: reset history to `draftFromState(state)`, remap `selection` through `idMap`, and clear the stash.
- On `conflict`: keep the draft, set `conflict`, and stash immediately.
- On `invalid`: keep the draft and set `fieldErrors`.
- Whenever the present draft is dirty, it is stashed after `stashDelayMs` (default 500).
- `load()` reads the stash after GET. If the stash's `expected_editor_revision === state.editor_revision` and its extraction matches, the stash is restored as the present (`restoredFromStash = true`). Otherwise it is still restored and `conflict = { currentRevision: state.editor_revision }` is set. A stash with a different extraction is preserved and restored as conflicted/exportable with `currentRevision`; disable save and enqueue until explicit discard/reload. Never replay its commands into the replacement set. Unknown-schema bytes are preserved in a quarantine/export entry and shown as unsupported; only explicit user discard removes them.
- `ensureSaved()`: conflict blocks even when otherwise clean. When clean, return `{editorRevision: base.editor_revision, idMap:{}}`; when dirty, await shared save and return `{editorRevision: result.state.editor_revision, idMap: result.idMap}`. Invalid/conflict outcomes throw. R19: an older render_spec_revision is legal; do not issue a dummy save or require it equal editor_revision after background translation/extraction.
- `onJobEvent`: filter on R24 `e.source_video_id === sourceId` and terminal/review states. Refetch both editor state and PreviewManifest, coalescing bursts and guarding request epochs/source/generation. At equal revision, update a separate derived-resource snapshot (dependencies, per-segment voice availability, assets, manifest and render job/output) without replacing history, command log, text or stash. When clean and a fetched revision is newer, replace committed draft/history; never accept an editor or preview response older than the latest corresponding fetched resource. Pair preview to its own editor_revision and extraction; do not label a mismatched voice track current. When dirty and revision moved, set `serverAhead=true` and preserve all edits; keep the newer derived-resource snapshot separate and conservatively mark incompatible playback stale. When saving, defer event application until save settles and refetch current state. Never replace an unsaved draft with event data. Refresh the manifest independently even when editor_revision is unchanged.
- `actions.ts` snapshot target draft IDs before awaiting `ensureSaved()`, then map each through returned `idMap` and verify each mapped ID is a current durable UUID in the saved active extraction. Any removed/unmapped target aborts with an explicit selection error; never send `draft:*`. Use returned `editorRevision` for expected_editor_revision. Render preview uses that revision without checking RenderSpec revision (R19). A conflict propagates and no POST is made. A 409 `ACKNOWLEDGEMENT_REQUIRED` (outcome_unknown on M4's side) is rethrown, and the UI tells the user to retry the job from the job list. M7 never sets `acknowledge_possible_charge: true`.
- Markers: `unsaved` if the segment differs from its committed row, or is new. Statuses map one to one. `voice_*` come from the latest equal-revision derivedResource voice states (fall back to committed.voice only until a derived snapshot is loaded), never a stale history base. A new or text-changed segment shows `voice_missing`/`voice_stale` respectively. `outputStatus`: if the draft is dirty, `render`/`preview` are `stale` when the base is `current`. `voiceTrack` is `stale` when the draft changes timing, text, voice_enabled or the segment set.

- [ ] **Step 1: Write the failing tests**

```ts
// tests/ui/features/editor/store.test.ts   (fake persistence + memory Storage; vi.useFakeTimers())
it("keeps the unsaved draft and stashes it on REVISION_CONFLICT", async () => {
  const p = fakePersistence({ load: stateRev(4), save: { kind: "conflict", currentRevision: 5 } });
  const s = createEditorStore({ persistence: p, sourceId: "src" }); await s.getState().load();
  s.getState().apply((d) => patchSegment(d, "a", { translated_text: "đã sửa" }));
  await s.getState().save();
  expect(s.getState().conflict).toEqual({ currentRevision: 5 });
  expect(present(s).segments[0].translated_text).toBe("đã sửa");
  expect(p.readStash()?.segments[0].translated_text).toBe("đã sửa");
});
it("restores a persisted dirty draft after remount and flags it conflicted when the server revision moved", async () => {
  const storage = memoryStorage();
  const p1 = fakePersistence({ load: stateRev(4), storage });
  const s1 = createEditorStore({ persistence: p1, sourceId: "src", stashDelayMs: 500 }); await s1.getState().load();
  s1.getState().apply((d) => patchSegment(d, "a", { translated_text: "chưa lưu" })); vi.advanceTimersByTime(500);
  const same = createEditorStore({ persistence: fakePersistence({ load: stateRev(4), storage }), sourceId: "src" });
  await same.getState().load();
  expect([same.getState().restoredFromStash, same.getState().conflict]).toEqual([true, null]);
  const moved = createEditorStore({ persistence: fakePersistence({ load: stateRev(6), storage }), sourceId: "src" });
  await moved.getState().load();
  expect(present(moved).segments[0].translated_text).toBe("chưa lưu");
  expect(moved.getState().conflict).toEqual({ currentRevision: 6 });
});
it("undo after save cannot resurrect pre-save state; a new edit clears redo", async () => {
  const s = storeSavingTo(stateRev(5));
  s.getState().apply((d) => patchSegment(d, "a", { translated_text: "x" }));
  await s.getState().save();
  s.getState().undo();
  expect(present(s).expected_editor_revision).toBe(5); expect(isDirty(present(s))).toBe(false);
  s.getState().apply((d) => patchSegment(d, "a", { translated_text: "y" })); s.getState().undo();
  s.getState().apply((d) => patchSegment(d, "a", { translated_text: "z" }));
  expect(canRedo(s.getState().history!)).toBe(false);
});
it("locks apply/undo/redo during a deferred save and keeps the submitted draft on failure", ...);
it("preserves a stash as conflicted/exportable when extraction was replaced", ...);
it("remaps guarded translate and voice target IDs for create/split/merge after save", ...);
it("refreshes derived voice/output and manifest at equal revision without losing dirty edits", ...);
it("renders a clean revision advanced by background translation without a dummy RenderSpec save", ...);
it("preserves command semantics for translated-then-source edit and approve-then-text edit", ...);
it("remaps the selected draft id to its durable id after save", async () => { ... });   // selection "draft:1" -> idMap value
it("ensureSaved throws EditorConflictError and the guarded action never posts", async () => {
  const api = { post: vi.fn() } as unknown as ApiLike;
  const s = dirtyStoreWithConflict();
  await expect(retranslateWithNewContext(api, s, "p", "src", ["a"])).rejects.toBeInstanceOf(EditorConflictError);
  expect(api.post).not.toHaveBeenCalled();
});
it("ensureSaved on a clean draft posts with the committed revision", async () => {
  // regenerateVoice -> api.post("/sources/src/voice", {expected_editor_revision: 4, segment_ids: ["a"], acknowledge_possible_charge: false}, {projectId: "p"})
  // renderPreview  -> api.post("/sources/src/preview-render", {expected_editor_revision: 4, voice_artifact_ids: null}, {projectId: "p"})
});
it("a terminal job event refetches and replaces a clean draft but only flags a dirty one", async () => { ... });
it("save refuses a draft with client validation errors", async () => { ... });   // overlap -> fieldErrors set, persistence.save not called

// tests/ui/features/editor/persistence.test.ts
it("maps 409 REVISION_CONFLICT to a conflict outcome", ...);   // ApiError details.current_revision 7 -> {kind:"conflict", currentRevision: 7}
it("maps 422 VALIDATION_FAILED to an invalid outcome with field errors", ...);
it("sends the project header and the save request body", ...); // api.put("/sources/src/editor", toSaveRequest(d), {projectId:"p"})
it("quarantines unsupported-schema stash bytes for export instead of deleting them", ...);

// tests/ui/features/editor/invalidation.test.ts
it("shows context_stale, voice_stale and unsaved markers", ...);
it("marks render and preview stale while the draft is dirty", ...);
it("marks the voice track stale for a timing edit but not for a style edit", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run store persistence invalidation`
Expected: FAIL — modules not found.

- [ ] **Step 3: Implement** the four modules per the behavior above.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test -- features/editor && pnpm --filter desktop typecheck && pnpm --filter desktop lint`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor tests/ui/features/editor
git commit -m "feat(editor): add atomic save with conflict-preserving drafts, stash and stale markers"
```

---

## Task 10: Stage geometry and overlay layer (masks, watermarks, drag clamping)

**Files:**
- Create: `apps/desktop/src/features/editor/preview/geometry.ts`, `apps/desktop/src/features/editor/preview/OverlayLayer.tsx`
- Test: `tests/ui/features/editor/geometry.test.ts`, `tests/ui/features/editor/OverlayLayer.test.tsx`

**Interfaces:**
- Consumes: `PreviewGeometry`, `Mask`, `Watermark` schema types; `tests/fixtures/preview/geometry_cases.json` (Task 6); `requestMediaUrl` (watermark images).
- Produces:

```ts
export interface Box { x: number; y: number; width: number; height: number }
export interface Rect { x: number; y: number; width: number; height: number }       // normalized
export type StageMode = "output" | "source";
export interface StageLayout {
  mode: StageMode; mirror: boolean;
  stage: Box;            // display px of the output frame (mode "output") or the full source frame (mode "source")
  content: Box;          // display px where the cropped source appears
  video: Box;            // display px of the full, uncropped video element inside `content` (pre-mirror)
  outputScale: number;   // display px per output px
}
export function computeStageLayout(g: PreviewGeometry, mirror: boolean, container: { width: number; height: number }, mode: StageMode): StageLayout;
export function sourceNormToDisplay(l: StageLayout, g: PreviewGeometry, p: { x: number; y: number }): { x: number; y: number };
export function displayDeltaToSourceNorm(l: StageLayout, g: PreviewGeometry, dx: number, dy: number): { dx: number; dy: number };
export function outputNormToDisplay(l: StageLayout, p: { x: number; y: number }): { x: number; y: number };
export function displayDeltaToOutputNorm(l: StageLayout, dx: number, dy: number): { dx: number; dy: number };
export const MIN_RECT_SIZE = 0.01;
export function moveRect(r: Rect, dx: number, dy: number): Rect;                       // keeps size, clamps into [0,1]
export type Handle = "nw" | "ne" | "sw" | "se";
export function resizeRect(r: Rect, handle: Handle, dx: number, dy: number): Rect;    // clamps edges into [0,1], min size
export interface OverlayLayerProps {
  layout: StageLayout; geometry: PreviewGeometry; projectId: string;
  masks: readonly Schemas["Mask"][]; watermarks: readonly Schemas["Watermark"][];
  selectedId: string | null; onSelect(id: string | null): void;
  onMaskChange(m: Schemas["Mask"], gestureKey: string): void; onWatermarkChange(w: Schemas["Watermark"], gestureKey: string): void;
}
export function SourceOverlay(props: OverlayLayerProps): JSX.Element;   // masks; rendered inside the mirrored/cropped source layer
export function OutputOverlay(props: OverlayLayerProps): JSX.Element;   // watermarks; rendered above subtitles, never mirrored
```

Rendering: blur masks are divs with `backdrop-filter: blur(<blur_radius * content.width / crop_width>px)`, and solid masks use `background: <fill_rgba>`. Masks sit inside the source layer, which carries `transform: scaleX(-1)` when mirrored and `overflow: hidden` on `content` in output mode. In source mode the whole frame is shown, the crop rectangle is outlined, and watermarks/subtitles are hidden. Disabled overlays render at 30% opacity with a dashed outline. Text watermarks use the style's font family at a size proportional to the rect height. Image watermarks use the URL from `requestMediaUrl`. A pointer gesture uses `setPointerCapture`. Each `pointermove` converts the delta since the *previous* event through `displayDelta*` and applies `moveRect`/`resizeRect`, with gesture key `gesture:<n>`. Arrow keys move the selected overlay by 0.005 (Shift: 0.05), clamped.

- [ ] **Step 1: Write the failing tests**

```ts
// geometry.test.ts
import cases from "../../../fixtures/preview/geometry_cases.json";
it.each(cases)("maps source points to output points like the renderer: $name", (c) => {
  const l = computeStageLayout(c.geometry, c.transform.mirror, { width: c.geometry.output_width, height: c.geometry.output_height }, "output");
  for (const p of c.points) {
    const d = sourceNormToDisplay(l, c.geometry, { x: p.source_norm[0], y: p.source_norm[1] });
    expect(d.x).toBeCloseTo(p.output_px[0], 0); expect(d.y).toBeCloseTo(p.output_px[1], 0);
  }
});
it("fits the output frame into the container preserving aspect", () => { ... });   // 1080x1920 output in 800x600 -> stage 337.5x600 centered
it("drag on a mirrored, cropped stage moves the mask in source space and clamps to the frame", () => {
  const g = geometry916(1920, 1080);                 // crop 608x1080 centered
  const l = computeStageLayout(g, true, { width: 608, height: 1080 }, "output");
  const d = displayDeltaToSourceNorm(l, g, 100, 0);  // pointer moves right on screen
  expect(d.dx).toBeCloseTo(-100 / 1920, 5);          // mirrored: left in source space
  const r = moveRect({ x: 0.02, y: 0.5, width: 0.3, height: 0.1 }, d.dx * 10, 0);
  expect(r).toEqual({ x: 0, y: 0.5, width: 0.3, height: 0.1 });   // clamped, size kept, may lie outside the crop
});
it("resizeRect enforces minimum size and frame bounds", () => {
  expect(resizeRect({ x: 0.9, y: 0.9, width: 0.05, height: 0.05 }, "se", 1, 1)).toEqual({ x: 0.9, y: 0.9, width: 0.1, height: 0.1 });
  expect(resizeRect({ x: 0.5, y: 0.5, width: 0.1, height: 0.1 }, "nw", 0.2, 0.2).width).toBeCloseTo(MIN_RECT_SIZE);
});
it("watermark deltas are in output space and never mirrored", () => { ... });

// OverlayLayer.test.tsx
it("emits clamped mask changes with one gesture key per drag", async () => { ... });   // pointerdown/move x3/up -> 3 calls, same "gesture:<n>" key
it("moves the selected watermark with arrow keys", async () => { ... });
it("renders solid masks with fill and blur masks with backdrop-filter", () => { ... });
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run geometry OverlayLayer`
Expected: FAIL — modules not found.

- [ ] **Step 3: Implement** `geometry.ts` (using the mapping from Task 6) and `OverlayLayer.tsx`.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run geometry OverlayLayer`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor/preview tests/ui/features/editor
git commit -m "feat(editor): add preview stage geometry and draggable clamped overlays"
```

---

## Task 11: A/V sync, media loading with proxy fallback, and JASSUB subtitles

**Files:**
- Create: `apps/desktop/src/features/editor/preview/sync.ts`, `useMediaUrl.ts`, `useDraftAss.ts`, `SubtitleLayer.tsx`, `VideoCanvas.tsx`, `apps/desktop/scripts/copy-jassub.mjs`
- Modify: `apps/desktop/package.json` (dependency `jassub` pinned exactly; `predev`/`prebuild`: `node scripts/copy-jassub.mjs`)
- Test: `tests/ui/features/editor/sync.test.ts`, `VideoCanvas.test.tsx`, `SubtitleLayer.test.tsx`

**Interfaces:**
- Consumes: `requestMediaUrl` (M1), `ApiLike` (M6), `PreviewManifest`, `PreviewAssResponse`, `StageLayout`/`computeStageLayout`, `SourceOverlay`/`OutputOverlay` (Task 10), `EditorDraft` (Task 7).
- Produces:

```ts
// sync.ts
export const DRIFT_THRESHOLD_MS = 80;
export const DRIFT_CHECK_INTERVAL_MS = 250;
export interface MediaLike {
  currentTime: number; playbackRate: number; paused: boolean; preservesPitch: boolean; volume: number; muted: boolean;
  play(): Promise<void>; pause(): void;
  addEventListener(type: string, cb: () => void): void; removeEventListener(type: string, cb: () => void): void;
}
export class AvSync {
  constructor(master: MediaLike, opts?: { setInterval?: typeof setInterval; clearInterval?: typeof clearInterval });
  addSlave(el: MediaLike): () => void;
  setRate(rate: number): void;          // master and slaves; preservesPitch = true on all
  check(): void;                        // drift > 80 ms (strictly greater) -> slave.currentTime = master.currentTime
  dispose(): void;
}
export function previewVolume(v: number): number;   // clamps 0–2 to HTMLMediaElement 0–1

// useMediaUrl.ts
export function useMediaUrl(projectId: string, artifactId: string | null): { url: string | null; error: Error | null; renew(): Promise<string | null> };

// useDraftAss.ts
export const DRAFT_ASS_DEBOUNCE_MS = 300;
export function useDraftAss(api: ApiLike, projectId: string, sourceId: string, draft: EditorDraft | null,
  initial: { ass: string | null; geometry: PreviewGeometry | null }): { ass: string | null; geometry: PreviewGeometry | null; outdated: boolean };

// SubtitleLayer.tsx
export interface SubtitleRenderer { setTrack(ass: string): void; setTime(paused: boolean, timeS: number, rate: number): void; resize(w: number, h: number): void; destroy(): void }
export type CreateSubtitleRenderer = (canvas: HTMLCanvasElement, opts: { ass: string; fonts: Record<string, string>; fallbackFont: string }) => SubtitleRenderer;
export const createJassubRenderer: CreateSubtitleRenderer;      // new JASSUB({ canvas, subContent, workerUrl: "/jassub/jassub-worker.js", wasmUrl: "/jassub/jassub-worker.wasm", availableFonts, fallbackFont })
export function SubtitleLayer(props: { ass: string | null; fonts: Record<string, string>; fallbackFont: string; video: HTMLVideoElement | null;
  box: Box; createRenderer?: CreateSubtitleRenderer }): JSX.Element;

// VideoCanvas.tsx
export interface VideoCanvasHandle { seek(ms: number): void; play(): void; pause(): void; currentMs(): number }
export interface VideoCanvasProps {
  projectId: string; manifest: Schemas["PreviewManifest"]; draft: EditorDraft; ass: string | null; geometry: Schemas["PreviewGeometry"] | null;
  mode: StageMode; renderedArtifactId: string | null;    // non-null: plain playback of a preview render, rate 1, no overlays
  selectedOverlayId: string | null; onSelectOverlay(id: string | null): void;
  onMaskChange(m: Schemas["Mask"], key: string): void; onWatermarkChange(w: Schemas["Watermark"], key: string): void;
  onTime(ms: number): void; createRenderer?: CreateSubtitleRenderer;
}
export const VideoCanvas: React.ForwardRefExoticComponent<VideoCanvasProps & React.RefAttributes<VideoCanvasHandle>>;
```

AvSync event wiring (master → every slave): `play`/`playing` → set the time, then `play()`. `pause` → `pause()`. `seeking` → `pause()`. `seeked` → set the time, then `play()` if the master is not paused. `waiting` → `pause()`. `ratechange` → copy `playbackRate`. `check()` runs every 250 ms while playing.

Slaves: the voice-track `<audio>` when `manifest.voice_track.artifact_id` is set (shown as "Voice (stale)" when stale). For `music_mode` `background_only`/`background_plus_vocals`, the background stem (and the vocals stem at `vocals_volume`) is added and the video is muted. For `original`, the video audio is played at `original_volume`. With no voice track, show a visible "Voice preview unavailable" badge and do not add an audio slave.

Volumes above 1.0 are capped by `previewVolume`, and the approximation notice says so. Rate = `draft.render_spec.transform.speed`.

Media: `playback` URL first. On a video `error`, (1) call `renew()` once and resume at the remembered time (for a ticket expiry). (2) If that fails and `proxy_media` exists and is not in use, switch to it. (3) Otherwise show "This video cannot play in the preview; a proxy is required". If `playback` is null, show "Media missing".

`SubtitleLayer` drives `setTime` from `requestVideoFrameCallback` (with a `requestAnimationFrame` fallback). The `fonts` map holds lower-cased family → URL: bundled fonts as `/fonts/<bundled_file>`, and artifact fonts through `requestMediaUrl`. It calls `setTrack` whenever `ass` changes and `destroy` on unmount.

`useDraftAss` debounces 300 ms after `segments`/`subtitle_style`/`transform` change. It posts `{segments, subtitle_style, transform}` to `/sources/{id}/preview/ass` with an `AbortSignal` and ignores out-of-order responses. On error it keeps the last ASS and sets `outdated`.

Layer stack inside the stage: video + `SourceOverlay` (source layer) → `SubtitleLayer` canvas sized to `stage` → `OutputOverlay`.

- [ ] **Step 1: Write the failing tests**

```ts
// sync.test.ts  (FakeMedia implements MediaLike with dispatch(type))
it("resyncs voice after ratechange, buffering and seek; threshold is 80 ms", async () => {
  const v = new FakeMedia(), a = new FakeMedia(); const s = new AvSync(v); s.addSlave(a);
  v.currentTime = 10; v.paused = false; v.dispatch("play"); expect(a.currentTime).toBe(10); expect(a.play).toHaveBeenCalled();
  s.setRate(1.5); expect([v.playbackRate, a.playbackRate, a.preservesPitch]).toEqual([1.5, 1.5, true]);
  v.playbackRate = 0.75; v.dispatch("ratechange"); expect(a.playbackRate).toBe(0.75);
  v.dispatch("waiting"); expect(a.pause).toHaveBeenCalled();
  v.currentTime = 12; v.dispatch("playing"); expect(a.currentTime).toBe(12);
  v.currentTime = 30; v.dispatch("seeking"); v.dispatch("seeked"); expect(a.currentTime).toBe(30);
  a.currentTime = 30.079; s.check(); expect(a.currentTime).toBe(30.079);
  a.currentTime = 30.081; s.check(); expect(a.currentTime).toBe(30);
});
it("dispose removes listeners and stops the interval", () => { ... });
it("previewVolume caps at 1 and floors at 0", () => { expect([previewVolume(1.6), previewVolume(-1), previewVolume(0.4)]).toEqual([1, 0, 0.4]); });

// VideoCanvas.test.tsx  (requestMediaUrl mocked; JSDOM media elements stubbed)
it("plays the proxy when present and adds the voice track as a slave", ...);
it("shows 'Voice preview unavailable' when the manifest has no voice track", ...);
it("renews the media URL once on error and resumes at the remembered time", ...);
it("falls back from source to proxy when the source cannot play", ...);
it("mutes video audio and slaves the background stem for background_only", ...);
it("sets playbackRate to the draft speed and keeps watermarks outside the mirrored layer", ...);
it("plays a rendered preview without overlays at rate 1", ...);

// SubtitleLayer.test.tsx  (fake CreateSubtitleRenderer)
it("creates one renderer, updates the track when ass changes and destroys on unmount", ...);
it("passes bundled and artifact font URLs keyed by lower-cased family", ...);
it("useDraftAss debounces 300 ms, ignores stale responses and keeps the last ASS on error", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run sync VideoCanvas SubtitleLayer`
Expected: FAIL — modules not found.

- [ ] **Step 3: Implement** the modules, `copy-jassub.mjs` (copies `node_modules/jassub/dist/jassub-worker.js`, `.wasm` and `default.woff2` into `public/jassub/`, and creates the directory if missing) and the package.json changes. Run `pnpm install`.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test -- features/editor && pnpm --filter desktop typecheck`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor/preview apps/desktop/scripts/copy-jassub.mjs apps/desktop/package.json pnpm-lock.yaml tests/ui/features/editor
git commit -m "feat(editor): add source-time A/V sync, proxy fallback and JASSUB subtitle layer"
```

---

## Task 12: Virtualized subtitle timeline and subtitle inspector

**Files:**
- Create: `apps/desktop/src/features/editor/SubtitleTimeline.tsx`, `apps/desktop/src/features/editor/SubtitleInspector.tsx`
- Test: `tests/ui/features/editor/SubtitleTimeline.test.tsx`, `tests/ui/features/editor/SubtitleInspector.test.tsx`

**Interfaces:**
- Consumes: store (Task 9), model functions (Task 7), markers (Task 9), `actions.ts`, `requestMediaUrl`, `VideoCanvasHandle` (Task 11).
- Produces:

```ts
export const ROW_HEIGHT = 56;
export function virtualRange(scrollTop: number, viewportHeight: number, rowHeight: number, count: number, overscan?: number): { start: number; end: number };  // end exclusive, overscan default 5
export function formatTimecode(ms: number): string;          // "mm:ss.mmm", hours as "h:mm:ss.mmm"
export function parseTimecode(s: string): number | null;     // inverse; null on invalid
export function SubtitleTimeline(props: { store: StoreApi<EditorStoreState>; currentMs: number; follow: boolean; onSeek(ms: number): void }): JSX.Element;
export function SubtitleInspector(props: { store: StoreApi<EditorStoreState>; api: ApiLike; projectId: string; sourceId: string;
  player: React.RefObject<VideoCanvasHandle>; currentMs: number }): JSX.Element;
```

Timeline: `role="listbox"` with `aria-activedescendant`. Rows are `role="option"` with `aria-selected`, and only `virtualRange` rows are in the DOM, inside a spacer of height `count * ROW_HEIGHT`. Each row shows the timecodes, the translated text (or the source text dimmed when untranslated) and marker chips. Keys: ArrowUp/ArrowDown move the selection and seek to its start, Home/End jump to the first/last row, and Enter focuses the inspector's translated-text field. With `follow` on, the row containing `currentMs` is scrolled into view.

Inspector, for the selected segment: textareas for translated text (primary) and source text. Typing uses coalesce key `text:<id>:<field>`. Shift+Enter or the "Line break" button inserts `\n` at the caret. Start/end fields use `parseTimecode`, with "Set to playhead" buttons. Invalid input shows an inline error and is not applied.
- "Split at playhead" opens an inline split editor prefilled with `proposeSplitText` at fraction `(currentMs - start)/(end - start)`, for both texts. It is disabled unless start < playhead < end.
- "Merge with next" and "Delete" are also available.
- A `voice_enabled` toggle, and "Approve" (`review_status = "approved"`).
- "Play voice": plays the segment's ready voice artifact in its own `<audio>` through `requestMediaUrl`. It is disabled, with the reason shown, when the voice state is not `ready`.
- "Re-translate with new context": shown for `context_stale`/`stale` segments; calls `retranslateWithNewContext`. A bulk button handles all context-stale segments.
- "Regenerate voice": shown for `voice_missing`/`voice_stale`.
- A Style section edits `SubtitleStyle`: font (bundled families plus project font assets), size 8–200, primary/outline colors (`#RRGGBBAA`), outline, shadow, alignment 1–9 (3×3 grid) and margins. Out-of-range input is rejected inline.

Action conflicts show the store's conflict dialog. Action success shows "Job queued".

- [ ] **Step 1: Write the failing tests**

```ts
// SubtitleTimeline.test.tsx
it("virtualRange returns the visible window plus overscan", () => {
  expect(virtualRange(0, 560, 56, 5000)).toEqual({ start: 0, end: 15 });
  expect(virtualRange(56 * 1000, 560, 56, 5000)).toEqual({ start: 995, end: 1015 });
  expect(virtualRange(56 * 4995, 560, 56, 5000)).toEqual({ start: 4990, end: 5000 });
});
it("renders only visible rows for 5000 segments", () => {
  render(<SubtitleTimeline store={storeWith(5000)} currentMs={0} follow={false} onSeek={vi.fn()} />);
  expect(screen.getAllByRole("option").length).toBeLessThanOrEqual(30);
});
it("supports keyboard navigation with aria-activedescendant and seeks", async () => { ... });  // ArrowDown x2 -> option 2 selected, onSeek(start of 2)
it("shows context_stale and unsaved chips", ...);
it("formats and parses timecodes", () => { expect(formatTimecode(61_005)).toBe("01:01.005"); expect(parseTimecode("01:01.005")).toBe(61_005); expect(parseTimecode("1:61")).toBeNull(); });

// SubtitleInspector.test.tsx
it("coalesces typing into one undo step", async () => { ... });            // type "abc" -> undo once restores original
it("inserts a line break with Shift+Enter", async () => { ... });
it("split at playhead creates two segments with proposed text parts in one atomic save", async () => {
  // playhead 500 in a(0-1000) -> confirm -> save -> persistence.save received one split command with left/right parts
});
it("merge with next then save sends one merge command", async () => { ... });
it("disables Play voice with a reason when the voice is stale", ...);
it("Approve on a needs_review segment saves a review_status-only patch and clears the marker", async () => {
  // segment a has review_status "needs_review" (needs_review chip shown); click "Approve" -> save ->
  // persistence.save received commands [{op: "patch", id: "a", review_status: "approved"}]; returned state has no needs_review chip
});
it("re-translate with new context saves the dirty draft first then posts the segment ids", async () => { ... });
it("rejects font size 201 inline without changing the draft", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop test -- features/editor/Subtitle`
Expected: FAIL — modules not found.

- [ ] **Step 3: Implement** both components.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test -- features/editor`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/editor tests/ui/features/editor
git commit -m "feat(editor): add virtualized subtitle timeline and subtitle inspector"
```

---

## Task 13: Overlay/audio inspectors, approximation notice, EditorPage and end-to-end checks

**Files:**
- Create: `apps/desktop/src/features/editor/OverlayInspector.tsx`, `AudioInspector.tsx`, `ApproximationNotice.tsx`, `EditorPage.tsx`
- Test: `tests/ui/features/editor/OverlayInspector.test.tsx`, `AudioInspector.test.tsx`, `EditorPage.test.tsx`

**Interfaces:**
- Consumes: everything above; `api.postForm` for `POST /projects/{project_id}/assets` (M2); `renderPreview` (Task 9).
- Produces (for M6's router):

```ts
// Import EditorEventSource from M6 sync-context; route adapter obtains useEditorEvents().
export function EditorPage(props: { api: ApiLike; projectId: string; sourceId: string; events: EditorEventSource }): JSX.Element;
```

- **OverlayInspector**:
  - Masks: list, "Add mask" (default `{x:0.1,y:0.8,width:0.8,height:0.12}`, blur 20), mode blur/solid, blur radius 1–100, fill color, enabled, delete.
  - Watermarks: list, "Add text" and "Add image". "Add image" opens a file picker (`accept="image/png,image/jpeg,image/webp"`), then `postForm` with `FormData.append("kind", "watermark")` and `append("file", file)` → Artifact. The asset list can also be reused. Each watermark has opacity 0–1, enabled and delete.
  - Crop preset select (`original`, `9:16`, `16:9`, `1:1`, `4:5`, `custom`). `custom` switches the stage to source mode, where the crop rect has handles.
  - A mirror toggle, and speed 0.5–2.0 (step 0.05) with the readout "Output duration ≈ mm:ss" (= duration_ms / speed).
- **AudioInspector**:
  - Music mode. The separated modes are disabled with the reason "Requires separated audio" unless `dependencies.separation !== "missing"`.
  - Original and voice volume 0–2. Vocals volume 0–1, shown only for `background_plus_vocals`.
  - A "Voice & translation" section edits `localization_settings`: voice provider/model/voice ID, a glossary table, and fitting (max_speed 1.0–1.5, allow_gap_borrow, auto_shorten). A hint names what each change invalidates (voice → all voice; glossary/profile → all translations; fitting → voice assembly).
- **ApproximationNotice**: always visible. Text: "Preview is approximate: subtitle typography, blur, volume above 100% and audio tempo can differ from the final video. Render a preview to check." It shows the `preview_render` state (`none`/`current`/`stale`, with the job state while queued or running). "Render preview" calls `renderPreview`. "Play rendered preview" (when an `artifact_id` exists) toggles `renderedArtifactId` in VideoCanvas.
- **EditorPage** layout: toolbar (Save with dirty state, Undo, Redo, output status chips, conflict/serverAhead banners) → stage (VideoCanvas + transport controls) → timeline → inspector tabs (Subtitles, Overlays, Audio).
  - The DOM order matches that focus order.
  - Shortcuts (Mod = Cmd on macOS, Ctrl elsewhere): Mod+S save, Mod+Z undo, Mod+Shift+Z and Mod+Y redo. Space plays/pauses, but not when focus is in a text input. Delete deletes the selected segment only when focus is in the timeline.
  - The conflict dialog offers "Reload latest (discards my changes)" (confirm) and "Copy my changes", which writes `copyDraftText()` to the clipboard. The draft stays until the user reloads.
  - M6's editor route adapter obtains `api`, projectId, sourceId and `useEditorEvents()`, passes them to EditorPage, and subscribes/unsubscribes on route/engine generation changes. EditorPage forwards nullable source_video_id events to the store filter; no assumed job lookup is required (R24/R29).
  - Load order: GET `/editor` and GET `/preview` in parallel, then render. Terminal job events refetch both through the independent derived-resource refresh described in Task 9; completion at equal editor_revision updates voice and rendered-preview controls.

- [ ] **Step 1: Write the failing tests**

```ts
// OverlayInspector.test.tsx
it("adds a solid mask and edits its fill", ...);
it("imports an image watermark through POST /projects/{id}/assets and selects it", ...);   // postForm called with FormData containing "kind" === "watermark" and "file"
it("custom crop switches the stage to source mode", ...);
it("speed slider bounds 0.5..2.0 and shows output duration", ...);   // duration 10 000 ms at 2.0 -> "00:05.000"

// AudioInspector.test.tsx
it("disables separated music modes when separation is missing", ...);
it("shows vocals volume only for background_plus_vocals", ...);
it("marks localization dirty and includes it in the save request", ...);

// EditorPage.test.tsx  (fake ApiLike, fake events, fake renderer)
// Include compile-only wiring: const api: ApiLike = useApi(); <EditorPage api={api} ... />;
// Editor API helpers consume only ApiLike methods; no ApiClient.request requirement or casts at the route boundary.
it("has focus order toolbar → stage → timeline → inspector", async () => {
  render(<EditorPage {...props} />); await screen.findByRole("listbox");
  const order = [];
  for (let i = 0; i < 4; i++) { await userEvent.tab(); order.push(regionOf(document.activeElement)); }
  expect(dedupe(order)).toEqual(["toolbar", "stage", "timeline", "inspector"]);
});
it("Mod+S saves, Mod+Z undoes, Space toggles play outside inputs only", async () => { ... });
it("keeps the draft and offers reload or copy on conflict", async () => {
  // PUT -> 409 {details:{current_revision: 9}}; dialog visible; edited text still in inspector; "Copy my changes" writes clipboard text containing the edit
});
it("a dirty draft blocks render preview until saved; a conflict blocks it entirely", async () => { ... });  // POST /preview-render never called on conflict
it("refetches after a completed translate event when clean and shows a banner when dirty", async () => { ... });
it("combined crop + mirror + mask + watermark + speed preview aligns with the renderer geometry", async () => {
  // manifest geometry from geometry_cases.json "landscape_916_mirror"; mask center and watermark box in the DOM
  // (getBoundingClientRect, stubbed layout) equal the golden output_px within 1 px; video playbackRate == 2
});
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run OverlayInspector AudioInspector EditorPage`
Expected: FAIL — modules not found.

- [ ] **Step 3: Implement** the four components.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop test && pnpm --filter desktop typecheck && pnpm --filter desktop lint && uv run pytest tests/engine/editor -v`
Expected: all passed.

- [ ] **Step 5: Manual WebView check (Mac now, Windows by the user)**

Run: `pnpm --filter desktop tauri dev` with a project containing a short fixture source, its proxy, a voice track and 9:16 + mirror + one mask + one watermark.
Expected: playback and seeking to 3 points work. Voice stays aligned after rate 0.5 → 2.0 changes. JASSUB text matches a frame of `POST /preview-render` output in position and line breaks. The mask covers the burned-in Chinese subtitle. Record the observations (or "blocked"/"unverified" for Windows) in `docs/phase-1-acceptance-report.md` under "Editor preview". Never mark an unrun check as passed.

- [ ] **Step 6: Final verification**

Run: `make check`
Expected: ruff, mypy, pytest, tsc, eslint, vitest and cargo test all pass. `git diff --exit-code apps/desktop/src/lib/api` is clean.

- [ ] **Step 7: Commit**

```bash
git add apps/desktop/src/features/editor tests/ui/features/editor docs/phase-1-acceptance-report.md
git commit -m "feat(editor): add overlay/audio inspectors, approximation notice and EditorPage"
```

---

## Self-review

1. **Spec coverage.**
   - Backend routes: GET/PUT /editor → Tasks 4–5; GET /preview → Task 6.
   - Command logic: create/patch/split/merge/delete → Task 2. RenderSpec and asset validation → Task 5. Optional localization_settings → Tasks 3 and 5. Interval, non-overlap and split-inside checks → Task 2. Invalidation, including context_stale in the old and new ordering → Task 3. A single CAS through `cas_editor_revision` → Task 5. ID map → Tasks 2 and 5. The canonical Task 2 command-level atomic test → `test_atomic_editor_save_with_one_invalid_command_rolls_back_everything`.
   - Canonical Task 10: schema_version 1 and migration → Task 7. Immutable updates → Task 7. Bounded, coalescing undo/redo → Task 8. Atomic save, conflict that keeps the draft, dirty-save before render/TTS, stale markers → Task 9. The canonical test list (round-trip, invalid values, undo/redo, conflict after a background translation, schema migration) is covered by Tasks 5, 7, 8 and 9.
   - Canonical Task 11: manifest + media URLs + proxy fallback → Task 11. Coordinate spaces and transform order → Tasks 6 and 10. JASSUB with the same ASS and pinned fonts → Tasks 6 and 11. A/V sync with 80 ms resync and rate → Task 11. Virtualized timeline → Task 12. Text/timing/split/merge/line-break/style, per-segment audio preview and re-translate → Task 12. Masks with clamping and watermark layers → Tasks 10 and 13. Crop/mirror/speed/music mode/volumes → Task 13. Approximation notice with preview-render → Task 13. Canonical tests (keyboard, focus order, drag clamping, atomic split/merge/save, conflict draft, rate change, A/V resync, combined transform alignment) → Tasks 10–13. Real WebView seek → the manual step in Task 13.
2. **Step scan.** Every code step names its file, signatures and pinned values. Algorithm blocks appear only for the save transaction order, the context rule and the point mapping.
3. **Type consistency.**
   - `EditorSaveRequest`, `EditorSaveResponse`, `EditorState`, `PreviewManifest` and `PreviewGeometry` are used with the same fields in Python (Tasks 2/4/5/6) and in TS through the generated schema.
   - `apply_segment_commands` → `CommandResult` → `plan_invalidations` → `save_editor_draft` names match.
   - `ensureSaved()` returns `{editorRevision,idMap}`; actions remap captured target IDs and post `editorRevision` as expected_editor_revision.
   - `StageLayout`/`PreviewGeometry` are shared by Tasks 10, 11 and 13.
4. **Review Focus.** There are five items, each pinned by a named test in Task 3, 9, 10 or 11.
5. **Proportion.** Code blocks are tests, signatures and three short algorithm sketches. There are no component or function bodies.

## Contradictions and gaps found (decision taken)

1. **Ownership of GET /sources/{id}/preview.** The M1 plan (`2026-12-11-phase-1-m1-foundation.md:1848`, the `render.py` row) conflicts with the canonical plan (`full-implementation.md:489`, which assigns it to M7). Decision: M7 implements it in `routes/editor.py`.
2. **Render interfaces (resolved by R11).** M7 imports M5's exports from `frameflow.media.render`: `serialize_ass(segments, style, *, play_res, font_family=None)` (source-time), the flat `RenderGeometry` with `resolve_render_geometry(source_width, source_height, transform, *, preview=False)`, `BundledFont`/`BUNDLED_FONTS`/`DEFAULT_FONT_FAMILY`/`bundled_font_path`, and M1's `SnapshotSegment`. It also imports `get_render_job_input` from `frameflow.services.render`. The ASS font rule matches M5's materialize step, which omits `font_family`, giving `style.font_family or DEFAULT_FONT_FAMILY`. Nothing remains open here.
3. **Preview of unsaved edits.** The canonical plan says JASSUB uses "the same generated ASS file" (`:404`), but an unsaved draft has no generated file. Decision: add `POST /sources/{id}/preview/ass`, which runs M5's serializer on the draft.
4. **Voice-track staleness (resolved by R8).** M4 owns `source_voice_tracks` with `record_voice_track`/`mark_voice_track_stale`/`get_voice_track`. M7 has no migration (R13): its editor save calls `mark_voice_track_stale`, and its state/manifest read `get_voice_track`. Open: the import path follows M4's final module name (expected `frameflow/db/repositories/voice_tracks.py`).
5. **Linking a render job to its snapshot (resolved by R3).** M7 reads M5's `get_render_job_input(conn, job_id)` → `RenderJobInput(snapshot_id, purpose)`, which parses M3's `jobs.input_json`, and never uses `input_snapshot_hash`. A chain preview job whose `snapshot_id` is still `None` reports `none`.
6. **The context_stale rule (resolved by R9, with one M7-side wrapper).** M7 calls M4's `compute_context_stale_ids(before, after, n=CONTEXT_WINDOW_N)` and defines no radius of its own. M4's function counts only absent or text-changed IDs as changed, so a timing patch that reorders segments would mark nothing. M7 therefore suffixes moved IDs with distinct `#moved:before` and `#moved:after` keys, so their old and new positions count as changed, and it adds the moved segments themselves. The status is applied only to `complete` translations.
7. **Translation status of split/merge/created children** is unspecified. Decision: `complete` when the user supplied translated text, else `pending`; `review_status="edited"`.
8. **A profile/glossary change marks user-edited translations stale** (`:393`). Decision: follow the canonical text literally. Re-translation stays an explicit user action, so edits are never overwritten automatically.
9. **Separated music mode without stems.** The canonical plan says separated modes require ready artifacts (`:212`) but not whether the editor save rejects them. Decision: the save is allowed, the dependency is reported as `separation: missing`, and render rejects (M5).
10. **M1 fixture gap.** M1 uses the fixture `source_in_batch_with_active_set` (`m1:665`), but it is not in M1's fixture table (`m1:1857–1883`). Decision: M7 adds its own `make_active_set(batch=...)` in `tests/engine/editor/conftest.py` and does not depend on it.
11. **Possible ordinal uniqueness collisions.** M1 does not state whether `(extraction_id, ordinal)` is unique (`m1` Task 6). Decision: two-phase renumbering (offset by 1 000 000) so either schema works.
12. **Preview volume above 1.0.** The RenderSpec allows volumes up to 2 (`m1:366`), but HTMLMediaElement caps at 1, and Web Audio gain may be silenced for cross-origin asset-protocol media. Decision: cap in preview and say so in the approximation notice.
13. **Request bodies (resolved by R16).** M7 posts M4's `TranslateRequest`/`VoiceRequest` and M5's `RenderEnqueueRequest` exactly, using the generated TS types. M2 asset upload uses both kind="watermark" and file. M6 supplies the exported EditorEventSource/useEditorEvents route adapter (R29), and events carry nullable source_video_id (R24).
