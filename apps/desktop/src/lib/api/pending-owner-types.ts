// Local stand-ins for owner schemas that are not in the generated `schema.d.ts` at base 32e7d2c.
// Each shape is copied from the owner plan's documented API model. Feature code imports these only
// through `types.ts`. Remove each block once the owner's routes are merged and `api:types` regenerates them.
import type { components } from "./schema";

type S = components["schemas"];

// TODO(M5): replace with generated type — M5 plan, Task "jobs routes": JobView (GET /jobs/{id}, cancel, retry).
export interface JobView {
  id: string; project_id: string | null; source_video_id: string | null; kind: S["JobKind"]; state: S["JobState"]; step: string;
  revision: number; attempts: number; max_attempts: number; active_attempt_id: string | null; next_job_id: string | null;
  queue_position: number | null; error_code: string | null; error_detail: string | null; error_class: string | null;
  output_artifact: unknown | null; snapshot_id: string | null; attempt_history: unknown[];
  created_at: string; started_at: string | null; finished_at: string | null; updated_at: string;
}
// TODO(M5): replace with generated type — RetryRequest (POST /jobs/{id}/retry).
export interface RetryRequest { acknowledge_possible_charge: boolean }
// TODO(M5): replace with generated type — BatchStartResponse (POST /batches/{id}/start).
export interface BatchStartResponse {
  batch_id: string; batch_revision: number; status: S["BatchStatus"];
  started: { source_id: string; job_ids: string[] }[];
  skipped: { source_id: string; reason: string }[];
}
// TODO(M5): replace with generated type — RenderReadyRequest (POST /batches/{id}/render-ready).
export interface RenderReadyRequest { source_ids: string[] | null }
// TODO(M5): replace with generated type — RenderReadyResponse.
export interface RenderReadyResponse {
  batch_id: string;
  results: { source_id: string; snapshot_id: string | null; job_id: string | null; error_code: string | null; affected_ids: string[] }[];
}

// M4 provider settings types are generated now (schema.d.ts); they are aliased in types.ts.

// --- M7 editor wire types ---------------------------------------------------------------------
// The Python models exist (engine/frameflow/api/schemas/editor.py), but no route references them
// until M7 Tasks 4–5 (GET/PUT /sources/{id}/editor), so `api:types` cannot generate them yet.
// Shapes copy the M7 plan / Python models verbatim. Remove this block when those routes land.
// TODO(M7 Task 4/5): replace with generated types.
export type TranslationStatus = "pending" | "complete" | "stale" | "context_stale" | "failed";
export type ReviewStatus = "untouched" | "edited" | "needs_review" | "approved";
export interface TextPart { draft_id: string; source_text: string; translated_text: string | null }
export interface CreateCommand {
  op: "create"; draft_id: string; start_ms: number; end_ms: number; source_text: string;
  translated_text?: string | null; voice_enabled?: boolean;
}
export interface PatchCommand {
  op: "patch"; id: string; start_ms?: number | null; end_ms?: number | null; source_text?: string | null;
  translated_text?: string | null; voice_enabled?: boolean | null; review_status?: ReviewStatus | null;
}
export interface SplitCommand { op: "split"; id: string; at_ms: number; left: TextPart; right: TextPart }
export interface MergeCommand { op: "merge"; ids: string[]; draft_id: string; source_text: string; translated_text: string | null }
export interface DeleteCommand { op: "delete"; id: string }
export interface EditorSaveRequest {
  expected_editor_revision: number; expected_active_extraction_id: string | null;
  commands?: (CreateCommand | PatchCommand | SplitCommand | MergeCommand | DeleteCommand)[];
  render_spec: S["RenderSpecValue"]; localization_settings?: S["LocalizationSettings"] | null;
}
export interface SegmentVoiceState {
  state: "ready" | "stale" | "failed" | "missing" | "disabled";
  voice_artifact_id: string | null; artifact_id: string | null; duration_ms: number | null;
}
export interface EditorSegment {
  id: string; ordinal: number; start_ms: number; end_ms: number; source_text: string; translated_text: string | null;
  source_confidence: number | null; translation_status: TranslationStatus; review_status: ReviewStatus;
  voice_enabled: boolean; content_hash: string; voice: SegmentVoiceState;
}
export interface VoiceTrackState { artifact_id: string | null; state: "current" | "stale" | "missing" }
export interface OutputState {
  state: "none" | "current" | "stale"; job_id: string | null; job_state: S["JobState"] | null;
  snapshot_id: string | null; editor_revision: number | null; artifact_id: string | null;
}
export interface DependencyStatus {
  media: "ready" | "missing";
  translation_pending: string[]; translation_stale: string[]; translation_context_stale: string[]; translation_failed: string[];
  voice_missing: string[]; voice_stale: string[]; voice_failed: string[]; needs_review: string[];
  voice_track: VoiceTrackState; separation: "not_needed" | "ready" | "missing";
  render: OutputState; preview_render: OutputState;
}
export interface ExtractionSummary { id: string; mode: S["ExtractionMode"]; status: S["ExtractionStatus"] }
export interface AssetRef { artifact_id: string; kind: "watermark" | "font" | "music"; sha256: string; size_bytes: number; file_name: string; created_at: string }
export interface EditorState {
  source_id: string; project_id: string; editor_revision: number; active_extraction_id: string | null;
  extraction: ExtractionSummary | null; duration_ms: number | null; width: number | null; height: number | null; frame_rate: number | null;
  segments: EditorSegment[]; render_spec: S["RenderSpecValue"]; render_spec_revision: number | null;
  localization_settings: S["LocalizationSettings"] | null; dependencies: DependencyStatus; assets: AssetRef[];
}
export interface EditorSaveResponse { state: EditorState; id_map: Record<string, string> }
// TODO(M7 Task 6): replace with generated PreviewGeometry when preview routes land.
export interface PreviewGeometry {
  source_width: number; source_height: number;
  crop_x: number; crop_y: number; crop_width: number; crop_height: number;
  output_width: number; output_height: number;
  content_x: number; content_y: number; content_width: number; content_height: number;
}
