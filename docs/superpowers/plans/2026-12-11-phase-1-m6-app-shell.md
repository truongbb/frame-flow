# FrameFlow Phase 1 — M6 Application Shell, Library, Batch Review and Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the React desktop UI around the M1 sidecar client: startup states, projects, presets, batch intake, batch review, source library, extraction setup, settings, and a revision-ordered sync engine for events. The editor screen is out of scope.

**Architecture:** One `AppProviders` tree holds four injectable bridges: sidecar, API factory, event connector and native. Tests replace these bridges with fakes. A `SidecarGate` overlays startup and failure states without unmounting the routes. A `SyncEngine` per sidecar connection follows the canonical reconnect protocol. It buffers events, GETs the authoritative state, applies only newer revisions, refetches on terminal or review events, and polls every 15 s while a batch is non-terminal. It writes into one Zustand revision store that all job and batch views read. Feature screens call the API only through typed wrappers in `features/<area>/api.ts`. Those wrappers use M1's `ApiClient` and the schema aliases in `src/lib/api/types.ts`.

**Tech Stack:** React 18 + TypeScript + Vite, Zustand, React Router 7 (`HashRouter`), CSS modules, `@tauri-apps/api`, `@tauri-apps/plugin-dialog`; Vitest + jsdom, React Testing Library, `@testing-library/user-event`, `@testing-library/jest-dom`; Rust (Tauri 2) for one added command, plus `tauri-plugin-opener`.

**Spec:** `docs/superpowers/plans/2026-12-11-phase-1-full-implementation.md` is the canonical contract. The relevant sections are "API contract", "Preview, media transport and events" (reconnect protocol), "Job state machine", "Contract amendments", "API route ownership" and Task 9. It is read together with `docs/superpowers/plans/2026-12-11-phase-1-m1-foundation.md` ("Shared interfaces for later milestones" → TypeScript and Rust conventions). `docs/frame-flow-phase-1-design.md` is background.

**Milestone mapping:** full-plan Task 9 → M6 Tasks 1–13. M6 adds no sidecar routes.

## Global Constraints

- Feature code calls the sidecar only through one `ApiClient` per sidecar connection (M1). It never builds `fetch` calls or headers itself. It keeps the token only in memory and never puts it in a URL, `localStorage` or logs.
- Wire payloads keep the server's snake_case field names, with no casing transform. Types come only from `src/lib/api/schema.d.ts` through the aliases in `src/lib/api/types.ts`.
- Every source/job request sends `X-FrameFlow-Project` through `RequestOptions.projectId`. App-wide routes (`/projects`, `/presets*`, `/settings/*`, `/tools*`, `/models*`, `/health`) send no project header.
- Revision rule: a job or batch update, whether from a GET, an event or a poll, is applied only if its revision is greater than the stored revision. There is one exception, defined in Task 3: an equal-revision GET may complete an entry that came from an event.
- Terminal or review job states are `completed`, `failed`, `cancelled` and `waiting_review`. Terminal batch statuses are `completed`, `failed` and `cancelled`. `needs_review` is not terminal, so polling continues.
- Poll interval is 15 000 ms. Reconnect backoff is 1 000, 2 000, 5 000 and then 10 000 ms, repeated.
- Media positions are integer milliseconds. Durations are displayed as `m:ss` (`h:mm:ss` for one hour or more).
- Rectangles are normalized `{x, y, width, height}` with a top-left origin. Values are finite, area is positive, and the rectangle lies inside the frame. Mask and extraction regions use the source frame. Watermarks use the output frame.
- `ExtractionConfig.sample_fps` is 0.5–5.0 (default 2.0) and `ocr_merge_gap_ms` is an integer ≥ 0 (default 750). A region is required for `ocr` and `hybrid`. Fitting `max_speed` is 1.0–1.5 (default 1.2). `auto_run_until` defaults to `preview_rendered`.
- Watermark uploads accept PNG, JPEG and WebP up to 20 MB. Font uploads accept TTF, OTF and TTC. The server stays authoritative, and the client check only gives early feedback.
- Confirmation dialogs appear only for destructive actions: delete preset, delete provider key and delete source cookies. Retry, cancel, render-ready and rollback have no confirmation. The only exception is the outcome-unknown acknowledgement.
- A provider key typed by the user exists only in the input's DOM value until it is submitted, and the input is then cleared. It is never written to a store, `localStorage` or console.
- The UI shows `ErrorEnvelope.message` and `field_errors`, never raw diagnostics. `diagnostic_id` is shown as copyable text.
- User-visible copy is English in phase 1. Vietnamese and Chinese source content is shown as-is.

## Review Focus

1. **Older GET response that resolves after a newer event.** If a GET resolves after an event for the same job, the event's newer state must remain. Pinned by `it("discards an older GET response that resolves after a newer event")` (Task 3).
2. **Terminal event that arrives while the initial GET is in flight.** Events arrive between the WebSocket `authenticated` message and the GET response. They must be buffered and applied after the GET, and a terminal event must still trigger the batch refetch. Pinned by `it("applies a terminal event buffered during the initial GET and refetches the batch")` (Task 3).
3. **Sidecar restart with a new port and token in the middle of a session.** The old socket must be closed and the old client never used again. The open project must be reloaded through the new connection, and tracked batches must be refetched. Pinned by `it("reopens the project with the new connection after a sidecar restart")` (Task 13).
4. **Outcome-unknown retry.** No retry request may be sent until the user checks the acknowledgement, and a double click must send exactly one request. Pinned by `it("does not send an outcome_unknown retry until the possible charge is acknowledged")` and `it("sends exactly one retry on double click")` (Task 5).
5. **Region drag past the frame edge, or a zero-area region.** The rectangle must be clamped inside the frame, and a rectangle with no area must never reach a save payload. Pinned by `it("clamps a drag past the frame edge and rejects a zero-area rectangle")` (Task 7).

---

## Additions to shared contract

M6 renames nothing and changes no signature from M1. It adds the following:

- **TypeScript `ApiClient.putForm<T>(path: string, form: FormData, opts?: Omit<RequestOptions, "body">): Promise<T>`** in `src/lib/api/client.ts`. It is needed for the multipart `PUT /settings/source-credentials/{platform}`. It uses the same auth, error mapping and project header as `postForm`.
- **TypeScript `ApiClient.getBlob(path: string, opts?: Omit<RequestOptions, "body">): Promise<Blob>`** in `src/lib/api/client.ts`. It is needed for `GET /presets/{preset_id}/assets/{asset_id}/content` (R15). That route uses API-token auth, so an `<img src>` cannot load it directly. The method sends the same headers and maps errors in the same way, but returns `response.blob()`.
- **Rust command `reveal_in_folder(project_id: String, rel_path: String) -> Result<(), String>`** in `commands.rs`, registered in `capabilities/default.json`, plus `media_scope::validate_reveal_target(project_root: &Path, rel_path: &str) -> Result<PathBuf, ScopeError>`. The command also adds the dependency `tauri-plugin-opener = "2"`, which is called from Rust only. No opener permission is granted to JavaScript.
- **`src/lib/api/types.ts`**: the single place that aliases `components["schemas"][…]`, using the owners' schema names exactly (R16).
- **For M7 (the editor) and later UI work:** `paths` and the `EditorRoutePlaceholder` slot in `src/app/routes.tsx`, `useApi()`, `useNative()`, `useSync()`, `useJob()`, `useBatch()`, `JobActions`, `RegionEditor`, `FramePicker` and `src/lib/geometry.ts`.
- **No new ErrorCode, DB column, migration or sidecar route.**

### Owner additions M6 relies on (beyond R15/R16)

1. **`SourceDetail.extraction_config: ExtractionConfig | None`** and 2. **`SourceDetail.pending_extraction: Extraction | None`**, both added by M3 to M2's `GET /sources/{source_id}` (M3 plan, Task 10, `build_extraction_view`; `pending_extraction` is the newest complete/no_content non-active extraction whose job is `waiting_review` with `EXTRACTION_REPLACEMENT_PENDING` or `EXTRACTION_NO_CONTENT`). They appear on the detail response only, not on list items. The extraction setup screen shows saved values and sends `expected_revision` from `extraction_config.revision` (`null` only when the field is `null`), and shows the replacement panel when `pending_extraction` is set.

### Consumed payloads (owners' schemas; M6 reads/sends exactly these)

