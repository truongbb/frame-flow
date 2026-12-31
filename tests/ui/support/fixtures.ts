import type {
  BatchSourceItem, BatchPage, BatchView, IntakeItem, Job, JobEvent, JobView, ModelState, Preset, PresetValue, Project, ProviderSettingsResponse,
  ProviderSettingsView, RenderSpecValue, SourceCredentialView, SourceDetail, SourceReviewModel, SourceSummaryModel, ToolsState,
} from "@/lib/api/types";

export type DeepPartial<T> = T extends (infer U)[] ? U[] : T extends object ? { [K in keyof T]?: DeepPartial<T[K]> | null } : T;

function isPlain(v: unknown): v is Record<string, unknown> { return typeof v === "object" && v !== null && !Array.isArray(v); }
export function merge<T>(base: T, over?: unknown): T {
  if (!isPlain(over) || !isPlain(base)) return (over === undefined ? base : over) as T;
  const out: Record<string, unknown> = { ...base };
  for (const [k, v] of Object.entries(over)) out[k] = isPlain(v) && isPlain(out[k]) ? merge(out[k], v) : v;
  return out as T;
}
const T0 = "2026-12-11T08:00:00.000Z";

const defaultRenderSpec = (): Required<RenderSpecValue> => ({
  subtitle_style: { font_artifact_id: null, font_family: "Noto Sans", font_size_px: 48, font_weight: 400, primary_color: "#FFFFFFFF", outline_color: "#000000FF", outline_px: 3.0, background_direction: "horizontal", background_shape: "square", background_radius_px: 12, shadow_px: 0.0, alignment: 2, margin_left_px: 40, margin_right_px: 40, margin_vertical_px: 60 },
  masks: [], watermarks: [], subtitle_box: null, subtitle_box_mask_id: null, subtitle_cover: "main", subtitle_regions: [], user_style_fields: [], subtitle_box_user_set: false,
  transform: { crop_preset: "original", crop_rect: null, target_width: null, target_height: null, mirror: false, speed: 1.0, zoom: 1.0, trim_start_ms: 0, trim_end_ms: null },
  audio: { original_volume: 1.0, voice_volume: 1.0, music_mode: "original", vocals_volume: 0.15, music_artifact_id: null, music_name: null, music_volume: 0.3 },
  output: { container: "mp4", video_codec: "h264", audio_codec: "aac", video_bitrate_kbps: null, quality_preset: "balanced" },
});

function presetValue(o?: DeepPartial<PresetValue>): PresetValue {
  const spec = defaultRenderSpec();
  return merge<PresetValue>({
    name: "Douyin 9:16",
    extraction_defaults: { mode: "ocr", region: { x: 0.1, y: 0.8, width: 0.8, height: 0.15 }, sample_fps: 2.0, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: "rapidocr-v1" },
    render_spec_defaults: {
      ...spec,
      masks: [{ id: "m1", rect: { x: 0.7, y: 0.05, width: 0.25, height: 0.08 }, mode: "blur", blur_radius: 12, fill_rgba: null, enabled: true }],
      watermarks: [{ id: "w1", kind: "image", rect: { x: 0.02, y: 0.02, width: 0.2, height: 0.1 }, image_artifact_id: "pa1", text: null, opacity: 0.8, enabled: true }],
      transform: { ...spec.transform, crop_preset: "9:16", target_width: 1080, target_height: 1920 },
    },
    voice: { provider: "tts-test", model: "default", voice_id: "vi-test-1" },
    translation_profile: { provider: "llm-test", model: "m1", prompt_revision: 1, glossary: { "抖音": "Douyin" }, speaking_rate_sps: 4.5 },
    fitting: { max_speed: 1.2, allow_gap_borrow: true, auto_shorten: true },
    separation: "off",
    auto_run_until: "preview_rendered",
  }, o);
}
function job(o?: DeepPartial<Job>): Job {
  return merge<Job>({
    id: "j1", project_id: "p1", source_video_id: "s1", kind: "download", state: "running", step: "downloading", revision: 1,
    attempts: 1, max_attempts: 3, active_attempt_id: null, error_code: null, error_detail: null, finished_at: null, started_at: T0,
    input_snapshot_hash: "h", next_job_id: null, output_artifact_id: null, queue_position: null, created_at: T0, updated_at: T0,
  }, o);
}
function review(o?: DeepPartial<SourceReviewModel>): SourceReviewModel {
  return merge<SourceReviewModel>({ state: "processing", reasons: [], job_id: "j1", job_kind: "download", job_state: "running", job_revision: 1, exportable: o?.state === "ready" }, o);
}
function source(o?: unknown): SourceSummaryModel["source"] {
  return merge<SourceSummaryModel["source"]>({
    id: "s1", project_id: "p1", batch_id: "b1", platform: "bilibili", source_ref: "https://www.bilibili.com/video/BV1x", platform_source_id: "BV1x",
    title: "Clip", duration_ms: 65_000, width: 1920, height: 1080, frame_rate: 30, source_hash: "h", source_path: "sources/s1.mp4",
    source_status: "downloaded", editor_revision: 1, active_extraction_id: null, duplicate_of_source_id: null, error_code: null,
    localization_settings: null, preset_id: null, preset_revision: null, proxy_path: null, separation_artifact_ids: null, thumbnail_path: null,
    created_at: T0, updated_at: T0,
  }, o);
}
function sourceSummary(o?: DeepPartial<SourceSummaryModel>): SourceSummaryModel {
  return merge<SourceSummaryModel>({
    source: source(), review: review(), source_artifact_id: "sa1", proxy_artifact_id: null, thumbnail_artifact_id: null,
    active_extraction_status: null, pending_extraction_id: null, current_job: null, latest_render: null, setup_status: "ready_to_start", phase: "downloaded",
    workflow_note: null,
    voice_engine: null, effective_voice_engine: "vizip",
    ai_run: null, workflow_status: "none",
  }, o);
}

