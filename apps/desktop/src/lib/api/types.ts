// The single place that aliases generated schemas (R16). Owner schema names are kept verbatim.
import type { components } from "./schema";

type S = components["schemas"];

export type HealthResponse = S["HealthResponse"];
/** Whether AI runs wait for quota on the connection the workflow uses (the header alert). */
export type AIQuotaStatus = S["AIQuotaStatusView"];
export type CapabilitiesResponse = S["CapabilitiesResponse"];
/** A project as the engine lists it: `available` is false when its folder is gone; `moving` while a move runs. */
export type Project = S["ProjectView"];
export type ProjectView = Project;
export type ProjectMoved = S["ProjectMoved"];
export type ProjectSummary = S["ProjectSummary"];
export type ProjectCreate = S["ProjectCreate"];
export type Preset = S["Preset"];
export type PresetValue = S["PresetValue"];
export type PresetUpdate = S["PresetUpdate"];
export type PresetAsset = S["PresetAssetView"];
/** The preset a video was set up from, with its revision at that moment. */
export type AppliedPreset = S["AppliedPresetPut"];
/** A voice of the app-wide voice library. */
export type Voice = S["VoiceView"];
export type VoiceUpdate = S["VoiceUpdate"];
export type RenderSpecValue = S["RenderSpecValue"];
export type ExtractionDefaults = S["ExtractionDefaults"];
export type FittingOptions = S["FittingOptions"];
export type VoiceSettings = S["VoiceSettings"];
export type TranslationProfile = S["TranslationProfile"];
export type Watermark = S["Watermark"];
/** Watermark and subtitle style libraries (design 7.6/7.7). */
export type WatermarkPlacement = S["WatermarkPlacement"];
export type WatermarkAnchor = WatermarkPlacement["anchor"];
export type FreePlacement = S["FreePlacement"];
export type LibraryPlacement = WatermarkPlacement | FreePlacement;
export type WatermarkSlot = S["WatermarkSlot"];
export type WatermarkLibraryItem = S["WatermarkLibraryView"];
export type WatermarkLibraryCreate = S["WatermarkLibraryCreate"];
export type WatermarkLibraryUpdate = S["WatermarkLibraryUpdate"];
export type LibraryStyleValue = S["LibraryStyleValue"];
export type SubtitleStyleLibraryItem = S["SubtitleStyleLibraryView"];
export type SubtitleStyleLibraryCreate = S["SubtitleStyleLibraryCreate"];
export type SubtitleStyleLibraryUpdate = S["SubtitleStyleLibraryUpdate"];
export type WatermarkFromSourceRequest = S["WatermarkFromSourceRequest"];
export type StyleFromSourceRequest = S["StyleFromSourceRequest"];
export type PresetFromSourceRequest = S["PresetFromSourceRequest"];
export type PresetFromSourceResponse = S["PresetFromSourceResponse"];
export type CreatedLibraryItem = S["CreatedLibraryItem"];
export type AddLibraryWatermarkRequest = S["AddLibraryWatermarkRequest"];
export type ApplyLibraryStyleRequest = S["ApplyLibraryStyleRequest"];
export type ApplyLibraryStyleResponse = S["ApplyLibraryStyleResponse"];
export type MaterializePresetRequest = S["MaterializePresetRequest"];
export type MaterializePresetResponse = S["MaterializePresetResponse"];
export type Mask = S["Mask"];
export type AudioMix = S["AudioMix"];
export type BatchCreate = S["BatchCreate"];
export type SourceInput = S["SourceInput"];
export type BatchCreateResponse = S["BatchCreateResponse"];
export type IntakeItem = S["IntakeItem"];
export type Batch = S["Batch"];
export type BatchListItem = S["BatchListItem"];
export type BatchPage = S["BatchPage"];
export type BatchView = S["BatchView"];
export type BatchSourceItem = S["BatchSourceItem"];
export type SourceReviewModel = S["SourceReviewModel"];
export type SourcePage = S["SourcePage"];
export type SourceSummaryModel = S["SourceSummaryModel"];
export type SourceDetail = S["SourceDetail"];
export type SourceLogs = S["SourceLogs"];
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
export type YtDlpVersions = S["YtDlpVersions"];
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