| Route (owner) | Alias in `types.ts` → schema | Fields M6 uses |
|---|---|---|
| `GET /health` (M1) | `HealthResponse` | `app_version`, `api_version`, `ffmpeg_version`, `ytdlp_version`, `ocr`, `asr`, `separation`, `selected_encoder` |
| `GET/POST /projects`, `GET /projects/{id}` (M1) | `Project`, `ProjectCreate` | `id`, `name`, `root_path`, `created_at`; body `{name, root_path}`; errors `PROJECT_ROOT_INVALID` (`field_errors["body.root_path"]`), `DUPLICATE_PROJECT_ROOT` |
| `GET/POST /presets`, `GET/PUT/DELETE /presets/{id}` (M2) | `Preset`, `PresetValue`, `PresetUpdate` | All `Preset` fields from M1's `domain/preset.py`. POST takes a `PresetValue` and returns 201 `Preset`. PUT takes `PresetUpdate{expected_revision, value}` and returns 409 `REVISION_CONFLICT` with `details.current_revision`, or 422 with `field_errors["body.render_spec_defaults.watermarks.<i>.image_artifact_id"]` and similar. DELETE returns 204. No project header. |
| `POST /presets/{id}/assets` (M2) | `PresetAsset` | Multipart fields `kind` (`watermark`\|`font`) and `file`. Returns 201 `PresetAsset{id, owner_preset_id, kind, rel_path, sha256, size_bytes, created_at}`, or 422 `ASSET_INVALID`. |
| `GET /presets/{id}/assets/{asset_id}/content` (M2, R15) | — (bytes) | Image bytes fetched with `getBlob` and shown through `URL.createObjectURL` (revoked on unmount). |
| `POST /projects/{id}/batches` (M2) | `BatchCreate`, `SourceInput`, `BatchCreateResponse`, `IntakeItem` | The body is `{inputs: {kind: "url"\|"file", value}[], preset_id: string\|null}`, with 1–500 inputs. The response is 201 `{batch: Batch, items: IntakeItem{index, outcome: "created"\|"duplicate"\|"rejected", source_id, existing_source_id, error_code, message}[]}`. When every input is rejected the route returns 422 `VALIDATION_FAILED` with `details.items` (same item shape). |
| `GET /batches/{id}` (M2) | `BatchView`, `BatchSourceItem`, `SourceReviewModel` | `BatchView{batch: Batch, sources: BatchSourceItem{source: SourceVideo, review: SourceReviewModel}[]}`. `SourceReviewModel` has `state` (`pending`\|`processing`\|`ready`\|`needs_attention`\|`failed`), `reasons: string[]`, `job_id`, `job_kind`, `job_state` and `job_revision` (the chain frontier). From `Batch` M6 uses `id`, `status`, `revision`, `input_count`, `completed_count`, `failed_count` and `applied_preset?.name`. |
| `POST /batches/{id}/start` (M5) | `BatchStartResponse` | `{batch_id, batch_revision, status, started, skipped}`. M6 shows `skipped[].reason` and then refetches the batch. The route can return 409 `INVALID_STATE_TRANSITION`. |
| `POST /batches/{id}/render-ready` (M5) | `RenderReadyRequest`, `RenderReadyResponse` | The body is `{source_ids: null}`. The response is `{batch_id, results: {source_id, snapshot_id, job_id, error_code, affected_ids}[]}`. |
| `GET /projects/{id}/sources?limit=&cursor=&batch_id=&status=` (M2) | `SourcePage`, `SourceSummaryModel` | `SourcePage{items, next_cursor}`. `SourceSummaryModel` has `source: SourceVideo`, `review: SourceReviewModel`, `source_artifact_id`, `proxy_artifact_id`, `thumbnail_artifact_id` and `active_extraction_status`. Per R16 it also has `current_job: Job \| null` (latest non-terminal job) and `latest_render: {job_id, state, revision, snapshot_id} \| null`. `limit` is 1–200. |
| `GET /sources/{id}` (M2) | `SourceDetail` | The `SourceSummaryModel` fields plus `jobs: Job[]` (newest first), plus `extraction_config` and `pending_extraction` (owner additions above). |
| `PUT /sources/{id}/extraction-config` (M3) | `ExtractionConfigPut` → `ExtractionConfig` | The body is `{expected_revision: number\|null, mode, region, sample_fps, ocr_merge_gap_ms, asr_model_id, ocr_model_id}`. Errors: 409 `REVISION_CONFLICT` (`details.current_revision`) and 422 with `field_errors["body.region"\|"body.sample_fps"\|"body.asr_model_id"\|"body.ocr_model_id"]`. |
| `POST /sources/{id}/extract` (M3) | `StartExtractionRequest`, `StartExtractionResponse` | The body is `{config_revision, source_hash}` and the response is 202 `{job_id, extraction_id}`. Errors: 409 `REVISION_CONFLICT`, `SOURCE_HASH_MISMATCH`, `SOURCE_NOT_READY` and `MODEL_NOT_INSTALLED`. |
| `POST /sources/{id}/extractions/{eid}/activate` (M3) | `ActivateExtractionRequest`, `ActivateExtractionResponse` | The body is `{expected_active_extraction_id, expected_editor_revision, replace_edited}` and the response is `{source_video_id, active_extraction_id, editor_revision}`. |
| `GET /models`, `POST /models/{id}/install` (M3) | `ModelsResponse`, `ModelState`, `ModelInstallResponse` | `ModelsResponse{models}`. `ModelState` has `model_id`, `area` (`ocr`\|`asr`\|`separation`), `backend`, `version`, `size_bytes`, `license`, `default`, `status` (`installed`\|`not_installed`\|`corrupt`), `installed_at` and `install_job_id`. The install response is `{model_id, status: "installed"\|"installing", job_id}`, with HTTP 200 or 202. No project header. |
| `GET/PUT /settings/providers` (M4) | `ProviderSettingsResponse`, `ProviderSettingsView`, `ProviderSettingsPut`, `ProviderSettingsItem`, `AdapterCapabilities`, `VoiceOption` | GET returns `{providers: ProviderSettingsView[]}`. A `ProviderSettingsView` is a `ProviderSettingsItem{provider_id, role: "translation"\|"tts", adapter, model, options, unit_price, daily_cap}` plus `billing_unit`, `key_present`, `capabilities{role, billing_unit, option_keys, default_model, voices: {voice_id, label, gender}[], …}` and `usage_today`. PUT takes `{providers: ProviderSettingsItem[]}` as a full replacement and returns 422 with `field_errors["providers.<i>.<field>"]`. |
| `PUT/DELETE /settings/providers/{id}/credential` (M4) | `ProviderCredentialPut`, `ProviderCredentialState` | The PUT body is `{value}`. Both routes return `{provider_id, key_present}`. |
| `GET /settings/source-credentials`, `PUT/DELETE …/{platform}` (M2) | `SourceCredentialView` | Fields: `platform` (`bilibili`\|`douyin`), `present`, `kind`, `status`, `imported_at`, `last_success_at`, `last_failure_at` and `last_failure_code`. PUT is multipart with the field `file` and can return 422 `CREDENTIAL_INVALID`. DELETE returns 204. |
| `GET /tools`, `POST /tools/yt-dlp/update`, `POST /tools/yt-dlp/rollback` (M2) | `ToolsState`, `YtDlpState`, `ToolInstallView`, `JobAccepted` | `ToolsState{ytdlp: {active, previous: ToolInstallView{id, version, sha256, installed_at, is_active}\|null, installs, update_job: Job\|null}}`. Update returns 202 `{job_id}`. Rollback returns 200 `ToolsState`, or 409 `TOOL_UPDATE_IN_PROGRESS`/`TOOL_ROLLBACK_UNAVAILABLE`, or 502 `TOOL_SMOKE_TEST_FAILED`. |
| `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `POST /jobs/{id}/retry` (M5) | `JobView`, `RetryRequest` | `JobView` fields used: `id`, `project_id`, `source_video_id`, `kind`, `state`, `step`, `revision`, `error_code`, `error_class` and `snapshot_id`. The retry body is `{acknowledge_possible_charge}`. Errors: 409 `ACKNOWLEDGEMENT_REQUIRED` and `INVALID_STATE_TRANSITION`. |
| `WS /events` (M1) | `JobEvent` | `job_id`, `project_id`, `job_revision`, `batch_id`, `batch_revision`, `event_type`, `state`, `step`, `progress` and `message`. |

The sync store accepts a job snapshot as `JobLike = Pick<JobView, "id" | "project_id" | "source_video_id" | "kind" | "state" | "step" | "revision" | "error_code">`. Both M1's `Job` (inside `SourceSummaryModel` and `SourceDetail`) and M5's `JobView` satisfy it.

---

## File Structure

Paths are relative to the repository root `/Users/buibatruong/Documents/Projects/frame-flow`. Desktop sources are under `apps/desktop/src/`, and UI tests under `tests/ui/`.

**App shell (`src/app/`)**
- `App.tsx` (modify): renders `<AppProviders><SidecarGate><AppRouter/></SidecarGate></AppProviders>`.
- `providers.tsx`: `AppProviders` and the bridge contexts (`SidecarBridge`, `ApiFactory`, `EventConnector`, `NativeBridge`).
- `SidecarGate.tsx`: startup, unavailable, incompatible and shutting-down overlays, plus restart.
- `routes.tsx`: `AppRouter`, `paths`, and the `EditorRoutePlaceholder` slot for M7.
- `AppShell.tsx`: navigation (Projects, Presets, Settings), the current project name and the sync status badge.

**Lib (`src/lib/`)**
- `api/client.ts` (modify): adds `putForm`.
- `api/types.ts`: schema aliases.
- `api/context.tsx`: `ApiProvider`, `useApi()`.
- `connection-store.ts`: Zustand store for `{ sidecar, connection, api, generation }`.
- `native.ts`: the default `NativeBridge` (dialog plugin, `reveal_in_folder`, M1 `requestMediaUrl`).
- `geometry.ts`: normalized rectangle math.
- `use-resource.ts`: `useResource(loader, deps)`, a load/error/reload hook.
- `format.ts`: `formatDurationMs`, `formatBytes` and `formatUtc`.
- `ui/RegionEditor.tsx`, `ui/FramePicker.tsx`, `ui/ConfirmDialog.tsx`, `ui/ErrorBanner.tsx`, `ui/FieldErrors.tsx`.

**Features**
- `features/jobs/sync-store.ts`: the revision store.
- `features/jobs/sync-engine.ts`: `SyncEngine`, which runs the reconnect protocol.
- `features/jobs/sync-context.tsx`: `SyncProvider`, `useSync`, `useJob`, `useBatch`, `useTrackBatch`.
- `features/jobs/states.ts`: terminal state sets and attention-reason copy.
- `features/jobs/api.ts`: `getJob`, `cancelJob`, `retryJob`, `getBatch`, `startBatch` and `renderReady`.
- `features/jobs/JobActions.tsx` and `features/jobs/RetryDialog.tsx`.
- `features/jobs/BatchReviewPage.tsx`.
- `features/projects/api.ts`, `recent.ts`, `project-store.ts`, `ProjectsPage.tsx`, `CreateProjectDialog.tsx` and `ProjectRoute.tsx`.
- `features/sources/api.ts`, `LibraryPage.tsx`, `SourceCard.tsx`, `BatchIntakePage.tsx`, `intake-rows.ts`, `ExtractionSetupPage.tsx` and `extraction-form.ts`.
- `features/presets/api.ts`, `preset-form.ts`, `PresetsPage.tsx`, `PresetEditor.tsx`, `GlossaryEditor.tsx` and `PresetAssetField.tsx`.
- `features/settings/api.ts`, `provider-form.ts`, `SettingsPage.tsx`, `ProvidersSection.tsx`, `SourceCredentialsSection.tsx`, `ToolsSection.tsx`, `ModelsSection.tsx`, `PendingChargesSection.tsx` and `AboutSection.tsx`.

**Rust (`apps/desktop/src-tauri/`)**
- `src/media_scope.rs` (modify): adds `validate_reveal_target`.
- `src/commands.rs` (modify): adds `reveal_in_folder`.
- `src/lib.rs` (modify): registers the command.
- `capabilities/default.json` (modify): allows `reveal_in_folder`.
- `Cargo.toml` (modify): adds `tauri-plugin-opener`.

**Config**
- `apps/desktop/package.json` (modify): dependencies.
- `apps/desktop/vitest.config.ts` (modify): `setupFiles`.

**Tests (`tests/ui/`)**
- `setup.ts`: jest-dom, `localStorage` reset and `getBoundingClientRect` helper.
- `support/mock-api.ts`, `support/fake-events.ts`, `support/fake-sidecar.ts`, `support/fake-native.ts`, `support/fixtures.ts` and `support/render-app.tsx`.
- `lib/api/client-put-form.test.ts`, `lib/geometry.test.ts`, `lib/ui/region-editor.test.tsx`.
- `app/sidecar-gate.test.tsx`.
- `features/jobs/sync-store.test.ts`, `features/jobs/sync-engine.test.ts`, `features/jobs/job-actions.test.tsx`, `features/jobs/batch-review.test.tsx`.
- `features/projects/projects.test.tsx`.
- `features/sources/library.test.tsx`, `features/sources/intake.test.tsx`, `features/sources/extraction-setup.test.tsx`.
- `features/presets/preset-form.test.ts`, `features/presets/preset-editor.test.tsx`.
- `features/settings/*.test.tsx`.
- `integration/reload-and-restart.test.tsx`.

---

## Task 1: UI test harness, bridges, `putForm`/`getBlob` and API aliases

**Files:**
- Modify: `apps/desktop/package.json`, `apps/desktop/vitest.config.ts`, `apps/desktop/src/lib/api/client.ts`
- Create: `src/app/providers.tsx`, `src/lib/api/types.ts`, `src/lib/api/context.tsx`, `src/lib/native.ts`, `src/lib/use-resource.ts`, `src/lib/format.ts`
- Create: `tests/ui/setup.ts`, `tests/ui/support/{mock-api,fake-events,fake-sidecar,fake-native,fixtures,render-app}.ts(x)`
- Test: `tests/ui/lib/api/client-put-form.test.ts`, `tests/ui/lib/format.test.ts`, `tests/ui/support/mock-api.test.ts`

**Interfaces:**
- Consumes: M1 `ApiClient`, `ApiError`, `isApiError`, `getSidecarConnection`, `onSidecarState`, `restartSidecar`, `connectEventStream`, `requestMediaUrl` and `components` from `schema.d.ts`.
- Produces:

```ts
// src/app/providers.tsx
export interface SidecarBridge {
  getConnection(): Promise<SidecarConnection>;
  onState(cb: (s: SidecarState) => void): Promise<() => void>;
  restart(): Promise<SidecarState>;
}
export type ApiLike = Pick<ApiClient, "get" | "post" | "put" | "delete" | "postForm" | "putForm" | "getBlob">;
export type ApiFactory = (conn: Pick<SidecarConnection, "base_url" | "token">) => ApiLike;
export type EventConnector = typeof connectEventStream;
export interface NativeBridge {
  pickDirectory(): Promise<string | null>;
  pickVideoFiles(): Promise<string[]>;
  revealInFolder(projectId: string, relPath: string): Promise<void>;
  requestMediaUrl(projectId: string, artifactId: string): Promise<string>;
}
export interface AppProvidersProps {
  sidecar?: SidecarBridge; createApi?: ApiFactory; connectEvents?: EventConnector; native?: NativeBridge;
  pollIntervalMs?: number; children: React.ReactNode;
}
export function AppProviders(props: AppProvidersProps): JSX.Element;
export function useNative(): NativeBridge;
// src/lib/api/context.tsx
export function useApi(): ApiLike;               // throws if the sidecar is not ready
// src/lib/use-resource.ts
export function useResource<T>(load: () => Promise<T>, deps: unknown[]):
  { data: T | undefined; error: ApiError | null; loading: boolean; reload(): Promise<void>; setData(d: T): void };
// src/lib/format.ts
export function formatDurationMs(ms: number | null): string;   // null -> "—"; 65_000 -> "1:05"; 3_725_000 -> "1:02:05"
export function formatBytes(n: number): string;                  // 1_572_864 -> "1.5 MB"
// src/lib/api/types.ts — one `export type X = components["schemas"]["X"]` for every schema named in "Consumed payloads"
// (owner names verbatim: BatchView, BatchSourceItem, SourceReviewModel, SourcePage, SourceSummaryModel, SourceDetail,
// JobView, ModelState, ProviderSettingsView, …), plus Job, JobEvent, JobState, BatchStatus, ExtractionMode,
// ExtractionStatus, Platform, NormalizedRect, ErrorEnvelope and
export type JobLike = Pick<JobView, "id" | "project_id" | "source_video_id" | "kind" | "state" | "step" | "revision" | "error_code">;
```

Test support (used by every later task):

```ts
// tests/ui/support/mock-api.ts
export interface MockApi extends ApiLike {
  on(method: HttpMethod, path: string, reply: unknown | ((body: unknown, opts?: RequestOptions) => unknown)): MockApi;
  fail(method: HttpMethod, path: string, err: { status: number; code: string; message?: string;
       field_errors?: Record<string, string[]>; details?: Record<string, unknown> }): MockApi;
  defer(method: HttpMethod, path: string): { resolve(v: unknown): void; reject(e: unknown): void };
  calls: { method: HttpMethod; path: string; body?: unknown; projectId?: string }[];
}
export function createMockApi(): MockApi;     // an unmatched call rejects with Error("unmocked GET /x"); path match includes query string
// tests/ui/support/fake-events.ts
export function createFakeEvents(): { connect: EventConnector; sockets: FakeSocket[] };
// FakeSocket: { conn; handlers; closed: boolean; authenticate(seq?: number): void; emit(e: Partial<JobEvent>): void; drop(code: number): void }
// tests/ui/support/fake-sidecar.ts
export function createFakeSidecar(initial: SidecarState, conn?: Partial<SidecarConnection>):
  SidecarBridge & { setState(s: SidecarState, conn?: Partial<SidecarConnection>): void; restartCalls: number };
// tests/ui/support/fake-native.ts
export function createFakeNative(over?: Partial<NativeBridge>): NativeBridge & { revealed: [string, string][] };
// tests/ui/support/fixtures.ts
export const fx: { project(o?): Project; job(o?): Job; jobView(o?): JobView; event(o?): JobEvent; review(o?): SourceReviewModel;
                  batchView(o?): BatchView; batchItem(o?): BatchSourceItem; sourceSummary(o?): SourceSummaryModel;
                  sourceDetail(o?): SourceDetail; intakeItem(o?): IntakeItem;
                  preset(o?): Preset; presetValue(o?): PresetValue; defaultRenderSpec(): RenderSpecValue; providers(o?): ProviderSettingsResponse; providerView(o?): ProviderSettingsView; tools(o?): ToolsState;
                  credential(o?): SourceCredentialView; model(o?): ModelState };
// tests/ui/support/render-app.tsx
export function renderApp(opts: { route: string; api?: MockApi | ((conn) => MockApi); sidecar?: …; events?: …; native?: …;
                                   pollIntervalMs?: number }): RenderResult & { user: UserEvent };
// uses AppProviders + SidecarGate + AppRouter with MemoryRouter at `route`
```

- [ ] **Step 1: Add dependencies and test setup**

Add dependencies: `zustand@^5`, `react-router@^7` and `@tauri-apps/plugin-dialog@^2`. Add devDependencies: `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`. In `vitest.config.ts`, add `setupFiles: ["../../tests/ui/setup.ts"]`. `setup.ts` imports `@testing-library/jest-dom/vitest`, clears `localStorage` in `afterEach`, calls `cleanup()`, and exports `stubRect(el: Element, r: {left, top, width, height})`, which overrides `getBoundingClientRect` on that element.

- [ ] **Step 2: Write the failing tests**

```ts
// tests/ui/lib/api/client-put-form.test.ts
it("putForm sends PUT multipart with bearer and project header and no JSON content-type", async () => {
  const fetchImpl = vi.fn().mockResolvedValue(new Response('{"status":"unverified"}', { status: 200, headers: { "content-type": "application/json" } }));
  const api = new ApiClient({ base_url: "http://127.0.0.1:5000", token: "tok" }, { fetchImpl });
  const form = new FormData(); form.append("file", new Blob(["# Netscape"]), "cookies.txt");
  await api.putForm("/settings/source-credentials/bilibili", form);
  const [url, init] = fetchImpl.mock.calls[0];
  expect(url).toBe("http://127.0.0.1:5000/settings/source-credentials/bilibili");
  expect(init.method).toBe("PUT");
  expect(init.body).toBe(form);
  expect(init.headers["Authorization"]).toBe("Bearer tok");
  expect(init.headers["Content-Type"]).toBeUndefined();
});
it("putForm maps a 422 envelope to ApiError with field_errors", async () => { /* code CREDENTIAL_INVALID, fieldErrors.file = ["not a cookies.txt file"] */ });
it("getBlob returns the body as a Blob with bearer auth and maps a 404 envelope", async () => {
  // 200 image/png body bytes [137,80,78,71] -> blob.size === 4, blob.type === "image/png", init.headers.Authorization "Bearer tok"
  // 404 {code:"NOT_FOUND",...} -> rejects ApiError{status:404, code:"NOT_FOUND"}
});

// tests/ui/lib/use-resource.test.ts
it("ignores success/error/finally from an old deps/project/generation load after a newer load", ...);
it("ignores late reload results after unmount and after setData", ...);

// tests/ui/lib/format.test.ts
it.each([[null, "—"], [0, "0:00"], [65_000, "1:05"], [3_725_000, "1:02:05"]])("formatDurationMs(%s)", (ms, out) => expect(formatDurationMs(ms)).toBe(out));
it("formatBytes", () => { expect(formatBytes(1_572_864)).toBe("1.5 MB"); expect(formatBytes(512)).toBe("512 B"); });

