export type RecapStep = "import" | "understanding" | "script" | "voice" | "render";
export type RecapItemStatus = "queued" | "importing" | "understanding" | "needs_review" | "scripted" | "narrating" | "narrated" | "rendering" | "rendered" | "failed" | "cancelled";
export type RecapJobStatus = "queued" | "running" | "paused" | "failed" | "cancelled" | "completed";

export interface RecapProject {
  id: string;
  project_id: string;
  name: string;
  language: string;
  status: string;
  revision: number;
  settings?: Record<string, unknown>;
}

export interface RecapItem {
  id: string;
  recap_project_id: string;
  ordinal: number;
  status: RecapItemStatus | string;
  revision: number;
  source_kind?: string;
  source_url?: string | null;
  duration_ms?: number | null;
  error_code?: string | null;
  error_message?: string | null;
  progress?: number | null;
}

export interface RecapJob {
  id: string;
  project_id: string;
  recap_project_id: string;
  item_id?: string | null;
  stage: string;
  input_revision: number;
  status: RecapJobStatus | string;
  error_code?: string | null;
  error_message?: string | null;
  checkpoint_artifact_id?: string | null;
  input_hash?: string | null;
  created_at?: string;
  progress?: number | null;
}

export interface RecapScript {
  id: string;
  recap_item_id: string;
  version: number;
  language: string;
  style: string;
  text: string;
  scene_segments: { segments?: ScriptSegment[]; [key: string]: unknown } | ScriptSegment[];
  status: "draft" | "needs_review" | "approved" | string;
  created_at?: string;
}

export interface ScriptSegment {
  scene_id: string;
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface RecapNarration {
  id: string;
  recap_item_id: string;
  script_id: string;
  voice_id: string;
  status: string;
  duration_ms?: number | null;
}

export interface RecapVoice {
  voice_id: string;
  label: string;
  provider_id: string;
  local: boolean;
  available: boolean;
}

export interface MixSettings {
  original_volume: number;
  narration_volume: number;
  original_muted: boolean;
  ducking: boolean;
}

export interface RecapTimeline {
  recap_project_id: string;
  version: number;
  item_order: string[];
  status: string;
  output_artifact_id?: string | null;
}

export interface RecapError {
  code?: string;
  message: string;
}

export interface RecapImportFailure { status: "failed"; error_code?: string; error_message?: string; }

export interface RecapItemState {
  progress: number;
  error: RecapError | null;
  job: RecapJob | null;
  narration?: RecapNarration;
}