export type JobView = S["JobView"];
export type RetryRequest = S["RetryRequest"];
export type BatchStartResponse = S["BatchStartResponse"];
export type RenderReadyRequest = S["RenderReadyRequest"];
export type RenderReadyResponse = S["RenderReadyResponse"];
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
export type WorkflowSettings = S["WorkflowSettings"];
export type AutoModeSettings = S["AutoModeSettings"];
export type AutoModeCounts = S["AutoModeCounts"];
export type AutoModeItem = S["AutoModeItem"];
export type AutoModeActionView = S["AutoModeActionView"];
export type AutoModeStatus = S["AutoModeStatus"];
export type SourceWorkflowPut = S["SourceWorkflowPut"];
export type SourceWorkflowView = S["SourceWorkflowView"];
export type CredentialStatus = S["CredentialStatus"];
export type BackendAvailability = S["BackendAvailability"];

// Error fields are optional because M1's generated Job uses server defaults; both Job and JobView satisfy it.
export type JobLike = Pick<JobView, "id" | "project_id" | "source_video_id" | "kind" | "state" | "step" | "revision"> & {
  error_code?: string | null;
  error_detail?: string | null;
  started_at?: string | null;
  attempts?: number;
  max_attempts?: number;
};

export type TranslationStatus = S["TranslationStatus"];
export type ReviewStatus = S["ReviewStatus"];
export type TextPart = S["TextPart"];
export type CreateCommand = S["CreateCommand"];
export type PatchCommand = S["PatchCommand"];
export type SplitCommand = S["SplitCommand"];
export type MergeCommand = S["MergeCommand"];
export type DeleteCommand = S["DeleteCommand"];
export type SegmentVoiceState = S["SegmentVoiceState"];
export type VoiceTrackState = S["VoiceTrackState"];
export type OutputState = S["OutputState"];
export type DependencyStatus = S["DependencyStatus"];
export type ExtractionSummary = S["ExtractionSummary"];
export type AssetRef = S["AssetRef"];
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
// Plan B per-video setup (generated).
export type SetupPut = S["SetupPut"];
export type SetupResponse = S["SetupResponse"];
export type SourceStartRequest = S["SourceStartRequest"];
export type SourceStartResponse = S["SourceStartResponse"];
export type StartReadyResponse = S["StartReadyResponse"];
export type StartReadyItem = S["StartReadyItem"];
export type VoiceReferenceResponse = S["VoiceReferenceResponse"];
export type SetupStatus = S["SourceSummaryModel"]["setup_status"];
export type SourcePhase = S["SourceSummaryModel"]["phase"];
export type AIModelsDraft = S["AIModelsDraft"];
export type MusicMode = S["MusicMode"];

// AI Recap Studio contract types generated from the sidecar OpenAPI document.
export type RecapProject = S["RecapProject"];
export type RecapJob = S["RecapJobResponse"];
export type RecapNarration = S["RecapNarration"];
export type RecapTimeline = S["RecapTimeline"];
export type RecapVoice = S["RecapVoice"];
export type RecapJobStatus = RecapJob["status"];
export type RecapNarrationStatus = S["RecapNarrationStatus"];

// AI Recap Studio response aliases are generated from the backend OpenAPI contract.
export type RecapProjectResponse = S["RecapProject"];
export type RecapItemResponse = S["RecapItemResponse"];
export type RecapJobResponse = S["RecapJobResponse"];
export type RecapScriptResponse = S["RecapScriptResponse"];
export type RecapTranscriptCue = S["RecapTranscriptCue"];