// tests/ui/support/mock-api.test.ts
it("records calls with project id and rejects unmocked calls", async () => { /* on GET /jobs/j1 -> job; get("/jobs/j1",{projectId:"p"}); calls[0].projectId === "p"; get("/x") rejects /unmocked GET \/x/ */ });
it("fail() rejects with an ApiError carrying the envelope", async () => { /* isApiError(e, "REVISION_CONFLICT") && e.details.current_revision === 4 */ });
it("defer() resolves only when told", async () => { ... });
```

- [ ] **Step 3: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run client-put-form use-resource format mock-api`
Expected: FAIL with `api.putForm is not a function` / `api.getBlob is not a function`, unresolved `@/lib/format`, and unresolved support modules.

- [ ] **Step 4: Implement**

Implement `putForm` and `getBlob` by sharing the private send path that `postForm` uses (`getBlob` returns `response.blob()` on 2xx and maps non-2xx through the same envelope parser). Implement the `providers.tsx` contexts. Defaults: the `SidecarBridge` is backed by M1 `sidecar.ts`, `createApi = conn => new ApiClient(conn)`, `connectEvents = connectEventStream`, and the `NativeBridge` comes from `native.ts`. `native.ts` maps `pickDirectory` to `open({ directory: true, multiple: false })`. It maps `pickVideoFiles` to `open({ multiple: true, filters: [{ name: "Video", extensions: ["mp4","mov","mkv","webm","flv","m4v"] }] })`, `revealInFolder` to `invoke("reveal_in_folder", { projectId, relPath })`, and `requestMediaUrl` to M1 `requestMediaUrl`. Write the `types.ts` aliases, the test support files, and `useResource`. `useResource` increments a request epoch before each load, on every `deps` change (including API connection generation), and on unmount. Success, error and finally/loading updates apply only if their captured epoch is still current and the hook is mounted. Abort the previous fetch when supported; the epoch check remains mandatory. `setData` also invalidates pending loads so an older GET cannot overwrite an optimistic authoritative replacement.

- [ ] **Step 5: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run client-put-form use-resource format mock-api && pnpm --filter desktop typecheck`
Expected: all passed, with no type errors. If `types.ts` names a schema that does not exist yet, `tsc` fails. Regenerate with `pnpm --filter desktop api:types` after M2–M5 land. Until then, declare each missing alias as `unknown` and add a `// TODO(M2..M5 schema)` comment that the Task 13 final check must find empty.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/package.json pnpm-lock.yaml apps/desktop/vitest.config.ts apps/desktop/src/lib apps/desktop/src/app/providers.tsx tests/ui
git commit -m "feat(ui): add app bridges, test harness and multipart PUT client"
```

---

## Task 2: Sidecar gate, connection store and router skeleton

**Files:**
- Create: `src/lib/connection-store.ts`, `src/app/SidecarGate.tsx`, `src/app/routes.tsx`, `src/app/AppShell.tsx`
- Modify: `src/app/App.tsx`
- Test: `tests/ui/app/sidecar-gate.test.tsx`

**Interfaces:**
- Consumes: the `SidecarBridge` and `ApiFactory` from Task 1, and M1 `SidecarState`.
- Produces:

```ts
// src/lib/connection-store.ts
interface ConnectionState {
  sidecar: SidecarState; connection: SidecarConnection | null; api: ApiLike | null;
  generation: number;                               // +1 whenever base_url or token changes
  setSidecar(s: SidecarState): void; setConnection(c: SidecarConnection, api: ApiLike): void;
}
export const useConnectionStore: UseBoundStore<StoreApi<ConnectionState>>;
// src/app/routes.tsx
export const paths: {
  projects: "/"; project(id: string): string;                     // /projects/:projectId
  newBatch(projectId: string): string;                            // /projects/:projectId/batches/new
  batch(projectId: string, batchId: string): string;              // /projects/:projectId/batches/:batchId
  extraction(projectId: string, sourceId: string): string;        // /projects/:projectId/sources/:sourceId/extraction
  editor(projectId: string, sourceId: string): string;            // /projects/:projectId/sources/:sourceId/editor
  presets: "/presets"; preset(id: string | "new"): string;        // /presets/:presetId
  settings: "/settings"; diagnostics: "/diagnostics";
};
export function AppRouter(props: { router?: "hash" | "memory"; initialEntries?: string[] }): JSX.Element;
export function EditorRoutePlaceholder(): JSX.Element;   // M7 replaces the element of the editor route with EditorPage
```

Gate behavior: on mount, call `getConnection()` and subscribe with `onState`. Whenever the state is `ready` and `base_url` or `token` differs from the stored connection, call `getConnection()` again, build a new API client and bump `generation`. Children stay mounted at all times. When the state is not `ready`, an overlay (`role="dialog"`, `aria-modal`) covers engine-dependent content and that content root gets `inert`. `/diagnostics` is mounted outside this gated root and stays interactive in every sidecar state; M8 replaces its temporary diagnostics placeholder. The overlay provides an "Open diagnostics" link that removes the modal/inert gate for that route without calling `useApi`. Engine-dependent routes remain mounted and gated when navigating back. Overlay copy:
- `starting`: "Starting FrameFlow engine…"
- `unavailable`: "Engine stopped", the `reason`, `Exit code N` when present, the last 20 `stderr_tail` lines in a `<pre>`, and a "Restart engine" button that calls `restart()`.
- `incompatible`: "Engine version mismatch (expected API N, got M). Reinstall FrameFlow."
- `shutting_down`: "Shutting down…"

- [ ] **Step 1: Write the failing tests**

```tsx
it("shows the starting overlay, then the app when ready", async () => {
  const sidecar = createFakeSidecar({ state: "starting" });
  renderApp({ route: "/", sidecar, api: createMockApi().on("GET", "/projects", []) });
  expect(screen.getByRole("dialog")).toHaveTextContent("Starting FrameFlow engine");
  act(() => sidecar.setState({ state: "ready", port: 5000 }));
  expect(await screen.findByRole("heading", { name: "Projects" })).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
});
it("shows reason, exit code and stderr tail when unavailable and restarts on click", async () => {
  // state unavailable {reason:"SIDECAR_BIND_FAILED", exit_code:3, stderr_tail:["boom"]}; text "Exit code 3", "boom"; click "Restart engine" -> sidecar.restartCalls === 1
});
it("shows the incompatible message with both API versions", ...);       // "expected API 1, got 99"
it("keeps routed content mounted while the engine is unavailable", async () => {
  // type into a text input on /presets/new; setState unavailable; setState ready (same conn); input value preserved
});
it("bumps generation and builds a new client when port or token changes", async () => {
  // createApi spy; ready port 5000 token a -> ready port 5001 token b: createApi called twice, useConnectionStore.getState().generation === 2
});
it("opens diagnostics from the failure overlay with working native controls and no useApi call", ...);
it("registers the editor route as a placeholder", async () => { /* route paths.editor("p1","s1") shows "Editor is not available yet" */ });
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run sidecar-gate`
Expected: FAIL with unresolved `@/app/SidecarGate`.

- [ ] **Step 3: Implement** the store, the gate, `AppShell` (nav links with `aria-current`), and `routes.tsx` with every path in `paths`. Feature routes that later tasks have not built yet render a `NotBuilt` heading.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run sidecar-gate`
Expected: all sidecar-gate tests passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src tests/ui/app
git commit -m "feat(ui): add sidecar startup gate, connection store and routes"
```

---

## Task 3: Revision store and sync engine (reconnect protocol)

**Files:**
- Create: `src/features/jobs/states.ts`, `src/features/jobs/sync-store.ts`, `src/features/jobs/sync-engine.ts`, `src/features/jobs/api.ts`, `src/features/jobs/sync-context.tsx`
- Modify: `src/app/providers.tsx` (mount `SyncProvider` keyed by `generation`)
- Test: `tests/ui/features/jobs/sync-store.test.ts`, `tests/ui/features/jobs/sync-engine.test.ts`

**Interfaces:**
- Consumes: `ApiLike`, `EventConnector`, the `JobLike`, `JobView`, `JobEvent`, `BatchView`, `SourceReviewModel`, `BatchStartResponse` and `RenderReadyResponse` aliases, and the M1 WebSocket protocol (`authenticated`, then `job_event`; close codes 4401, 4403, 4408 and 4409).
- Produces:

```ts
// states.ts
export const JOB_TERMINAL_OR_REVIEW: ReadonlySet<JobState>;   // completed, failed, cancelled, waiting_review
export const BATCH_TERMINAL: ReadonlySet<BatchStatus>;        // completed, failed, cancelled
export const ATTENTION_COPY: Record<string, string>;          // keys are M2 compute_source_review reasons (frontier error codes or literals):
// PROVIDER_OUTCOME_UNKNOWN "Provider request outcome unknown — retry may charge again"; TTS_OVERFLOW "Voice too long for its slot";
// segments_need_review "Some subtitles need review (low confidence or OCR/speech disagreement)";
// EXTRACTION_REPLACEMENT_PENDING "New extraction waiting for review"; EXTRACTION_NO_CONTENT "No subtitles or speech found";
// NO_AUDIO_STREAM "No audio track"; SPEND_CAP_REACHED "Daily spend cap reached"; SPEND_LIMIT_UNSET "No daily cap set for the provider";
// SPEND_PRICE_UNKNOWN "Provider price not set"; SOURCE_AUTH_REQUIRED "Login or fresh cookies required"; cancelled "Cancelled";
// waiting_review "Waiting for review"
export function attentionLabel(reason: string): string;       // unknown -> reason itself
// api.ts
export function getJob(api: ApiLike, projectId: string, jobId: string): Promise<JobView>;
export function cancelJob(api: ApiLike, projectId: string, jobId: string): Promise<JobView>;
export function retryJob(api: ApiLike, projectId: string, jobId: string, acknowledgePossibleCharge: boolean): Promise<JobView>;
        // POST /jobs/{id}/retry body {acknowledge_possible_charge}
export function getBatch(api: ApiLike, projectId: string, batchId: string): Promise<BatchView>;
export function startBatch(api: ApiLike, projectId: string, batchId: string): Promise<BatchStartResponse>;
export function renderReady(api: ApiLike, projectId: string, batchId: string): Promise<RenderReadyResponse>;   // body {source_ids: null}
// sync-store.ts
export interface JobEntry { revision: number; complete: boolean; job: JobLike | null; state: JobState; step: string;
                            progress: number | null; batchId: string | null; projectId: string | null }
export interface BatchEntry { revision: number; view: BatchView }
interface SyncState {
  jobs: Record<string, JobEntry>; batches: Record<string, BatchEntry>;
  applyJobSnapshot(job: JobLike): boolean; applyJobEvent(e: JobEvent): boolean; applyBatchSnapshot(v: BatchView): boolean;
  applyReviewRef(r: SourceReviewModel): boolean;     // frontier job_id/job_state/job_revision as a partial entry
  reset(): void;
}
export const useSyncStore: UseBoundStore<StoreApi<SyncState>>;
// sync-engine.ts
export type SyncStatus = "connecting" | "syncing" | "live" | "reconnecting" | "error" | "stopped";
export interface SyncEngineDeps {
  api: ApiLike; conn: Pick<SidecarConnection, "ws_url" | "token">; connect: EventConnector;
  projectId: () => string | null; refreshConnection: () => Promise<void>;   // re-reads sidecar connection (new token after 4401)
  pollIntervalMs?: number;                                                  // default 15_000
}
export class SyncEngine {
  constructor(deps: SyncEngineDeps);
  start(): void; stop(): void; get status(): SyncStatus; get error(): ApiError | { code: number; message: string } | null; onStatus(l: (s: SyncStatus) => void): () => void;
  trackBatch(batchId: string): () => void;           // ref-counted; first track triggers a fetch when live
  trackJob(jobId: string): () => void;
  onJobEvent(l: (e: JobEvent, applied: boolean) => void): () => void;   // every authenticated event, after revision filtering
  refetchJob(jobId: string): Promise<void>; refetchBatch(batchId: string): Promise<void>;
}
// sync-context.tsx
export function SyncProvider(props: { children: React.ReactNode }): JSX.Element;   // builds/starts/stops one engine per generation
export function useSync(): SyncEngine;
// R29: M7 imports this owner type and hook; it does not invent a second event bus.
export interface EditorEventSource { subscribe(cb: (e: JobEvent) => void): () => void }
export function useEditorEvents(): EditorEventSource; // memoized adapter per engine, subscribe => engine.onJobEvent((e, applied) => cb(e))
// events include nullable source_video_id (R24). Route adapter passes useEditorEvents() to EditorPage.

export function useJob(jobId: string | null | undefined, fallback?: JobLike | null): JobEntry | null;   // tracks while mounted
export function useBatch(batchId: string | null): BatchEntry | null;                               // tracks while mounted
```

Store rules. These are the canonical revision rule plus one decided exception.

```text
applyJobSnapshot(job):   stored = jobs[job.id]
  accept if !stored || job.revision > stored.revision || (job.revision == stored.revision && !stored.complete)
  on accept: entry = {revision: job.revision, complete: true, job, state, step, progress: stored?.progress ?? null, …}
applyJobEvent(e):        accept if !stored || e.job_revision > stored.revision
  on accept: entry = {revision: e.job_revision, complete: false, job: stored?.job ?? null, state: e.state, step: e.step,
                      progress: e.progress, batchId: e.batch_id, projectId: e.project_id}
applyReviewRef(r):       no-op when r.job_id is null; else treated like an event: accept if !stored || r.job_revision > stored.revision
  on accept: entry = {revision: r.job_revision, complete: false, job: stored?.job ?? null, state: r.job_state,
                      step: stored?.step ?? "", progress: stored?.progress ?? null, …}
applyBatchSnapshot(v):   accept if !stored || v.batch.revision > stored.revision
  on accept: also applyReviewRef(item.review) for each item in v.sources
```

Engine protocol. The algorithm is fixed here because the tests do not fully determine it.

```text
start(): lifecycleEpoch increments; stopped=false; status=connecting; buffer=[]; buffering=true
  create socket with a new socketEpoch; every callback captures lifecycleEpoch/socketEpoch
  current() for socket callbacks requires !stopped and matching lifecycleEpoch/socketEpoch; events remain global across projects
  each scoped GET additionally requires its captured projectId still equals projectId()
  ignore any callback/result for which current() is false
  onEvent(e): buffering ? buffer.push(e) : handle(e)
  onAuthenticated(): status=syncing
     snapshot the tracked ids; fetch every authoritative batch/job (null project skips scoped GETs)
     inspect every settled result; never discard a rejection
     if 401: refreshConnection once through provider replacement, never drain the old buffer
     if 404: retain explicit resource-not-found error, untrack the missing id; status=error until acknowledged/reloaded
     if network/5xx: keep buffering, do not report live; close/reconnect with bounded backoff and repeat full GET
     if any other rejection: status=error with surfaced ApiError; do not drain buffered events
     only after all required GETs succeeded and current(): buffering=false; drain buffer; status=live; schedulePoll()