export const fx = {
  project: (o?: DeepPartial<Project>): Project => merge<Project>({ id: "p1", name: "Alpha", root_path: "/Users/x/Alpha", available: true, moving: false, schema_version: 1, created_at: T0, updated_at: T0 }, o),
  job,
  jobView: (o?: DeepPartial<JobView>): JobView => merge<JobView>({
    id: "j1", project_id: "p1", source_video_id: "s1", kind: "download", state: "running", step: "downloading", revision: 1, attempts: 1,
    max_attempts: 3, active_attempt_id: null, next_job_id: null, queue_position: null, error_code: null, error_detail: null, error_class: null,
    output_artifact: null, snapshot_id: null, attempt_history: [], created_at: T0, started_at: T0, finished_at: null, updated_at: T0,
  }, o),
  event: (o?: DeepPartial<JobEvent>): JobEvent => merge<JobEvent>({
    sequence: 1, job_id: "j1", project_id: "p1", source_video_id: "s1", job_revision: 1, batch_id: null, batch_revision: null,
    event_type: "progress", state: "running", step: "downloading", progress: null, message: "", artifact_id: null, created_at: T0,
  }, o),
  review,
  batchView: (o?: DeepPartial<BatchView>): BatchView => merge<BatchView>({
    batch: { id: "b1", name: "Batch 1", project_id: "p1", status: "running", revision: 1, input_count: 1, completed_count: 0, failed_count: 0, applied_preset: null,
      preset_id: null, preset_revision: null, created_at: T0, started_at: T0, completed_at: null },
    sources: [], phase: "downloading", rendered_count: 0,
  }, o),
  /** A batch as the project's batch table lists it. */
  batchRow: (o?: DeepPartial<BatchPage["items"][number]>): BatchPage["items"][number] => merge<BatchPage["items"][number]>({ ...fx.batchView().batch, phase: "downloading", rendered_count: 0 }, o),
  batchItem: (o?: DeepPartial<BatchSourceItem>): BatchSourceItem => merge<BatchSourceItem>({ source: source(), review: review(), setup_status: "ready_to_start" }, o),
  source,
  sourceSummary,
  sourceDetail: (o?: DeepPartial<SourceDetail>): SourceDetail => merge<SourceDetail>({ ...sourceSummary(), jobs: [], extraction_config: null, pending_extraction: null }, o),
  intakeItem: (o?: DeepPartial<IntakeItem>): IntakeItem => merge<IntakeItem>({ index: 0, outcome: "created", source_id: "s1", existing_source_id: null, error_code: null, message: null }, o),
  preset: (o?: DeepPartial<Preset>): Preset => merge<Preset>({ ...presetValue(), id: "pr1", revision: 1, is_default: false, created_at: T0, updated_at: T0 }, o),
  presetValue,
  defaultRenderSpec,
  providerView: (o?: DeepPartial<ProviderSettingsView>): ProviderSettingsView => merge<ProviderSettingsView>({
    provider_id: "llm-test", role: "translation", adapter: "fake_llm", model: "m1", options: {}, unit_price: 0.01, daily_cap: 5,
    billing_unit: "1k_tokens", key_present: true, usage_today: 0,
    capabilities: { role: "translation", billing_unit: "1k_tokens", supports_idempotency_key: false, option_keys: [], default_model: "m-default", voices: [], max_segments_per_request: 30, local: false, requires_key: true, requires_reference: false },
  }, o),
  providers: (o?: DeepPartial<ProviderSettingsResponse>): ProviderSettingsResponse => merge<ProviderSettingsResponse>({
    providers: [
      fx.providerView(),
      fx.providerView({ provider_id: "tts-test", role: "tts", adapter: "fake_tts", model: null, billing_unit: "1k_chars",
        capabilities: { role: "tts", billing_unit: "1k_chars", supports_idempotency_key: false, option_keys: [], default_model: "tts-default",
          voices: [{ voice_id: "vi-test-1", label: "Vietnamese 1", gender: "female" }, { voice_id: "vi-test-2", label: "Vietnamese 2", gender: "male" }], max_segments_per_request: null, local: false, requires_key: true, requires_reference: false } }),
    ],
  }, o),
  tools: (o?: DeepPartial<ToolsState>): ToolsState => merge<ToolsState>({ ytdlp: { active: { id: "t-a", version: "2026.10.01", sha256: "x", installed_at: T0, is_active: true }, previous: null, installs: [], update_job: null } }, o),
  credential: (o?: DeepPartial<SourceCredentialView>): SourceCredentialView => merge<SourceCredentialView>({
    platform: "bilibili", present: false, kind: null, status: null, imported_at: null, last_success_at: null, last_failure_at: null, last_failure_code: null,
  }, o),
  model: (o?: DeepPartial<ModelState>): ModelState => merge<ModelState>({
    model_id: "rapidocr-v1", area: "ocr", backend: "rapidocr", version: "1.0", size_bytes: 1_572_864, license: "Apache-2.0", default: true,
    status: "installed", installed_at: T0, install_job_id: null, installable: true,
  }, o),
};
