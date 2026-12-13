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