handle(e): only when current(); applied = store.applyJobEvent(e); notify(e, applied)
  if applied && JOB_TERMINAL_OR_REVIEW.has(e.state): refetchJob(e.job_id); if e.batch_id: refetchBatch(e.batch_id)
  else if e.batch_id && e.batch_revision != null && e.batch_revision > (store.batches[e.batch_id]?.revision ?? -1)
       && tracked(e.batch_id): refetchBatch(e.batch_id)
refetchX(id): single-flight per id; a request made while one is in flight sets dirty -> one more fetch after it settles
  capture lifecycleEpoch, socketEpoch, projectId and per-resource requestEpoch before calling API
  check all captured values before store mutations, notifications, finally cleanup or scheduling a dirty refetch
  refetchJob is skipped when projectId() is null (GET /jobs requires X-FrameFlow-Project)
  applyJobSnapshot/applyBatchSnapshot only inside these guards; propagate failures to the caller
  a project switch invalidates scoped in-flight requests before re-tracking/refetching new project resources
schedulePoll(): every pollIntervalMs, refetchBatch(b) for each tracked batch whose stored status not in BATCH_TERMINAL
  (also tracked batches with no stored entry); surface rejected polls as degraded/syncing, never silently live
onClose(code): ignore if stopped/old socket; invalidate socketEpoch and all in-flight request epochs; clear poll
  4403/4408: status=error; expose close reason and restart/reconfigure action; no automatic retry
  4409 (subscriber overflow): allow one delayed full reconnect/refetch per engine generation; a second 4409 is terminal error, never an unbounded loop
  4401: status=reconnecting; await refreshConnection(); replacement engine owns reconnect; no reuse of old credentials
  transient 1006/1011/service close: status=reconnecting; retry with BACKOFF=(1000,2000,5000,10000)
  retries capture lifecycle epoch; when still current, open a new socket and repeat the complete authenticated GET protocol
stop(): set stopped=true and increment lifecycle/socket/request epochs BEFORE closing socket; abort pending requests when possible
  clear all retry/poll timers and buffers; status=stopped; no late success, error, finally or dirty follow-up mutates shared state

```

- [ ] **Step 1: Write the failing store tests**

```ts
it("applies a newer job event and ignores an older or equal one", () => {
  const s = useSyncStore.getState();
  expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 3, state: "running" }))).toBe(true);
  expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 2, state: "queued" }))).toBe(false);
  expect(s.applyJobEvent(fx.event({ job_id: "j", job_revision: 3, state: "failed" }))).toBe(false);
  expect(useSyncStore.getState().jobs.j.state).toBe("running");
});
it("rejects an older job snapshot after a newer event", () => { /* event rev 5 completed; snapshot rev 4 running -> false; state completed */ });
it("lets an equal-revision snapshot complete an event-derived entry exactly once", () => {
  // event rev 5 -> complete false; snapshot rev 5 (error_code "X") -> true, complete true, job.error_code "X";
  // second snapshot rev 5 -> false
});
it("rejects an older batch snapshot", () => { /* rev 7 then rev 6 -> false; detail unchanged */ });
it("batch snapshot feeds item review jobs through the job revision rule", () => { /* stored job rev 9; item review {job_id:"j", job_revision:8} -> entry stays rev 9; review job_revision 10 job_state "completed" -> rev 10, complete false */ });
```

- [ ] **Step 2: Write the failing engine tests**

All of these tests use `createMockApi()`, `createFakeEvents()`, `vi.useFakeTimers()`, `projectId: () => "p1"` and `pollIntervalMs: 15_000`.

```ts
it("sends no GET before authentication and GETs tracked state after it", async () => {
  // trackBatch("b1"); start(); expect(api.calls).toHaveLength(0); sockets[0].authenticate();
  // await flush; calls[0] = GET /batches/b1 with projectId "p1"; status "live"
});
it("discards an older GET response that resolves after a newer event", async () => {
  // trackJob("j1"); start(); authenticate(); initial GET /jobs/j1 is deferred
  // resolve initial with rev 2 running -> live. Next: refetchJob("j1") deferred (d2);
  // sockets[0].emit({job_id:"j1", job_revision:4, state:"running", progress:0.5}); d2.resolve(job rev 3 queued)
  // expect store.jobs.j1.revision === 4 && state === "running" && progress === 0.5
});
it("applies a terminal event buffered during the initial GET and refetches the batch", async () => {
  // trackBatch("b1"); start(); authenticate(); GET /batches/b1 deferred (batch rev 1 running, item review {state:"processing", job_id:"j1", job_state:"running", job_revision:2})
  // emit {job_id:"j1", job_revision:3, state:"completed", batch_id:"b1", batch_revision:2} while deferred
  // store.jobs.j1 absent until resolve; resolve -> event applied (state completed) ->
  // GET /jobs/j1 and a second GET /batches/b1 issued; second batch reply rev 2 with review.state "ready" -> stored
});
it("refetches the job and batch once for a burst of terminal events (single-flight)", ...);   // 3 terminal events for j1 while GET in flight -> exactly 2 GET /jobs/j1 total
it("does not GET on progress events whose batch_revision is not newer", ...);
it("refetches the batch when an event carries a newer batch_revision", ...);
it("polls a non-terminal batch every 15 s and stops when it becomes terminal", async () => {
  // batch status running -> advanceTimersByTime(15_000) -> 1 extra GET; reply status completed -> advance 30_000 -> no more GETs
});
it("keeps polling a needs_review batch", ...);
it("poll responses obey the revision rule", ...);                 // poll returns rev lower than stored -> ignored
it("reconnects with backoff and repeats the full protocol after a drop", async () => {
  // drop(1006) -> no socket for 999 ms, new socket at 1000 ms; events after drop buffered until re-GET
});
it("calls refreshConnection before reconnecting after 4401", ...);
it.each([4403, 4408])("stops automatic reconnect and exposes protocol error %s", ...);
it("reconnects/refetches once after 4409 then reports repeated overflow without looping", ...);
it.each([401, 404, 503])("never drains events or reports live after failed initial GET %s", ...);
it("ignores old success, rejection and dirty follow-up after engine replacement or project switch", ...);
it("passes source_video_id through useEditorEvents and unsubscribes the old engine on generation change", ...);
it("skips GET /jobs when no project is open but still applies events", ...);
it("stop() closes the socket, clears timers and ignores late GET results", ...);
```

- [ ] **Step 3: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run sync-store sync-engine`
Expected: FAIL with unresolved modules.

- [ ] **Step 4: Implement** the store, the engine and the context per the rules above. `SyncProvider` creates the engine from `useConnectionStore` (`api`, `connection`, `generation`), uses `useProjectStore` from Task 4 through a getter, and calls `stop()` on unmount. Until Task 4 lands, the getter returns `null`.

- [ ] **Step 5: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run sync-store sync-engine`
Expected: all sync-store, sync-engine and editor-event-adapter cases passed.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/jobs apps/desktop/src/app/providers.tsx tests/ui/features/jobs
git commit -m "feat(ui): add revision-ordered job/batch store and reconnect protocol"
```

---

## Task 4: Projects — create, open, recent and project route

**Files:**
- Create: `src/features/projects/{api.ts,recent.ts,project-store.ts,ProjectsPage.tsx,CreateProjectDialog.tsx,ProjectRoute.tsx}`
- Modify: `src/app/routes.tsx` (`/` → `ProjectsPage`, `/projects/:projectId/*` wrapped by `ProjectRoute`), `src/features/jobs/sync-context.tsx` (the `projectId` getter reads `useProjectStore`)
- Test: `tests/ui/features/projects/projects.test.tsx`

**Interfaces:**
- Consumes: `useApi`, `useNative().pickDirectory` and `useNative().revealInFolder`, and `POST/GET /projects` and `GET /projects/{id}` from M1.
- Produces:

```ts
export function listProjects(api: ApiLike): Promise<Project[]>;
export function getProject(api: ApiLike, id: string): Promise<Project>;
export function createProject(api: ApiLike, body: { name: string; root_path: string }): Promise<Project>;
// recent.ts  (localStorage key "frameflow.recentProjects", value [{id, openedAt}] max 10, newest first; ids only)
export function recordRecentProject(id: string, openedAtIso: string): void;
export function recentProjectIds(): string[];
export function forgetRecentProject(id: string): void;
// project-store.ts
interface ProjectState { current: Project | null; status: "idle" | "loading" | "ready" | "missing" | "error";
                         open(api: ApiLike, id: string): Promise<void>; clear(): void }
export const useProjectStore: UseBoundStore<StoreApi<ProjectState>>;
export function useCurrentProject(): Project;   // inside ProjectRoute only
```

Behavior:
- The `ProjectsPage` heading is "Projects". The "Recent" list holds the recent IDs that appear in `GET /projects`, in recent order. IDs that are absent are removed from the recent list. "All projects" lists the rest by name. Each row shows the name, the `root_path` and an "Open" link to `paths.project(id)`.
- `CreateProjectDialog` has a "Name" input (1–200 characters) and a "Folder" read-only field with a "Choose folder…" button that calls `pickDirectory()`. "Create" stays disabled until both are set. Field errors display as follows:
  - 422 `PROJECT_ROOT_INVALID` → `field_errors["body.root_path"]` under Folder.
  - 409 `DUPLICATE_PROJECT_ROOT` → "This folder is already a project", with an "Open it" button that finds the project by `root_path` in `GET /projects`.
- `ProjectRoute` calls `open(api, projectId)` whenever `projectId` or the connection `generation` changes, then records the project as recent. A 404 sets status `missing` and renders "Project not found" with a link back to Projects, and the ID is forgotten from the recent list. It renders the nested routes when the project is ready.

- [ ] **Step 1: Write the failing tests**

```tsx
it("lists recent projects first and drops missing recent ids", async () => {
  recordRecentProject("p2", "2026-12-11T08:00:00.000Z"); recordRecentProject("gone", "2026-12-11T09:00:00.000Z");
  // GET /projects -> [p1 "Alpha", p2 "Beta"]; Recent section has only "Beta"; All projects has "Alpha"; recentProjectIds() === ["p2"]
});
it("creates a project from the chosen folder and opens it", async () => {
  // native.pickDirectory -> "/Users/x/Dự án"; type name "Kênh 1"; click Create
  // POST /projects body {name:"Kênh 1", root_path:"/Users/x/Dự án"}; navigates to /projects/<new id>; recent[0] === new id
});
it("shows the root_path field error for PROJECT_ROOT_INVALID", ...);   // text from field_errors under Folder
it("offers to open the existing project on DUPLICATE_PROJECT_ROOT", ...);
it("shows Project not found and forgets it on 404", ...);
it("reloads the current project when the connection generation changes", ...);  // GET /projects/p1 called again on generation bump
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run projects`
Expected: FAIL with unresolved modules.

- [ ] **Step 3: Implement** the modules above.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run projects sync-engine`
Expected: all passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/projects apps/desktop/src/app/routes.tsx apps/desktop/src/features/jobs/sync-context.tsx tests/ui/features/projects
git commit -m "feat(ui): add project create/open/recent and project route"
```

---

## Task 5: Job actions — cancel, retry with acknowledgement, open folder (+ Rust `reveal_in_folder`)

**Files:**
- Create: `src/features/jobs/JobActions.tsx`, `src/features/jobs/RetryDialog.tsx`, `src/lib/ui/ErrorBanner.tsx`
- Modify (Rust): `apps/desktop/src-tauri/src/media_scope.rs`, `src/commands.rs`, `src/lib.rs`, `capabilities/default.json`, `Cargo.toml`
- Test: `tests/ui/features/jobs/job-actions.test.tsx`; Rust unit tests in `media_scope.rs`

**Interfaces:**
- Consumes: `retryJob` and `cancelJob` (Task 3), `useJob`, `useNative().revealInFolder`, M1's `SidecarManager::connection()`, and the `ScopeError` variants (`OutsideRoot`, `Missing`).
- Produces:

```ts
export interface JobActionsProps {
  projectId: string; jobId: string; state: JobState;
  errorCode?: string | null;      // JobView/Job error_code, or the review reason PROVIDER_OUTCOME_UNKNOWN when only a review ref is known
  outputFolder?: string | null;   // project-relative, e.g. "outputs/<source_id>"
  onChanged?(job: JobView): void;
}
export function JobActions(p: JobActionsProps): JSX.Element;
// Buttons: "Cancel" when state ∈ {queued, running, waiting_review}; "Retry" when state ∈ {failed, cancelled, waiting_review};
// "Open folder" when outputFolder is set and state == completed.
export function RetryDialog(p: { open: boolean; onConfirm(): void; onClose(): void; pending: boolean }): JSX.Element;
```

```rust
// media_scope.rs
pub fn validate_reveal_target(project_root: &Path, rel_path: &str) -> Result<PathBuf, ScopeError>;
// rejects absolute rel_path, any `..`/prefix/root component, backslash-separated escapes; canonicalizes; must stay
// inside the canonical root; must exist (file or directory); "" means the root itself.
// commands.rs
#[tauri::command] async fn reveal_in_folder(state: State<'_, SidecarManager>, project_id: String, rel_path: String) -> Result<(), String>;
// GET {base_url}/projects/{project_id} with Authorization → root_path; validate_reveal_target; directory →
// tauri_plugin_opener::open_path(path, None::<&str>); file → tauri_plugin_opener::reveal_item_in_dir(path).
```

The retry flow:
- If `errorCode === "PROVIDER_OUTCOME_UNKNOWN"`, clicking Retry opens `RetryDialog`. The dialog's title is "Retry may charge again". Its body reads: "The provider may already have processed and billed this request. Retrying sends it again." It has a checkbox, "I understand this request may be charged again", and a "Retry" button that stays disabled until the box is checked. Confirming calls `retryJob(…, true)`.
- Otherwise, `retryJob(…, false)` is called directly. If the response is 409 `ACKNOWLEDGEMENT_REQUIRED`, the dialog opens.
- Buttons are disabled while a request is pending.
- The returned `JobView` goes through `useSyncStore.getState().applyJobSnapshot`.
- Errors show in `ErrorBanner` with the message and the `diagnostic_id`.
- Cancel needs no confirmation.

- [ ] **Step 1: Write the failing UI tests**

```tsx
it("does not send an outcome_unknown retry until the possible charge is acknowledged", async () => {
  // <JobActions projectId="p1" jobId="j1" state="waiting_review" errorCode="PROVIDER_OUTCOME_UNKNOWN" />
  // click Retry -> dialog; dialog "Retry" disabled; api.calls has no POST
  // click checkbox; click dialog Retry -> POST /jobs/j1/retry body {acknowledge_possible_charge:true}, projectId "p1"
});
it("sends exactly one retry on double click", async () => {
  // failed job, POST /jobs/j1/retry deferred; dblClick Retry -> 1 POST; resolve -> Retry not shown (state queued)
});
it("retries a normal failed job without a dialog and acknowledge false", ...);
it("opens the acknowledgement dialog when the server answers ACKNOWLEDGEMENT_REQUIRED", ...);
it("cancels without confirmation and applies the returned job", ...);    // store.jobs.j1.state === "cancelled"
it("shows Open folder only for completed jobs with an output folder and calls revealInFolder", ...); // revealed[0] = ["p1","outputs/s1"]
it("shows the error message and diagnostic id when cancel fails", ...);
```

