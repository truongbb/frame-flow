// The single place that aliases generated schemas (R16). Owner schema names are kept verbatim.
import type { components } from "./schema";

type S = components["schemas"];

export type HealthResponse = S["HealthResponse"];
export type CapabilitiesResponse = S["CapabilitiesResponse"];
export type Project = S["Project"];
export type ProjectCreate = S["ProjectCreate"];
export type Preset = S["Preset"];
export type PresetValue = S["PresetValue"];
export type PresetUpdate = S["PresetUpdate"];
export type PresetAsset = S["PresetAsset"];
export type RenderSpecValue = S["RenderSpecValue"];
export type ExtractionDefaults = S["ExtractionDefaults"];
export type FittingOptions = S["FittingOptions"];
export type VoiceSettings = S["VoiceSettings"];
export type TranslationProfile = S["TranslationProfile"];
export type Watermark = S["Watermark"];
export type Mask = S["Mask"];
export type AudioMix = S["AudioMix"];
export type BatchCreate = S["BatchCreate"];
export type SourceInput = S["SourceInput"];
export type BatchCreateResponse = S["BatchCreateResponse"];
export type IntakeItem = S["IntakeItem"];
export type Batch = S["Batch"];
export type BatchView = S["BatchView"];
export type BatchSourceItem = S["BatchSourceItem"];
export type SourceReviewModel = S["SourceReviewModel"];
export type SourcePage = S["SourcePage"];
export type SourceSummaryModel = S["SourceSummaryModel"];
export type SourceDetail = S["SourceDetail"];
export type SourceVideo = S["SourceVideo"];
export type LatestRenderModel = S["LatestRenderModel"];
export type Extraction = S["Extraction"];
export type ExtractionConfig = S["ExtractionConfig"];
export type ExtractionConfigPut = S["ExtractionConfigPut"];
export type StartExtractionRequest = S["StartExtractionRequest"];
export type StartExtractionResponse = S["StartExtractionResponse"];
export type ActivateExtractionRequest = S["ActivateExtractionRequest"];
export type ActivateExtractionResponse = S["ActivateExtractionResponse"];
export type ModelsResponse = S["ModelsResponse"];
export type ModelState = S["ModelState"];
export type ModelInstallResponse = S["ModelInstallResponse"];
export type SourceCredentialView = S["SourceCredentialView"];
export type ToolsState = S["ToolsState"];
export type YtDlpState = S["YtDlpState"];
export type ToolInstallView = S["ToolInstallView"];
export type JobAccepted = S["JobAccepted"];
export type Job = S["Job"];
export type JobEvent = S["JobEvent"];
export type JobState = S["JobState"];
export type JobKind = S["JobKind"];
export type BatchStatus = S["BatchStatus"];
export type ExtractionMode = S["ExtractionMode"];
export type ExtractionStatus = S["ExtractionStatus"];
export type Platform = S["Platform"];
export type NormalizedRect = S["NormalizedRect"];
export type ErrorEnvelope = S["ErrorEnvelope"];
export type AutoRunUntil = S["AutoRunUntil"];
export type SeparationPolicy = S["SeparationPolicy"];
export type CropPreset = S["CropPreset"];

// Owner schemas not generated yet (see pending-owner-types.ts; each is marked TODO(M5)).
export type {
  JobView, RetryRequest, BatchStartResponse, RenderReadyRequest, RenderReadyResponse,
} from "./pending-owner-types";
// M4 provider settings (generated).
export type ProviderSettingsResponse = S["ProviderSettingsResponse"];
export type ProviderSettingsView = S["ProviderSettingsView"];
export type ProviderSettingsItem = S["ProviderSettingsItem"];
export type AdapterCapabilities = S["AdapterCapabilities"];
export type VoiceOption = S["VoiceOption"];
export type ProviderSettingsPut = S["ProviderSettingsPut"];
export type ProviderCredentialState = S["ProviderCredentialState"];
export type ProviderCredentialPut = S["ProviderCredentialPut"];
export type ProviderRole = S["ProviderRole"];
export type CredentialStatus = S["CredentialStatus"];
export type BackendAvailability = S["BackendAvailability"];

import type { JobView } from "./pending-owner-types";
// error_code is optional because M1's generated Job marks it optional (server default null); both Job and JobView satisfy it.
export type JobLike = Pick<JobView, "id" | "project_id" | "source_video_id" | "kind" | "state" | "step" | "revision"> & { error_code?: string | null };

// M7 editor wire types: Python models exist, routes arrive with M7 Tasks 4–5 (TODO(M7) in pending-owner-types.ts).
export type {
  TranslationStatus, ReviewStatus, TextPart, CreateCommand, PatchCommand, SplitCommand, MergeCommand, DeleteCommand,
  SegmentVoiceState, VoiceTrackState, OutputState, DependencyStatus,
  ExtractionSummary, AssetRef,
} from "./pending-owner-types";
export type SubtitleStyle = S["SubtitleStyle"];
export type Transform = S["Transform"];
export type PreviewManifest = S["PreviewManifest"];
export type PreviewGeometry = S["PreviewGeometry"];
export type PreviewAssResponse = S["PreviewAssResponse"];
export type EditorSaveRequest = S["EditorSaveRequest"];
export type EditorState = S["EditorState"];
export type EditorSegment = S["EditorSegment"];
export type EditorSaveResponse = S["EditorSaveResponse"];
export type LocalizationSettings = S["LocalizationSettings"];