- [ ] **Step 2: Write the failing Rust tests** in the `media_scope.rs` `#[cfg(test)]` module

```rust
#[test] fn reveal_accepts_root_and_nested_directory() { /* "" -> canonical root; "outputs/s1" (created) -> Ok */ }
#[test] fn reveal_rejects_parent_and_absolute_components() { /* "../x", "/etc", "outputs/../../x", "C:\\x" -> Err(OutsideRoot) */ }
#[test] fn reveal_rejects_symlink_escape() { /* outputs/link -> outside dir => Err(OutsideRoot); skip if symlink creation fails */ }
#[test] fn reveal_rejects_missing_path() { /* "outputs/nope" -> Err(Missing) */ }
```

- [ ] **Step 3: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run job-actions && (cd apps/desktop/src-tauri && cargo test reveal)`
Expected: Vitest fails on the unresolved module, and cargo fails with ``cannot find function `validate_reveal_target` ``.

- [ ] **Step 4: Implement** the UI components, the Rust validator, the command, the `lib.rs` registration, the `"allow-reveal-in-folder"` entry in `capabilities/default.json` (declared like M1's commands), and the `tauri-plugin-opener` dependency.

- [ ] **Step 5: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run job-actions && (cd apps/desktop/src-tauri && cargo test reveal && cargo clippy -- -D warnings)`
Expected: 7 passed, 4 Rust tests passed, and clippy is clean.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/jobs apps/desktop/src/lib/ui apps/desktop/src-tauri tests/ui/features/jobs
git commit -m "feat(ui): add job cancel/retry with charge acknowledgement and open-folder command"
```

---

## Task 6: Library — source cards and project page

**Files:**
- Create: `src/features/sources/api.ts`, `src/features/sources/SourceCard.tsx`, `src/features/sources/LibraryPage.tsx`
- Modify: `src/app/routes.tsx` (`/projects/:projectId` index → `LibraryPage`)
- Test: `tests/ui/features/sources/library.test.tsx`

**Interfaces:**
- Consumes: `useCurrentProject`, `useJob`, `useBatch`, `useSync().onJobEvent`, `JobActions`, `useNative().requestMediaUrl`, `formatDurationMs` and `attentionLabel`.
- Produces:

```ts
export function listSources(api: ApiLike, projectId: string, opts?: { cursor?: string | null; limit?: number; batchId?: string }): Promise<SourcePage>;
        // GET /projects/{id}/sources?limit=50[&cursor=…][&batch_id=…]; limit default 50 (owner range 1..200)
export function getSource(api: ApiLike, projectId: string, sourceId: string): Promise<SourceDetail>;
export function SourceCard(p: { projectId: string; summary: SourceSummaryModel }): JSX.Element;
```

Behavior:
- `LibraryPage` has the project name as heading, an "Open project folder" button (`revealInFolder(id, "")`) and a "New batch" link. A "Batches" section lists the distinct non-null `summary.source.batch_id`s of the loaded sources, in first-seen order. Each row shows `useBatch(id)` status and counts, and links to `paths.batch`. A "Sources" grid shows `SourceCard`s, with "Load more" when `next_cursor` is set.
- After a `JOB_TERMINAL_OR_REVIEW` event whose `job_id` belongs to a loaded source's `current_job` or `latest_render`, the loaded pages are reloaded after a 500 ms debounce.
- Each `SourceCard` shows:
  - a thumbnail `<img alt="">` from `requestMediaUrl(projectId, summary.thumbnail_artifact_id)`, or a placeholder on null or rejection;
  - a platform badge (`Bilibili` | `Douyin` | `Local file`, from `source.platform`) and `source.source_ref`, truncated with the full text in `title`;
  - `formatDurationMs(source.duration_ms)`;
  - "Extraction: <active_extraction_status or Not started>";
  - "Output: <Not rendered | Rendering | Rendered | Render failed>", from `latest_render.state` overridden by `useJob(latest_render.job_id)` when newer (`queued`/`running` → Rendering);
  - the review label from `review.state` (`pending` "Waiting", `processing` "Processing", `ready` "Ready", `needs_attention` "Needs attention", `failed` "Failed") with `review.reasons` as `attentionLabel`s;
  - the current job's step and progress (`<progress>`) from `useJob(current_job.id, current_job)`;
  - links "Set up extraction" (`paths.extraction`) and "Open in editor" (`paths.editor`);
  - `JobActions` for the review frontier job (`jobId = review.job_id`, `state` from `useJob` or `review.job_state`, `errorCode = current_job?.error_code ?? (review.reasons.includes("PROVIDER_OUTCOME_UNKNOWN") ? "PROVIDER_OUTCOME_UNKNOWN" : null)`), and an "Open output folder" action (`outputs/<source id>`) when `latest_render.state` is `completed`.

- [ ] **Step 1: Write the failing tests**

```tsx
it("renders a source card with thumbnail, platform, duration, extraction and output status", async () => {
  // fx.sourceSummary({ source: {platform:"douyin", duration_ms:125_000}, active_extraction_status:"complete", latest_render:{state:"completed"}, thumbnail_artifact_id:"a1" })
  // expect "Douyin", "2:05", "Extraction: complete", "Output: Rendered"; img src === "asset://thumb-a1"
});
it("falls back to a placeholder when media access fails", ...);
it("shows live progress from job events over the summary job", ...);     // emit rev newer state running progress 0.4 -> progressbar value 0.4
it("lists batches derived from sources and links to batch review", ...);
it("loads the next page with the cursor", ...);                          // GET /projects/p1/sources?cursor=c2&limit=50
it("reloads sources after a terminal event for a visible source job", ...);   // fake timers 500 ms
it("links Open in editor to the editor route", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run library`
Expected: FAIL.

- [ ] **Step 3: Implement** the API wrappers, the card and the page.

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run library`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/sources apps/desktop/src/app/routes.tsx tests/ui/features/sources/library.test.tsx
git commit -m "feat(ui): add project library with live source cards"
```

---

## Task 7: Geometry, region editor and frame picker

**Files:**
- Create: `src/lib/geometry.ts`, `src/lib/ui/RegionEditor.tsx`, `src/lib/ui/FramePicker.tsx`
- Test: `tests/ui/lib/geometry.test.ts`, `tests/ui/lib/ui/region-editor.test.tsx`

**Interfaces:**
- Consumes: `useNative().requestMediaUrl`, and `stubRect` from `tests/ui/setup.ts`.
- Produces:

```ts
// geometry.ts
export interface NormRect { x: number; y: number; width: number; height: number }
export const MIN_RECT_SIDE = 0.01;
export function isValidNormRect(r: NormRect): boolean;            // finite, w>0, h>0, x>=0, y>=0, x+w<=1, y+h<=1 (1e-9 tolerance)
export function clampPoint(p: { x: number; y: number }): { x: number; y: number };   // into [0,1]
export function rectFromDrag(a: { x: number; y: number }, b: { x: number; y: number }): NormRect | null;
        // clamps both points; returns null when either side < MIN_RECT_SIDE
export function moveRect(r: NormRect, dx: number, dy: number): NormRect;            // keeps size, clamps inside frame
export type Handle = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
export function resizeRect(r: NormRect, h: Handle, dx: number, dy: number): NormRect; // clamps to frame, sides >= MIN_RECT_SIDE
export function toNormalized(clientX: number, clientY: number, box: DOMRect): { x: number; y: number };
export function aspectBox(frameW: number, frameH: number, boxW: number, boxH: number): { left: number; top: number; width: number; height: number };  // letterbox fit
// RegionEditor.tsx
export interface EditableRect { id: string; rect: NormRect; label: string; tone?: "region" | "mask" | "watermark" }
export interface RegionEditorProps {
  label: string; frame: { src: string | null; kind: "image" | "video"; width: number; height: number; timeMs?: number };
  rects: EditableRect[]; selectedId: string | null; onSelect(id: string | null): void;
  onChange(rects: EditableRect[]): void;           // only ever receives valid rects
  createId?: () => string; maxRects?: number;      // drawing on empty space creates when rects.length < maxRects (default 1)
}
export function RegionEditor(p: RegionEditorProps): JSX.Element;
// keyboard: selected rect focusable (role="group" aria-label=label), Arrow = move 0.01, Shift+Arrow = resize SE corner 0.01, Delete removes
// FramePicker.tsx
export function FramePicker(p: { projectId: string; thumbnailArtifactId: string | null; videoArtifactId: string | null;
  width: number | null; height: number | null; children(frame: RegionEditorProps["frame"]): React.ReactNode }): JSX.Element;
// video when videoArtifactId resolves (time slider "Frame time" 0..duration, video muted/paused, seek on change);
// on video error or no video → thumbnail image; neither → neutral frame with an aspect select "16:9" | "9:16" | "1:1"
```

- [ ] **Step 1: Write the failing geometry tests**

```ts
it("rectFromDrag normalizes any drag direction and clamps outside points", () => {
  expect(rectFromDrag({ x: 0.8, y: 0.9 }, { x: 1.4, y: 0.5 })).toEqual({ x: 0.8, y: 0.5, width: 0.2, height: 0.4 });
});
it("rectFromDrag returns null for zero or sub-minimum area", () => {
  expect(rectFromDrag({ x: 0.2, y: 0.2 }, { x: 0.2, y: 0.6 })).toBeNull();
  expect(rectFromDrag({ x: 0.2, y: 0.2 }, { x: 0.205, y: 0.6 })).toBeNull();
});
it("moveRect keeps size and stays inside the frame", () => {
  expect(moveRect({ x: 0.7, y: 0.1, width: 0.2, height: 0.2 }, 0.5, -0.5)).toEqual({ x: 0.8, y: 0, width: 0.2, height: 0.2 });
});
it("resizeRect enforces the minimum side and the frame", ...);
it("isValidNormRect rejects NaN, negative, zero-area and overflow", ...);
it("aspectBox letterboxes a 9:16 frame in a 16:9 box", () => {
  expect(aspectBox(1080, 1920, 1600, 900)).toEqual({ left: 546.875, top: 0, width: 506.25, height: 900 });
});
```

- [ ] **Step 2: Write the failing RegionEditor tests**

```tsx
it("clamps a drag past the frame edge and rejects a zero-area rectangle", async () => {
  // stubRect(frame, {left:0, top:0, width:1000, height:500}); pointerDown (900,400) -> pointerMove (1300,700) -> pointerUp
  // onChange called once with rect {x:0.9, y:0.8, width:0.1, height:0.2}
  // second drag from (100,100) to (100,300) -> onChange not called again; status text "Region too small"
});
it("moves the selected rectangle with arrow keys and resizes with shift+arrow", ...);
it("removes the selected rectangle with Delete when maxRects > 1", ...);
it("does not create beyond maxRects", ...);
```

- [ ] **Step 3: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run geometry region-editor`
Expected: FAIL.

- [ ] **Step 4: Implement** the geometry functions, `RegionEditor` and `FramePicker`. Pointer handlers use `setPointerCapture`, and `toNormalized` uses the letterboxed frame box. The editor draws absolutely positioned divs in percent units and keeps an in-progress drag rect locally. It calls `onChange` only on pointer-up with a valid rect.

- [ ] **Step 5: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run geometry region-editor`
Expected: 6 + 4 passed.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/lib/geometry.ts apps/desktop/src/lib/ui tests/ui/lib
git commit -m "feat(ui): add normalized region editor and frame picker"
```

---

## Task 8: Presets — list, editor, assets

**Files:**
- Create: `src/features/presets/{api.ts,preset-form.ts,PresetsPage.tsx,PresetEditor.tsx,GlossaryEditor.tsx,PresetAssetField.tsx}`, `src/lib/ui/ConfirmDialog.tsx`, `src/lib/ui/FieldErrors.tsx`
- Modify: `src/app/routes.tsx` (`/presets`, `/presets/:presetId`)
- Test: `tests/ui/features/presets/preset-form.test.ts`, `tests/ui/features/presets/preset-editor.test.tsx`

**Interfaces:**
- Consumes: `RegionEditor`, `FramePicker`, `listSources` and `getSource` (sample frame), `getProviderSettings` (Task 12 wrapper, returns `ProviderSettingsResponse`; the file is created here if Task 12 has not landed, using the same signature), `listModels` (Task 11 wrapper, same rule), and `useProjectStore` (optional sample source).
- Produces:

```ts
// api.ts
export function listPresets(api: ApiLike): Promise<Preset[]>;
export function getPreset(api: ApiLike, id: string): Promise<Preset>;
export function createPreset(api: ApiLike, value: PresetValue): Promise<Preset>;
export function updatePreset(api: ApiLike, id: string, expectedRevision: number, value: PresetValue): Promise<Preset>;
export function deletePreset(api: ApiLike, id: string): Promise<void>;
export function uploadPresetAsset(api: ApiLike, presetId: string, kind: "watermark" | "font", file: File): Promise<PresetAsset>;   // postForm kind+file
export function fetchPresetAssetBlob(api: ApiLike, presetId: string, assetId: string): Promise<Blob>;
        // getBlob(`/presets/${presetId}/assets/${assetId}/content`) (R15); no project header
export function usePresetAssetUrl(presetId: string | null, assetId: string | null): string | null;
        // object URL for the blob; revoked on change/unmount; null while loading or on error
// preset-form.ts
export type PresetForm = PresetValue;      // the form edits a deep copy of PresetValue; no lossy view model
export function newPresetValue(): PresetValue;          // name "", mode "ocr", region null, sample_fps 2.0, ocr_merge_gap_ms 750,
        // fitting {max_speed 1.2, allow_gap_borrow true, auto_shorten true}, separation "off", auto_run_until "preview_rendered",
        // render_spec_defaults = DEFAULT_RENDER_SPEC (constant in preset-form.ts mirroring M1 default_render_spec_value())
export function validatePresetValue(v: PresetValue): Record<string, string[]>;   // keys use server field paths, e.g. "fitting.max_speed"
export function setIn<T>(v: T, path: string, value: unknown): T;                 // immutable deep set
export function validateAssetFile(kind: "watermark" | "font", f: File): string | null;
        // watermark: type ∈ image/png,image/jpeg,image/webp and size ≤ 20*1024*1024; font: .ttf/.otf/.ttc (M2 accepts TTC)
export function serverFieldErrors(fe: Record<string, string[]>): Record<string, string[]>;  // strips "body." and "body.value." prefixes
```

Validation rules, each a key mapped to a message:
- `name` must be 1–200 characters.
- `extraction_defaults.sample_fps` must be within 0.5–5.0.
- `extraction_defaults.ocr_merge_gap_ms` must be an integer ≥ 0.
- `extraction_defaults.region` is required when the mode is `ocr` or `hybrid`, and must pass `isValidNormRect`.
- `fitting.max_speed` must be within 1.0–1.5.
- Glossary keys must be non-empty and unique after trimming, and values must be non-empty (key `translation_profile.glossary`).
- Every mask and watermark rect must pass `isValidNormRect`.
- An image watermark needs an `image_artifact_id`, and a text watermark needs non-empty `text`.
- Watermark `opacity` must be within 0–1.

Editor sections and their labels, which the tests rely on:
- "Name".
- "Extraction": "Mode" (`embedded`|`ocr`|`asr`|`hybrid`), "Sample FPS", "OCR merge gap (ms)", "ASR model" and "OCR model" (installed models from `GET /models`), and "Subtitle region" (a `RegionEditor` with `maxRects` 1).
- "Sample frame": a select of the current project's sources (`listSources`, first page). Choosing a source loads `getSource`, and its `thumbnail_artifact_id`/`proxy_artifact_id` and dimensions go to `FramePicker`. With no project, the frame is neutral.
- "Masks": a `RegionEditor` with `maxRects` 8 on the source frame. Per selected mask: "Mask mode" (blur/solid), "Blur radius", "Fill color" (RGBA hex) and "Enabled".
- "Watermarks": a `RegionEditor` on a neutral output frame whose aspect comes from `transform.target_width`/`target_height`. Per watermark: "Watermark type" (text/image), "Text", "Image" (a `PresetAssetField` of kind watermark) and "Opacity". An image watermark's rectangle shows the image itself (`usePresetAssetUrl(preset.id, image_artifact_id)`, `opacity` applied) so placement is visual; while the URL is null it shows a labelled outline.
- "Subtitle font": a `PresetAssetField` of kind font, which sets `subtitle_style.font_artifact_id`.
- "Crop": `transform.crop_preset`.
- "Voice": "TTS provider" (the `provider_id`s of `ProviderSettingsView`s with `role == "tts"`), "TTS model" (text input, placeholder `capabilities.default_model`), and "Voice" (`capabilities.voices` of the selected provider, option text `label`, value `voice_id`). These set `voice.provider`, `voice.model` and `voice.voice_id`. A saved value that is no longer configured stays selected with the suffix " (not configured)".
- "Translation": "Translation provider" (`role == "translation"` provider IDs) and "Translation model" (text input, placeholder `capabilities.default_model`), plus a `GlossaryEditor` with rows "Chinese term" → "Vietnamese term", "Add term" and "Remove".
- "Fitting": "Max speed" (step 0.05), "Borrow gap" and "Auto-shorten".
- "Separation": `off`, `auto` or `required`.
- "Run automatically until": `none` "Don't auto-run", `extracted` "Extraction", `voiced` "Voice", `preview_rendered` "Preview render".

The rest of the editor's behavior:
- `PresetAssetField` is disabled with the hint "Save the preset first to upload files" while the preset has no ID. It validates the file before upload, then sets the returned asset ID.
- Save on a new preset calls `createPreset` and replaces the route with `paths.preset(id)`. Save on an existing preset calls `updatePreset` with the loaded revision.
- A 409 `REVISION_CONFLICT` shows "This preset was changed elsewhere (now revision N)" with "Reload" (which discards the draft) and "Keep editing" (which keeps the draft and the old revision). The draft is never overwritten automatically.
- A 422 maps `serverFieldErrors` to the sections.
- "Delete preset" asks for confirmation: "Delete this preset? Batches that already used it keep their own copy." It then calls `deletePreset` and navigates to `/presets`.
- `PresetsPage` lists the presets (name, revision, `auto_run_until`) with "New preset".

- [ ] **Step 1: Write the failing form tests**

```ts
it("round-trips an unchanged preset value byte-for-byte", () => {
  const v = fx.presetValue();           // fixture with masks, an image watermark, glossary and every section set
  expect(setIn(v, "name", v.name)).toEqual(v);
});
it("validates sample_fps, merge gap, max_speed and the OCR region requirement", () => {
  const v = { ...newPresetValue(), name: "A", extraction_defaults: { ...newPresetValue().extraction_defaults, mode: "ocr", region: null, sample_fps: 6 } };
  const e = validatePresetValue({ ...v, fitting: { ...v.fitting, max_speed: 1.6 } });
  expect(Object.keys(e).sort()).toEqual(["extraction_defaults.region", "extraction_defaults.sample_fps", "fitting.max_speed"]);
});
it("flags duplicate and empty glossary terms", ...);
it("rejects an image watermark without an asset and a text watermark without text", ...);
it("validateAssetFile accepts PNG/JPEG/WebP up to 20 MB and rejects SVG and oversize", ...);
it("serverFieldErrors strips body prefixes", () => {
  expect(serverFieldErrors({ "body.value.fitting.max_speed": ["too high"] })).toEqual({ "fitting.max_speed": ["too high"] });
});
it("newPresetValue defaults match the canonical defaults", ...);   // sample_fps 2, gap 750, max_speed 1.2, auto_run_until preview_rendered, render_spec_defaults toEqual fx.defaultRenderSpec() (copied from M1 default_render_spec_value() JSON)
```

- [ ] **Step 2: Write the failing editor tests**

```tsx
it("creates a preset and enables asset upload after the first save", async () => {
  // /presets/new: type Name "Douyin 9:16"; Save -> POST /presets body.name; route -> /presets/pr1; "Image" upload enabled
});
it("saves with the loaded revision and keeps the draft on REVISION_CONFLICT", async () => {
  // GET /presets/pr1 rev 3; change Max speed to 1.3; PUT fails 409 {current_revision: 4}
  // banner "now revision 4"; Max speed input still 1.3; click Keep editing -> next PUT still expected_revision 3
});
it("draws the subtitle region on the sample frame and sends it normalized", ...);   // PUT body.value.extraction_defaults.region
it("uploads a watermark image and references the returned preset asset id", ...);   // POST /presets/pr1/assets form kind=watermark; body watermark.image_artifact_id === "pa1"
it("edits glossary terms and sends them as a mapping", ...);                       // {"抖音": "Douyin"}
it("lists only TTS-role providers and the selected provider's capability voices", ...);   // providers [llm-test translation, tts-test tts voices vi-test-1/2] -> TTS provider options [tts-test]; Voice options labels of vi-test-1/2
it("previews an uploaded watermark image from the preset asset content route", ...);    // getBlob GET /presets/pr1/assets/pa1/content; img src starts with "blob:" (URL.createObjectURL stubbed); revoked on unmount
it("asks for confirmation before deleting and then calls DELETE", ...);
it("shows server field errors next to the fitting section", ...);
```

- [ ] **Step 3: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run preset-form preset-editor`
Expected: FAIL.

- [ ] **Step 4: Implement** the modules and pages per the interfaces above.

- [ ] **Step 5: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run preset-form preset-editor`
Expected: 7 + 9 passed.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/features/presets apps/desktop/src/lib/ui apps/desktop/src/app/routes.tsx tests/ui/features/presets
git commit -m "feat(ui): add preset list and editor with regions, voice, glossary and assets"
```

---

## Task 9: Batch intake

**Files:**
- Create: `src/features/sources/intake-rows.ts`, `src/features/sources/BatchIntakePage.tsx`
- Modify: `src/features/sources/api.ts` (`createBatch`), `src/app/routes.tsx` (`paths.newBatch`)
- Test: `tests/ui/features/sources/intake.test.tsx`

**Interfaces:**
- Consumes: `listPresets`, `useNative().pickVideoFiles`, and `startBatch` (Task 3).
- Produces:

```ts
export interface IntakeRow { id: string; kind: "url" | "file"; value: string; error: string | null }
export function parseUrlLines(text: string): string[];                 // split on newlines/whitespace, trim, drop empties
export function validateRows(rows: IntakeRow[]): IntakeRow[];
// url: must parse as http(s); host must be bilibili.com, b23.tv, douyin.com, iesdouyin.com or a subdomain of the first, third or fourth
//   → else "Only Bilibili or Douyin links are supported"   (advisory; M2 parse_source_input stays authoritative)
// file: extension mp4|mov|mkv|webm|flv|m4v (case-insensitive) → else "Unsupported file type"
// duplicates (same kind and trimmed value) → later rows get "Duplicate of row N"; more than 500 rows → "At most 500 inputs per batch"
export function createBatch(api: ApiLike, projectId: string, body: BatchCreate): Promise<BatchCreateResponse>;
        // body {inputs: {kind, value}[], preset_id: string | null}; POST /projects/{projectId}/batches with projectId header
export function intakeOutcomeLabel(item: IntakeItem): string;
        // created "Added"; duplicate "Already in this project" (existing_source_id) or "Duplicate in this batch";
        // rejected → item.message ?? item.error_code
```

Behavior:
- The page has the textarea "Paste links" with an "Add links" button, an "Add video files…" button, and a rows table with "Remove" buttons. It has a "Preset" select whose first option is "No preset (manual steps)" and whose other options come from `listPresets`. It has a "Create batch and start" button that is disabled when there are no rows or any row has an error.
- Submit calls `createBatch`, then `startBatch`, then navigates to `paths.batch(projectId, response.batch.id)`. It passes the route state `{ intakeItems: response.items, startResult?: BatchStartResponse, startError?: ErrorEnvelope }`. The review page shows items that are not `created` in an "Import results" panel, using `intakeOutcomeLabel` keyed by row `index + 1`, plus `startResult.skipped` reasons.
- A 422 `VALIDATION_FAILED` whose `details.items` are present (every input rejected or duplicate) creates no batch and no navigation. Each listed row gets `intakeOutcomeLabel(item)` as its error, matched by `index`.
- A 422 with `field_errors["body.inputs.N…"]` marks row N.
- A failure of `startBatch` after a successful create still navigates, carrying `startError`.

- [ ] **Step 1: Write the failing tests**

```tsx
it("validates pasted links per row and blocks start until invalid rows are removed", async () => {
  // paste "https://www.bilibili.com/video/BV1x\nhttps://example.com/v\nhttps://www.bilibili.com/video/BV1x"
  // row 2 "Only Bilibili or Douyin links are supported"; row 3 "Duplicate of row 1"; button disabled; remove rows 2,3 -> enabled
});
it("adds picked video files as file rows", ...);         // pickVideoFiles -> ["/v/a.MP4", "/v/b.txt"] -> b.txt "Unsupported file type"
it("creates the batch with SourceInput values and the selected preset, then starts it", async () => {
  // POST /projects/p1/batches body {inputs:[{kind:"url",value:"https://www.bilibili.com/video/BV1x"},{kind:"file",value:"/v/a.MP4"}], preset_id:"pr1"}
  // reply 201 {batch:{id:"b1",…}, items:[created, created]}; then POST /batches/b1/start (projectId p1); location /projects/p1/batches/b1
});
it("sends preset_id null for no preset", ...);
it("shows per-row outcomes when every input is rejected and creates nothing", async () => {
  // POST fails 422 VALIDATION_FAILED details.items [{index:0,outcome:"duplicate",existing_source_id:"s9"},{index:1,outcome:"rejected",error_code:"SOURCE_REFERENCE_INVALID",message:"Not a video link"}]
  // row 1 "Already in this project"; row 2 "Not a video link"; no POST /batches/*/start; still on intake page
});
it("passes duplicate and rejected items to the review page", ...);   // items [created, duplicate] -> review page "Import results" lists row 2 "Duplicate in this batch"
it("navigates to review with the start error when start fails after create", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run intake`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run intake`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/sources apps/desktop/src/app/routes.tsx tests/ui/features/sources/intake.test.tsx
git commit -m "feat(ui): add URL/file batch intake with preset selection"
```

---

## Task 10: Batch review list and render-all-ready

**Files:**
- Create: `src/features/jobs/BatchReviewPage.tsx`
- Modify: `src/app/routes.tsx` (`paths.batch`)
- Test: `tests/ui/features/jobs/batch-review.test.tsx`

**Interfaces:**
- Consumes: `useBatch` (whose entry holds a `BatchView`), `useJob`, `useSync`, `renderReady`, `startBatch`, `JobActions`, `attentionLabel`, `intakeOutcomeLabel` and `paths.editor`.
- Produces: `BatchReviewPage` (route component only).

Behavior:
- The header shows "Batch", `batch.status`, "N of M done" (`completed_count + failed_count` of `input_count`) and `batch.applied_preset?.name` when it is set.
- The groups use headings, in this order, and are built from `item.review.state`: "Needs attention" (`needs_attention`), "Ready" (`ready`), "Failed" (`failed`), "In progress" (`pending` and `processing`).
- Each row shows `source.platform` and `source.source_ref`. It shows the frontier job's kind, step and progress from `useJob(review.job_id)`, falling back to `review.job_kind`/`review.job_state`. It shows `review.reasons` as a list of `attentionLabel`s. Failed rows show the reason code (for example `SOURCE_AUTH_REQUIRED`) with its label. Each row has an "Open in editor" link, plus `JobActions` with `jobId = review.job_id`, `state = useJob(...)?.state ?? review.job_state` and `errorCode = "PROVIDER_OUTCOME_UNKNOWN"` when that reason is present. So an outcome-unknown row's Retry opens the acknowledgement dialog.
- The "Render all ready (N)" button is disabled when N = 0 and has no confirmation. On click it calls `renderReady` (body `{source_ids: null}`), then `useSync().refetchBatch`, and shows `results` per source. A result with `error_code` `DEPENDENCIES_STALE` reads "Not rendered: dependencies changed — open in editor" (with `affected_ids.length` items). Any other `error_code` reads "Not rendered: <attentionLabel(code)>". A result with a `job_id` reads "Rendering".
- From route state, the page shows "Import results" for `intakeItems` that are not `created`, plus `startResult.skipped` (`source_id`, `reason`). It shows `startError` in an `ErrorBanner` with "Retry start" (`startBatch`, then refetch). A 409 `INVALID_STATE_TRANSITION` on retry-start just refetches.
- The page tracks the batch with `useBatch`. Polling and refetching are owned by the engine, and this page adds no timers.

- [ ] **Step 1: Write the failing tests**

```tsx
it("groups sources by review state with reason labels", async () => {
  // items: s1 review {state:"needs_attention", reasons:["TTS_OVERFLOW","PROVIDER_OUTCOME_UNKNOWN"], job_id:"j1", job_state:"waiting_review"},
  //        s2 ready, s3 failed reasons ["SOURCE_AUTH_REQUIRED"], s4 processing, s5 pending
  // within(group "Needs attention") has "Voice too long for its slot" and "Provider request outcome unknown"
  // failed row shows "Login or fresh cookies required" and "SOURCE_AUTH_REQUIRED"; "In progress" lists s4 and s5
});
it("updates readiness when the last job completes after the initial GET", async () => {
  // initial GET: batch rev 1 running, s1 review {state:"processing", job_id:"j1", job_state:"running", job_revision:2}
  // after live: emit {job_id:"j1", job_revision:3, state:"completed", batch_id:"b1", batch_revision:2}
  // GET /jobs/j1 -> JobView rev 3 completed; GET /batches/b1 -> rev 2 status completed, s1 review {state:"ready"}
  // "Ready" group contains s1; "Render all ready (1)" enabled
});
it("opens the acknowledgement dialog for an outcome-unknown row", ...);
it("renders all ready sources and reports stale dependencies per source", async () => {
  // POST /batches/b1/render-ready body {source_ids:null} -> results [{source_id:"s2", job_id:"r1", snapshot_id:"x"}, {source_id:"s5", error_code:"DEPENDENCIES_STALE", affected_ids:["v1"]}]
  // then GET /batches/b1; text "Not rendered: dependencies changed"
});
it("disables render all ready when nothing is ready", ...);
it("opens a source in the editor", ...);                         // memory location /projects/p1/sources/s2/editor
it("shows import results and the start error with a retry start button", ...);
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run batch-review`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run batch-review`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/jobs/BatchReviewPage.tsx apps/desktop/src/app/routes.tsx tests/ui/features/jobs/batch-review.test.tsx
git commit -m "feat(ui): add batch review list with render-all-ready"
```

---

## Task 11: Extraction setup screen

**Files:**
- Create: `src/features/sources/extraction-form.ts`, `src/features/sources/ExtractionSetupPage.tsx`, `src/features/settings/api.ts` (`listModels` and `installModel` only, if Task 12 has not created it yet)
- Modify: `src/features/sources/api.ts`, `src/app/routes.tsx` (`paths.extraction`)
- Test: `tests/ui/features/sources/extraction-setup.test.tsx`

**Interfaces:**
- Consumes: `getSource` (`SourceDetail`, including the owner additions `extraction_config` and `pending_extraction`), `FramePicker`, `RegionEditor`, `useJob`, `JobActions` and `cancelJob`.
- Produces:

```ts
export interface ExtractionFormValue { mode: ExtractionMode; region: NormRect | null; sample_fps: number;
  ocr_merge_gap_ms: number; asr_model_id: string | null; ocr_model_id: string | null }
export function formFromConfig(c: ExtractionConfig | null): ExtractionFormValue;   // null → mode "ocr", region null, 2.0, 750, nulls
export function validateExtractionForm(v: ExtractionFormValue, models: ModelState[]): Record<string, string[]>;
// keys match M3 field_errors without "body.": region (required for ocr/hybrid, isValidNormRect), sample_fps (0.5–5.0),
// ocr_merge_gap_ms (integer 0–10000), asr_model_id (required for asr/hybrid; area "asr", status "installed"),
// ocr_model_id (required for ocr/hybrid; area "ocr", status "installed")
export function saveExtractionConfig(api: ApiLike, projectId: string, sourceId: string, expectedRevision: number | null,
  v: ExtractionFormValue): Promise<ExtractionConfig>;                                  // PUT ExtractionConfigPut
export function startExtraction(api: ApiLike, projectId: string, sourceId: string, configRevision: number,
  sourceHash: string): Promise<StartExtractionResponse>;                                // {job_id, extraction_id}
export function activateExtraction(api: ApiLike, projectId: string, sourceId: string, extractionId: string,
  body: ActivateExtractionRequest): Promise<ActivateExtractionResponse>;
// settings/api.ts
export function listModels(api: ApiLike): Promise<ModelState[]>;                       // GET /models → .models
export function installModel(api: ApiLike, modelId: string): Promise<ModelInstallResponse>;
```

Behavior:
- The page loads `getSource` and `listModels`. The form's labels are "Mode", "Sample FPS", "OCR merge gap (ms)", "ASR model", "OCR model" and "Subtitle region".
- The frame picker uses `proxy_artifact_id`, falling back to `source_artifact_id` and then `thumbnail_artifact_id`. The frame uses `source.width`/`source.height`, the orientation-correct values from M2.
- Model selects list models of the matching `area`, with option text `<model_id> (<backend> <version>, <formatBytes(size_bytes)>)`. Models that are not installed (`not_installed`/`corrupt`) are disabled and suffixed with " — install in Settings". The `default` model is preselected when the field is null.
- "Save settings" PUTs with `expected_revision = detail.extraction_config?.revision ?? null`. On 409 `REVISION_CONFLICT` it shows "Settings changed elsewhere (now revision N)" with "Reload", and keeps the draft. On 422 it maps `body.*` field errors to the fields.
- "Start extraction" is enabled only when all of these hold: the form is unchanged since the last load or save; `extraction_config` is present; `source.source_hash` is non-null; and no `jobs[]` entry of kind `extract` is `queued` or `running` (checked through `useJob` as well). It sends the saved `config_revision` and `source_hash`. Hints: "Save settings before starting" when the form is dirty, and "Waiting for download" when the hash is null.
  - Errors: `SOURCE_HASH_MISMATCH` or `REVISION_CONFLICT` reloads the source and shows "Source or settings changed — check and start again". `MODEL_NOT_INSTALLED` shows "Install the model in Settings first". `SOURCE_NOT_READY` shows "Waiting for download".
  - The returned `job_id` is tracked with `useJob`, which shows progress.
- Replacement review: when `pending_extraction` is set, a panel reads "A new extraction is ready. You have edits in the current subtitles." with two actions:
  - "Use new extraction" calls `activateExtraction(pending_extraction.id, {expected_active_extraction_id: source.active_extraction_id, expected_editor_revision: source.editor_revision, replace_edited: true})`.
  - "Keep current subtitles" calls `cancelJob(pending_extraction.job_id)` (R17: cancelling leaves the active set unchanged).
  Either action then reloads the source. A 409 `REVISION_CONFLICT` reloads the source and shows "Subtitles changed — review again".

- [ ] **Step 1: Write the failing tests**

```tsx
it("requires a region for OCR and an installed model of the right area", ...);   // ocr model status "corrupt" -> disabled option; error under "OCR model"
it("saves the config with the expected revision and starts only the saved revision", async () => {
  // extraction_config rev 2; change Sample FPS to 3 -> Start disabled with "Save settings before starting"
  // Save -> PUT /sources/s1/extraction-config {expected_revision:2, mode:"ocr", region:{…}, sample_fps:3, ocr_merge_gap_ms:750, asr_model_id:null, ocr_model_id:"rapidocr-v1"} -> rev 3
  // Start -> POST /sources/s1/extract {config_revision:3, source_hash:"h"} -> {job_id:"jx", extraction_id:"e2"}; progress tracked for jx
});
it("sends expected_revision null when the source has no config yet", ...);
it("disables start until the source is downloaded", ...);       // source.source_hash null -> "Waiting for download"
it("keeps the draft on a config revision conflict", ...);
it("maps M3 field errors to fields", ...);                      // 422 field_errors {"body.sample_fps": ["…"]}
it("activates the pending extraction with the expected active extraction and editor revision", ...);
it("keeps current subtitles by cancelling the waiting extract job", ...);    // POST /jobs/<pending_extraction.job_id>/cancel
it("sends the region normalized from the orientation-correct frame", ...);   // width 1080 height 1920 frame; drag -> region within [0,1]
```

- [ ] **Step 2: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run extraction-setup`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run extraction-setup`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/features/sources apps/desktop/src/features/settings/api.ts apps/desktop/src/app/routes.tsx tests/ui/features/sources/extraction-setup.test.tsx
git commit -m "feat(ui): add extraction setup with saved-revision start and replacement review"
```

---

## Task 12: Settings — providers, spend, keys, cookies, yt-dlp, models, pending charges

**Files:**
- Create or modify: `src/features/settings/api.ts`
- Create: `src/features/settings/{SettingsPage,ProvidersSection,SourceCredentialsSection,ToolsSection,ModelsSection,PendingChargesSection,AboutSection}.tsx`, `src/features/settings/provider-form.ts`
- Modify: `src/app/routes.tsx` (`/settings`)
- Test: `tests/ui/features/settings/providers.test.tsx`, `credentials-tools-models.test.tsx`, `pending-charges.test.tsx`

**Interfaces:**
- Consumes: `useSync().onJobEvent`, `JobActions`, `listSources`, `ConfirmDialog` and `formatBytes`.
- Produces:

```ts
export function getProviderSettings(api: ApiLike): Promise<ProviderSettingsResponse>;
export function putProviderSettings(api: ApiLike, body: ProviderSettingsPut): Promise<ProviderSettingsResponse>;
export function putProviderKey(api: ApiLike, providerId: string, value: string): Promise<ProviderCredentialState>;
export function deleteProviderKey(api: ApiLike, providerId: string): Promise<ProviderCredentialState>;
export function listSourceCredentials(api: ApiLike): Promise<SourceCredentialView[]>;
export function importSourceCookies(api: ApiLike, platform: "bilibili" | "douyin", file: File): Promise<SourceCredentialView>;  // putForm field "file"
export function deleteSourceCookies(api: ApiLike, platform: "bilibili" | "douyin"): Promise<void>;
export function getTools(api: ApiLike): Promise<ToolsState>;
export function updateYtDlp(api: ApiLike): Promise<JobAccepted>;
export function rollbackYtDlp(api: ApiLike): Promise<ToolsState>;
export function getHealth(api: ApiLike): Promise<HealthResponse>;
// listModels / installModel from Task 11
// provider-form.ts
export interface ProviderRow { provider_id: string; role: "translation" | "tts"; adapter: string; model: string;
  options: Record<string, string>; unit_price: string; daily_cap: string;            // text inputs
  view: ProviderSettingsView | null }                                                // null for a newly added row
export function rowsFromResponse(r: ProviderSettingsResponse): ProviderRow[];
export function toProviderSettingsPut(rows: ProviderRow[]): ProviderSettingsPut;
// exactly ProviderSettingsItem fields: provider_id, role, adapter, model ("" → null), options, unit_price/daily_cap ("" → null, else Number)
export function validateProviderRows(rows: ProviderRow[]): Record<string, string>;
// keys "providers.<i>.<field>" like M4's field_errors: provider_id /^[a-z0-9][a-z0-9_-]{0,39}$/ and unique; adapter non-empty;
// unit_price/daily_cap empty or finite >= 0 ("abc" → "Enter a number", "-1" → "Must be 0 or more")
```

Sections, in order:
1. **"Providers"** (M4 has no global provider selection; presets choose provider, model and voice):
   - There is one card per `ProviderSettingsView`, showing `provider_id`, `role`, `adapter` and "Key saved" or "No key".
   - Each card has a "Model" text input (placeholder `capabilities.default_model`), one text input per `capabilities.option_keys` entry (labelled with the key, for example "region"), "Price per <billing_unit>" and "Daily cap (configured monetary unit)". It shows "Reserved/used today: X (configured monetary unit)". `unit_price` is monetary units per `<billing_unit>`, while `daily_cap` and `usage_today` are monetary amounts, never token/character counts. The current API has no currency code: do not invent USD/VND; show the literal "configured monetary unit" unless the owner adds a currency field.
   - When `daily_cap` is empty the card warns: "No daily cap: requests to this provider are refused until you set one."
   - "Add provider" appends a row with inputs "Provider ID", "Role" (translation/tts) and "Adapter". There is no adapter catalog route, so the adapter is free text that M4 validates (422 `providers.<i>.adapter`). "Remove provider" asks for confirmation ("Remove <id>? Its stored key is deleted too.").
   - "Save provider settings" PUTs `toProviderSettingsPut(rows)` (full replacement) and replaces the rows with the response. A 422 maps `field_errors["providers.<i>.<field>"]` onto row i.
   - API key: each saved card (not a new row) has a `type="password"` input labelled "API key for <provider_id>" with `autocomplete="off"`, and a "Save key" button. Submitting calls `putProviderKey`. The input is cleared immediately on success and on failure, and `key_present` is set from the response. "Delete key" asks for confirmation ("Delete the stored key for <provider_id>?") and then calls `deleteProviderKey`.
2. **"Source cookies"**:
   - There is one block per `SourceCredentialView` (always bilibili, then douyin). When `present` is false it shows "No cookies imported". Otherwise it shows `status` (`unverified` "Not yet used", `working` "Working", `failing` "Failing"), the imported, last-success and last-failure times, and `last_failure_code`, plus the hint "Fresh cookies needed — re-import cookies or update yt-dlp" for `SOURCE_AUTH_REQUIRED`.
   - Each block has `<input type="file" accept=".txt,text/plain">` labelled "Import cookies.txt for <Platform>", which uploads through `importSourceCookies`. A 422 `CREDENTIAL_INVALID` shows `field_errors.file`.
   - "Remove cookies" asks for confirmation. Cookie contents are never shown.
3. **"Download tool (yt-dlp)"**:
   - The section shows `ytdlp.active?.version` ("Not installed" when null), with `installed_at`, and `ytdlp.previous?.version`.
   - "Update yt-dlp" calls `updateYtDlp` and tracks `job_id`. On load it also tracks `ytdlp.update_job?.id` and shows `useJob` or event progress.
   - On a `JOB_TERMINAL_OR_REVIEW` event for that job, the section refetches `getTools`. When the event state is `failed` it shows "Update failed — the previous version is still active".
   - "Roll back to <previous.version>" is enabled when `previous` is set and no update job is running. It calls `rollbackYtDlp` and replaces the state with the response. Errors: 409 `TOOL_UPDATE_IN_PROGRESS` shows "An update is running", 409 `TOOL_ROLLBACK_UNAVAILABLE` shows "No previous version", and 502 `TOOL_SMOKE_TEST_FAILED` shows "Previous version failed its check; current version kept".
4. **"Models"**:
   - The section groups `ModelState`s by `area` (OCR, ASR, Separation). Each row shows `model_id`, `backend`, `version`, `formatBytes(size_bytes)`, `license`, "Default" when `default` is true, and a status: `installed` "Installed" (with `installed_at`), `not_installed` with an "Install" button, or `corrupt` "Damaged" with a "Reinstall" button.
   - Install calls `installModel`. A response with `status` "installed" refetches the list. Otherwise the section tracks `job_id`, and on load it also tracks `install_job_id`, with a progress bar from events.
   - The section refetches `listModels` on a terminal event. A failed install shows "Install failed" and the button again. Models are never installed implicitly.
5. **"Requests with unknown outcome"** (`PendingChargesSection`): when a project is open, it scans that project's source summaries (`listSources`, following `next_cursor` up to 500 items) for `review.reasons` containing `PROVIDER_OUTCOME_UNKNOWN`. It lists those rows (`source.source_ref`, `review.job_kind`) with `JobActions` (`jobId = review.job_id`, `errorCode = "PROVIDER_OUTCOME_UNKNOWN"`), whose Retry runs the acknowledgement flow from Task 5. With no project it reads "Open a project to review its pending provider requests."
6. **"About"**: `getHealth` shows `app_version`, `api_version`, `ffmpeg_version`, `ytdlp_version`, the `ocr`/`asr`/`separation` status and backend, and `selected_encoder`. A `null` value shows "Not available".

The settings page needs no project header, except for the `listSources` call in section 5. Model and tool jobs are tracked through events and list refetches, never through `GET /jobs`.

- [ ] **Step 1: Write the failing provider tests**

```tsx
it("provider key input is cleared after save and never persisted", async () => {
  // GET /settings/providers -> providers [fx.providerView({provider_id:"azure-tts", role:"tts", key_present:false})]
  // type "sk-test-123" into "API key for azure-tts"; Save key -> PUT /settings/providers/azure-tts/credential {value:"sk-test-123"}
  // -> {provider_id:"azure-tts", key_present:true}; input value === ""; "Key saved" shown
  // expect(JSON.stringify(localStorage)).not.toContain("sk-test-123")
  // expect(JSON.stringify(useSyncStore.getState())).not.toContain("sk-test-123") and same for useConnectionStore/useProjectStore
  // expect(document.body.innerHTML).not.toContain("sk-test-123")
});
it("clears the key input even when saving fails", ...);
it("confirms before deleting a provider key", ...);
it("puts the full provider list with exact ProviderSettingsItem fields", async () => {
  // edit Price "0.016", Daily cap "" on llm-test (options {effort:"high"}) -> PUT /settings/providers body
  // {providers:[{provider_id:"llm-test", role:"translation", adapter:"fake_llm", model:"m1", options:{effort:"high"}, unit_price:0.016, daily_cap:null}, …]}
  // body has no key_present, billing_unit, capabilities or usage_today
});
it("validates price and cap and blocks save", ...);              // Price "abc" -> "Enter a number"; Save disabled
it("warns when no daily cap is configured", ...);
it("adds a provider row and maps server field errors onto it", ...);   // 422 field_errors {"providers.1.adapter": ["unknown adapter"]}
```

- [ ] **Step 2: Write the failing credentials/tools/models tests**

```tsx
it("imports cookies.txt with a multipart PUT and shows status without contents", ...);   // putForm path /settings/source-credentials/douyin; form.get("file") is the File
it("shows the re-import hint for SOURCE_AUTH_REQUIRED", ...);
it("tracks a yt-dlp update job by events and refetches tools on completion", async () => {
  // POST /tools/yt-dlp/update -> {job_id:"t1"}; emit {job_id:"t1", job_revision:2, state:"running", progress:0.5, project_id:null}
  // progressbar 0.5; emit completed rev 3 -> GET /tools -> {ytdlp:{active:{version:"2026.12.01"}, previous:{version:"2026.10.01"}, update_job:null}}
  // no GET /jobs/t1 issued
});
it("reports a failed update and keeps showing the old active version", ...);
it("rolls back to the previous version and shows smoke-test failure", ...);   // 502 TOOL_SMOKE_TEST_FAILED copy
it("installs a model explicitly and refetches models when the job ends", ...); // POST /models/m1/install -> 202 {model_id:"m1", status:"installing", job_id:"mi1"}
it("resumes tracking an install already in progress on load", ...);  // install_job_id "m9" -> progress from events
it("offers reinstall for a corrupt model", ...);
```

- [ ] **Step 3: Write the failing pending-charges tests**

```tsx
it("lists outcome-unknown sources of the open project and retries with acknowledgement", ...);  // review.reasons ["PROVIDER_OUTCOME_UNKNOWN"], job_id "jt"
it("asks to open a project when none is open", ...);
```

- [ ] **Step 4: Run to verify failure**

Run: `pnpm --filter desktop exec vitest run settings`
Expected: FAIL.

- [ ] **Step 5: Implement** the sections, `provider-form.ts` and the page.

- [ ] **Step 6: Run to verify pass**

Run: `pnpm --filter desktop exec vitest run settings`
Expected: 7 + 8 + 2 passed.

- [ ] **Step 7: Commit**

```bash
git add apps/desktop/src/features/settings apps/desktop/src/app/routes.tsx tests/ui/features/settings
git commit -m "feat(ui): add settings for providers, spend, keys, cookies, yt-dlp and models"
```

---

## Task 13: Reload/restart integration tests and final verification

**Files:**
- Test: `tests/ui/integration/reload-and-restart.test.tsx`
- Modify: whatever the tests expose (expected: none)

**Interfaces:**
- Consumes: everything above, through `renderApp`.
- Produces: nothing new.

- [ ] **Step 1: Write the integration tests** (canonical Task 9 test list)

```tsx
it("app reload while a job is running shows live progress and final readiness", async () => {
  // fresh renderApp at /projects/p1/batches/b1 (simulates reload: empty stores, new engine)
  // GET /projects/p1; socket authenticates; GET /batches/b1 -> s1 review {state:"processing", job_id:"j1", job_state:"running", job_revision:5}
  // emit progress rev 6 (0.7) -> progressbar 0.7; emit completed rev 7 batch_revision 3 ->
  // GET /jobs/j1 (JobView rev 7) + GET /batches/b1 (rev 3, s1 review.state "ready") -> "Ready" group lists s1
});
it("reopens the project with the new connection after a sidecar restart", async () => {
  // api1 for {base_url:"http://127.0.0.1:5000", token:"a"}, api2 for {:5001, "b"} via createApi(conn) switch
  // at /projects/p1/batches/b1 live on api1/socket0
  // sidecar.setState unavailable -> overlay; setState ready with port 5001 token "b"
  // expect sockets[0].closed; sockets[1].conn.token === "b"
  // api2.calls include GET /projects/p1 and GET /batches/b1; api1 receives no call after the restart
  // batch page content still rendered after overlay disappears
});
it("an older GET response arriving after a newer event is discarded in the UI", async () => {
  // batch page; refetch GET /jobs/j1 deferred; emit rev 9 completed; resolve deferred with rev 8 running
  // row shows completed state (step text from rev 9), not running
});
it("a project deleted while the engine restarted shows Project not found", ...);   // api2 GET /projects/p1 -> 404
```

- [ ] **Step 2: Run to verify behavior**

Run: `pnpm --filter desktop exec vitest run reload-and-restart`
Expected: 4 passed. These tests exercise code from Tasks 2–10. Any failure is a defect in the owning task's code, so fix it there and rerun that task's tests too.

- [ ] **Step 3: Final verification**

Run: `pnpm --filter desktop api:types && pnpm --filter desktop typecheck && pnpm --filter desktop lint && pnpm --filter desktop test && (cd apps/desktop/src-tauri && cargo test && cargo clippy -- -D warnings) && ! grep -rn "TODO(M2..M5 schema)" apps/desktop/src`
Expected: all checks pass, and no placeholder alias remains. The aliases must be resolved against M2–M5's generated schema. A missing field is reported to the owning milestone, not patched with a local type.

Run: `make check`
Expected: passes.

- [ ] **Step 4: Manual smoke (Mac)**

With `FRAMEFLOW_SIDECAR_CMD` set, run `pnpm --filter desktop tauri dev`. Create a project in a folder whose name contains Vietnamese characters, create a preset, paste a local MP4 file batch, and watch the review list progress. Then kill the sidecar process (`pkill -f frameflow.sidecar`), confirm the overlay with the stderr tail appears, click "Restart engine", and confirm the batch page refetches.

Expected: as described. Record the result in the execution log as observed, or as blocked if the M2–M5 routes are not implemented yet.

- [ ] **Step 5: Commit**

```bash
git add tests/ui/integration apps/desktop/src
git commit -m "test(ui): cover reload, sidecar restart and stale response ordering"
```

---

## Self-review

1. **Spec coverage, canonical Task 9 bullets:**
   - Startup states → Task 2.
   - Project create, open and recent, and root-folder selection → Task 4.
   - Preset list and editor (region on a sample frame, watermark and mask placement, voice, glossary, fitting, `auto_run_until`, asset upload) → Tasks 7–8.
   - URL/file intake with preset selection, per-row validation and removal → Task 9.
   - Batch review (ready, needs_attention with reasons, failed), open in editor, render all ready → Task 10.
   - Source cards (thumbnail, platform, duration, extraction and output status) → Task 6.
   - Refetch on terminal and review events, and the "last job completing after the initial GET" test → Task 3 (engine), Task 10 (UI) and Task 13.
   - Extraction setup (mode, region on the orientation-correct frame, sample FPS, installed models, replacement review, start only a saved revision) → Task 11.
   - Settings (providers, models and voices, spend caps and unit prices, key presence/write/delete, cookie import and status, yt-dlp version, update and rollback, explicit model install and progress, outcome_unknown retry with acknowledgement) → Task 12, with Task 5 for the dialog.
   - Reconnect protocol (buffer, GET, revision-ordered apply, 15 s polling) → Task 3.
   - Retry, cancel and open folder, with confirmation only for destructive actions → Tasks 5, 8 and 12.
   - App reload, project reopen after a sidecar restart, and an older GET after a newer event → Task 13 (and Task 3).
2. **Step scan:** every code step names its files, signatures and pinned values. The algorithm blocks are limited to the revision rule and the engine protocol, which the tests do not fully determine. Copy that the tests depend on is given verbatim.
3. **Type consistency:**
   - `ApiLike` (Task 1) is used by every `api.ts`.
   - `JobEntry` and `useJob(jobId, fallback)` (Task 3) are used in Tasks 5, 6, 10 and 12.
   - `paths.*` (Task 2) is used in Tasks 4, 6 and 9–11.
   - `NormRect` (Task 7) is used in Tasks 8 and 11.
   - `listModels` (Task 11) is used in Tasks 8 and 12.
   - `getProviderSettings` (Task 12, returns `ProviderSettingsResponse`) is used in Task 8, with an ordering note.
   - Owner schema names (`BatchView`, `BatchSourceItem`, `SourceReviewModel`, `SourceSummaryModel`, `SourceDetail`, `JobView`, `ModelState`, `ProviderSettingsView`, `ToolsState`, `SourceCredentialView`) appear only through `types.ts` aliases. The review frontier (`review.job_id/job_state/job_revision`) reaches the store through `applyReviewRef` (Task 3), and is used by Tasks 6, 10, 12 and 13.
   - `retryJob(api, projectId, jobId, acknowledgePossibleCharge)` matches the M5 retry body `acknowledge_possible_charge`.
4. **Review Focus:** there are five items, and each is pinned by a named test in its owning task (Tasks 3, 3, 13, 5 and 7).
5. **Proportion:** the code blocks are signatures, tests and two algorithm sketches. No component bodies are included.

## Contradictions and gaps resolved by decision in this plan

1. **Payload shapes for M2–M5 routes** (`full-implementation.md:352-385`, `485-490`). Resolved by R16: "Consumed payloads" now uses the owners' schemas. The two extraction fields on `SourceDetail` are provided by M3 (see "Owner additions M6 relies on"). M6 also needs no adapter catalog: M4 has no route that lists registered adapters, so "Add provider" takes a free-text adapter that M4 validates.
2. **No endpoint lists a project's batches** (`full-implementation.md:358-361`, `485`). The library derives batch IDs from `SourceSummaryModel.source.batch_id` in `GET /projects/{id}/sources`.
3. **`GET /jobs/{id}` requires `X-FrameFlow-Project`** (`full-implementation.md:395`; M1 `m1-foundation.md` Task 13 `require_project`). Project-less `tool_update` and `model_install` jobs are followed through events and refetches of `GET /tools` and `GET /models`. The engine never calls `GET /jobs` without a project.
4. **The "greater revision" rule drops full job data when an event and a GET share a revision** (`full-implementation.md:406`). An equal-revision GET is accepted once, to complete an event-derived entry (Task 3). Equal revision means the same committed row, so this cannot regress state.
5. **Open-folder needs a native command, and M1 defines none** (`m1-foundation.md:1940`). M6 adds `reveal_in_folder` and `validate_reveal_target` under M1's "new commands go in `commands.rs`" rule.
6. **Cookie import is a multipart PUT** (`full-implementation.md:382`), but M1's `ApiClient` only has `postForm` (`m1-foundation.md:1920`). M6 adds `putForm`.
7. **"Keep the old set" on replacement review has no endpoint.** Only activation exists (`full-implementation.md:191`, `368`). The UI cancels the `waiting_review` extract job, which is an allowed transition (`full-implementation.md:333`). Accepted as R17.
8. **yt-dlp rollback is described as a job** (`full-implementation.md:383`), but `JobKind` has no rollback kind (`full-implementation.md:239`) and rollback is a single-transaction `is_active` switch (`full-implementation.md:294`). Accepted as R17: M2's rollback returns `ToolsState` synchronously.
9. **Presets are app-wide, but region selection needs a sample frame** (`full-implementation.md:115`, `645`). The sample is taken from a source of the open project, or from a neutral aspect frame when no project is open.
10. **`SourceVideo.thumbnail_path` is a relative path, but media access takes an artifact ID** (`full-implementation.md:140`, `377`). Resolved by M2: `SourceSummaryModel`/`SourceDetail` carry `thumbnail_artifact_id`, `source_artifact_id` and `proxy_artifact_id`.
11. **Review state for a source that is still in progress** (`full-implementation.md:346`, `359`). Resolved by M2's `SourceReviewModel.state` (`pending`, `processing`, `ready`, `needs_attention`, `failed`; R7). M6 groups `pending` and `processing` as "In progress".
12. **The canonical plan places "outcome_unknown retry" under settings** (`full-implementation.md:651`), but no endpoint lists such jobs. Settings scans the open project's source summaries. The same acknowledgement dialog is used in batch review, source cards and settings.
13. **Whether `needs_review` is a terminal batch status for polling is not stated** (`full-implementation.md:406`, `440`). M6 treats it as non-terminal, because other sources may still be running, and keeps polling.
14. **The design doc names React Router** (`frame-flow-phase-1-design.md:133`), but the canonical technology list omits it (`full-implementation.md:22`). M6 uses React Router 7 with `HashRouter`, which is safe under `tauri://` origins.
15. **M1's route-ownership table disagrees with the canonical ownership list** (`m1-foundation.md:1848-1849` vs `full-implementation.md:485`, `489`). It gives `assets.py` to "render/editor" and puts `GET /sources/{id}/preview` in `render.py`, while the canonical list gives them to M2 and M7. This does not affect M6, which follows the canonical section. M2 follows the canonical list too (M2 decision 13).
16. **The editor route belongs to M7.** M6 registers `paths.editor` with `EditorRoutePlaceholder`, and M7 replaces only that route's element in `src/app/routes.tsx`.
17. **Preset watermark preview.** Resolved by R15: `GET /presets/{preset_id}/assets/{asset_id}/content` requires the API token, so an `<img src>` cannot load it directly. M6 adds `ApiClient.getBlob` and shows the image through an object URL (Task 8).
18. **Provider selection is per preset, not global.** M4's `ProviderSettingsResponse` has no selected translation or TTS provider. The settings page edits provider configs, spend values and keys. The preset editor picks `voice.provider`/`voice_id` and `translation_profile.provider` from the configured providers by `role`, and uses `capabilities.voices`. There is no model list, so model is a text input with `capabilities.default_model` as placeholder.
19. **`BatchSourceItem` has no `current_job`.** Batch rows use the review frontier (`job_id`, `job_kind`, `job_state`, `job_revision`). The store takes it as a partial entry under the job revision rule (`applyReviewRef`). The outcome-unknown dialog is triggered by the reason `PROVIDER_OUTCOME_UNKNOWN`.
20. **Batch create response.** Rejected and duplicate inputs are not persisted as rows; they appear only in `BatchCreateResponse.items`, or in `details.items` of a 422 when nothing was created. The intake page passes them to the review page as route state, so they are lost on reload. This is acceptable because they describe a one-time import.
