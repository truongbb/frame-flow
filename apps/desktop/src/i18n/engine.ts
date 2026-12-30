import { hasMessage, type MessageKey, type Params, type T } from "./index";

/** `{placeholder}` values from an error's `details`: lists are joined (LIBRARY_ITEM_IN_USE's `presets`). */
export function errorParams(details: unknown): Params {
  const params: Params = {};
  if (details === null || typeof details !== "object") return params;
  for (const [name, value] of Object.entries(details as Record<string, unknown>)) {
    if (typeof value === "string" || typeof value === "number") params[name] = value;
    else if (Array.isArray(value) && value.every((v) => typeof v === "string" || typeof v === "number")) params[name] = value.join(", ");
  }
  return params;
}

/**
 * Unknown error codes return the engine's own text, so nothing is dropped. A message whose
 * `{placeholders}` the error's `details` cannot fill (for example LIBRARY_ITEM_IN_USE without
 * `details.presets`) also returns the engine's text.
 */
export function errorMessage(t: T, code: string | undefined, fallback: string, details?: unknown): string {
  const key = code ? `errors.${code}` : "";
  if (!code || !hasMessage(key)) return fallback;
  const message = t(key, errorParams(details));
  return /\{\w+\}/.test(message) ? fallback : message;
}

export function diagnosticText(t: T, code: string, fallback: string): string {
  const key = `diagnostics.codes.${code}`;
  return hasMessage(key) ? t(key) : fallback;
}

export function jobKindLabel(t: T, kind: string): string {
  const key = `jobs.kinds.${kind}`;
  return hasMessage(key) ? t(key) : kind;
}

export function jobStateLabel(t: T, state: string): string {
  const key = `jobs.states.${state}`;
  return hasMessage(key) ? t(key) : state;
}

/** Exact engine progress messages and checkpoint codes (engine/frameflow/jobs/context.py stores the progress message as `step`). */
export const STEP_KEYS: Record<string, MessageKey> = {
  queued: "steps.queued",
  running: "steps.running",
  preparing: "steps.preparing",
  "verifying inputs": "steps.verifyingInputs",
  rendering: "steps.rendering",
  rendered: "steps.rendered",
  skipped_no_audio: "steps.skippedNoAudio",
  "Already downloaded": "steps.alreadyDownloaded",
  "Already up to date": "steps.alreadyUpToDate",
  "Audio prepared": "steps.audioPrepared",
  "Checking downloaded video": "steps.checkingDownloadedVideo",
  "Checking for updates": "steps.checkingForUpdates",
  "Creating preview proxy": "steps.creatingPreviewProxy",
  "Downloading video": "steps.downloadingVideo",
  "Downloading yt-dlp": "steps.downloadingYtDlp",
  "Extraction finished": "steps.extractionFinished",
  "Music track extracted": "steps.musicTrackExtracted",
  "Proxy already available": "steps.proxyAlreadyAvailable",
  "Proxy not needed": "steps.proxyNotNeeded",
  "Proxy ready": "steps.proxyReady",
  "Reading video details": "steps.readingVideoDetails",
  "Separation finished": "steps.separationFinished",
  "Source inspected": "steps.sourceInspected",
  "Source ready": "steps.sourceReady",
  "Subtitles read": "steps.subtitlesRead",
  "Testing the new version": "steps.testingNewVersion",
  Translated: "steps.translated",
  Translating: "steps.translating",
  "Voice ready": "steps.voiceReady",
  Separating: "steps.separating",
  "Recognising speech": "steps.recognisingSpeech",
  "Reading on-screen text": "steps.readingOnScreenText",
  review_required: "steps.reviewRequired",
  completed: "steps.completed",
  failed: "steps.failed",
  superseded: "steps.superseded",
  manual_fallback: "steps.manualFallback",
  request: "steps.request",
  request_inflight: "steps.requestInflight",
  request_unknown: "steps.requestUnknown",
  tool: "steps.tool",
  tool_inflight: "steps.toolInflight",
  tool_unknown: "steps.toolUnknown",
  download: "steps.download",
  extract: "steps.extract",
  proxy: "steps.proxy",
  separate: "steps.separate",
  thumbnail: "steps.thumbnail",
  asset_import: "steps.assetImport",
  preset_freeze: "steps.presetFreeze",
  ai_extract: "steps.aiExtract",
  source_voice_reference: "steps.sourceVoiceReference",
  gate: "steps.gate",
  repair: "steps.repair",
  // What an AI run is doing, as the video's summary words it (engine/frameflow/services/source_view.py).
  "Asking the AI": "steps.askingAI",
  "Running a tool": "steps.tool",
  "Fixing issues": "steps.repair",
  "Checking quality": "steps.gate",
  "Needs your review": "steps.reviewRequired",
  "Could not reach the AI": "steps.aiUnreachable",
  "Generating voice": "steps.generatingVoice",
  "Rendering video": "steps.renderingVideo",
  "Rendering preview": "steps.renderingPreview",
  "Separating audio": "steps.separating",
  "Extracting subtitles": "steps.extractingSubtitles",
  "Preparing preview": "steps.preparingPreview",
  Downloading: "steps.downloading",
};

const counts = (m: RegExpExecArray): Params => ({ done: Number(m[1]), total: Number(m[2]) });

/** Patterned steps; the first match wins. */
const STEP_PATTERNS: [RegExp, MessageKey, (m: RegExpExecArray) => Params][] = [
  [/^Generating voice · (\d+) \/ (\d+) segments$/, "steps.generatingVoiceSegments", counts],
  [/^Generating voice · (\d+) \/ (\d+) chunks$/, "steps.generatingVoiceChunks", counts],
  [/^Shortening voice text · (\d+) \/ (\d+) segments$/, "steps.shorteningVoice", counts],
  [/^Generating shortened voice · (\d+) \/ (\d+) segments$/, "steps.generatingShortenedVoice", counts],
  [/^AI voice (\d+) \/ (\d+)$/, "steps.aiVoice", counts],
  [/^Installing (.+) libraries$/, "steps.installingLibraries", (m) => ({ model: m[1] })],
  [/^Installing (.+)$/, "steps.installingModel", (m) => ({ model: m[1] })],
  [/^Updated to (.+)$/, "steps.updatedTo", (m) => ({ version: m[1] })],
];

const STEP_HEADS: Record<string, MessageKey> = {
  Downloading: "steps.downloading",
  Initializing: "steps.initializing",
  Finalizing: "steps.finalizing",
};

type Say = (key: MessageKey, params?: Params) => string;

/** Sentences the engine sends as error messages or details, word for word. */
export const ENGINE_TEXT_KEYS: Record<string, MessageKey> = {
  "The model returned an incomplete or unsupported response": "engineTexts.aiIncompleteAnswer",
  "The editor changed during the AI run": "engineTexts.aiEditorChanged",
  "Local processing libraries are still installing. Wait for setup to finish.": "settings.onboarding.runtimeInstalling",
  "ViZipVoice libraries are still installing. Try again shortly": "settings.onboarding.runtimeInstalling",
  "Local voice needs the tts-local package of FrameFlow": "engineTexts.localRuntimeMissing",
  "Reference voice": "engineTexts.referenceVoice",
  "VieNeu-TTS runs only on macOS with Apple Silicon and on 64-bit Windows": "engineTexts.vieneuPlatform",
  "The VieNeu-TTS runtime is missing from this app. Reinstall or update FrameFlow.": "engineTexts.vieneuRuntimeMissing",
  "Install the F5-TTS Vietnamese model in Models": "engineTexts.installF5",
  "Local voice paused: not enough system memory for the Metal device.": "engineTexts.metalMemory",
  "Local voice needs a reference audio clip. Select and save one in this video's Setup → Voice, then retry the voice step.": "engineTexts.referenceNeeded",
  "The reference voice file is missing or changed": "engineTexts.referenceMissing",
  "The file is not a readable audio file": "engineTexts.audioUnreadable",
  "The file has no audio": "engineTexts.audioMissing",
  "The reference voice must be 3 to 15 seconds long": "engineTexts.referenceLength",
  "The audio could not be converted": "engineTexts.audioNotConverted",
  "Asset already exists": "engineTexts.assetExists",
  "File exceeds 20 MB": "engineTexts.assetTooLarge",
  "The file is empty": "engineTexts.assetEmpty",
  "Fonts must be TTF, OTF or TTC": "engineTexts.fontFormat",
  "Watermarks must be PNG, JPEG or WebP": "engineTexts.watermarkFormat",
  "The image content does not match its format": "engineTexts.imageMismatch",
  "Watermark images may be at most 40 megapixels": "engineTexts.watermarkSize",
  "The image is damaged or not supported": "engineTexts.imageDamaged",
  "Unknown or incorrect preset asset": "engineTexts.presetAssetUnknown",
  "Unknown preset asset": "engineTexts.presetAssetUnknown",
  "Unknown library watermark": "engineTexts.libraryWatermarkUnknown",
  "Unknown library subtitle style": "engineTexts.librarySubtitleStyleUnknown",
  "unknown preset asset or wrong kind": "engineTexts.presetAssetUnknown",
  "unknown watermark in the library": "engineTexts.libraryWatermarkUnknown",
  "unknown subtitle style in the library": "engineTexts.librarySubtitleStyleUnknown",
  "Library watermark not found": "engineTexts.libraryWatermarkNotFound",
  "Library subtitle style not found": "engineTexts.librarySubtitleStyleNotFound",
  "Library watermark image cannot be read": "engineTexts.libraryImageUnreadable",
  "Library file is outside the library": "engineTexts.libraryFileOutside",
  "Could not connect to the API endpoint": "engineTexts.aiConnect",
  "The API endpoint's certificate could not be verified": "engineTexts.aiCertificate",
  "API endpoint unavailable": "engineTexts.aiUnavailable",
  "API credential rejected": "engineTexts.aiKeyRejected",
  "API quota or rate limit reached": "engineTexts.aiQuota",
  "The API endpoint returned a redirect": "engineTexts.aiRedirect",
  "Could not read the API response": "engineTexts.aiUnreadable",
  "The API did not return a model list": "engineTexts.aiNoModelList",
  "The provider request may have been processed. Its outcome is unknown.": "engineTexts.aiOutcomeUnknown",
  "The model request outcome is unknown. Check provider usage before retrying.": "engineTexts.aiOutcomeUnknown",
  "The AI workflow could not process its current step.": "engineTexts.aiStepFailed",
  "The API endpoint is temporarily unavailable": "engineTexts.aiUnavailable",
  "The connection was lost while the AI was replying": "engineTexts.aiReplyLost",
  "The AI run was interrupted": "engineTexts.aiRunInterrupted",
  "The interrupted operation's outcome is unknown.": "engineTexts.aiInterrupted",
  "The previous operation was interrupted and its outcome is unknown.": "engineTexts.aiInterrupted",
  "Shutdown interrupted the operation. Its outcome is unknown.": "engineTexts.aiInterrupted",
  "The AI run exhausted its model turn limit.": "engineTexts.aiTurnLimit",
  "The AI run exhausted its repair limit.": "engineTexts.aiRepairLimit",
  "The latest repair did not resolve the reported issues.": "engineTexts.aiRepairFailed",
  "The model did not return text observations for this evidence batch. Pending media is kept; no requested tools were executed.": "engineTexts.aiNoObservations",
  "The workflow paused without specifying a review item.": "engineTexts.aiPausedNoItem",
  "AI connection was deleted or does not exist": "engineTexts.aiConnectionMissing",
  "The AI run's connection was removed": "engineTexts.aiConnectionMissing",
  "AI connection changed": "engineTexts.aiConnectionChanged",
  "The AI connection changed. Start a new run with the updated connection.": "engineTexts.aiConnectionChangedRestart",
  "AI request exceeded the inline evidence size limit": "engineTexts.aiRequestTooLarge",
  "AI request timeout must be between 1 and 300 seconds": "engineTexts.aiTimeoutRange",
  "Invalid AI request payload": "engineTexts.aiRequestInvalid",
};

const WORKLOADS: Record<string, MessageKey> = {
  "Local voice": "engineTexts.workloads.voice",
  "Local processing": "engineTexts.workloads.processing",
  "Local translation": "engineTexts.workloads.translation",
};
const PAUSED = "^(Local voice|Local processing|Local translation) paused";
const workload = (m: RegExpExecArray, t: Say): Params => ({ workload: t(WORKLOADS[m[1]]) });
const shortfall = (m: RegExpExecArray, t: Say): Params => ({ ...workload(m, t), free: m[2], needed: m[3] });

const ENGINE_TEXT_PATTERNS: [RegExp, MessageKey, (m: RegExpExecArray, t: Say) => Params][] = [
  [/^Local processing libraries could not be installed\. Retry in Settings → Models\.(?: ([\s\S]+))?$/, "engineTexts.localRuntimeFailed", (m) => ({ reason: m[1] ?? "" })],
  [/^API request rejected \(HTTP (\d+)\)$/, "engineTexts.aiRejected", (m) => ({ status: m[1] })],
  [/^VieNeu-TTS libraries could not be installed\. Retry from Models\.(?: ([\s\S]+))?$/, "engineTexts.vieneuInstallFailed", (m) => ({ reason: m[1] ?? "" })],
  [/^(.+) is not installed\. Open Models to install it$/, "engineTexts.engineNotInstalled", (m) => ({ engine: m[1] })],
  [new RegExp(`${PAUSED} because system memory and disk headroom could not be checked\\. Check available memory and free storage, then retry this step\\.$`), "engineTexts.pausedUnchecked", workload],
  [new RegExp(`${PAUSED}: system memory pressure is critical\\. Close other apps, then retry\\.$`), "engineTexts.pausedPressure", workload],
  [new RegExp(`${PAUSED}: only ([\\d.]+) GiB of system memory is available; at least ([\\d.]+) GiB is required for this step\\. Close memory-heavy apps, then retry this step\\.$`), "engineTexts.pausedMemory", shortfall],
  [new RegExp(`${PAUSED}: only ([\\d.]+) GiB of storage is free; at least ([\\d.]+) GiB is needed for temporary files and system swap\\. Free disk space, then retry this step\\.$`), "engineTexts.pausedDisk", shortfall],
  [new RegExp(`${PAUSED}: system swap is nearly full\\. Close memory-heavy apps and wait for memory pressure to fall; restart the computer if it stays high, then retry this step\\.$`), "engineTexts.pausedSwap", workload],
];

/** Translates a sentence from the engine; an unknown one comes back unchanged. */
export function engineText(t: Say, text: string): string {
  if (Object.prototype.hasOwnProperty.call(ENGINE_TEXT_KEYS, text)) return t(ENGINE_TEXT_KEYS[text]);
  // A queued AI run keeps why it waits: "<reason>. Retrying in 15 s (2/5)".
  const waiting = /^([\s\S]+?)\.* Retrying in (\d+) s \((\d+)\/(\d+)\)$/.exec(text);
  if (waiting) {
    const [, head, seconds, attempt, limit] = waiting;
    const known = engineText(t, head);
    const reason = known === head ? engineText(t, `${head}.`) : known;
    return t("engineTexts.aiRetryingIn", { reason: reason.replace(/\.+$/, ""), seconds, attempt, limit });
  }
  for (const [pattern, key, params] of ENGINE_TEXT_PATTERNS) {
    const match = pattern.exec(text);
    if (match) return t(key, params(match, t));
  }
  return text;
}

/** What a waiting or finishing step is doing, after its head. */
const STEP_TAIL_KEYS: Record<string, MessageKey> = {
  "Releasing model memory": "steps.releasingMemory",
  "Switching voice generation to CPU": "steps.switchingToCpu",
};
const WAITING = /^Waiting for (.+) \((\d+)s \/ (\d+) min\)$/;
const WAIT_PATTERNS: [RegExp, MessageKey][] = [
  [/^system resources$/, "steps.waitReasons.resources"],
  [/^memory pressure to fall \(it is critical\)$/, "steps.waitReasons.pressure"],
  [/^free memory: ([\d.]+) GiB available, ([\d.]+) GiB needed$/, "steps.waitReasons.memory"],
  [/^free disk space: ([\d.]+) GiB free, ([\d.]+) GiB needed$/, "steps.waitReasons.disk"],
  [/^system swap to free up$/, "steps.waitReasons.swap"],
];
function stepTail(t: T, tail: string): string {
  if (Object.prototype.hasOwnProperty.call(STEP_TAIL_KEYS, tail)) return t(STEP_TAIL_KEYS[tail]);
  const waiting = WAITING.exec(tail);
  if (!waiting) return tail;
  for (const [pattern, key] of WAIT_PATTERNS) {
    const match = pattern.exec(waiting[1]);
    if (match) return t("steps.waitingFor", { reason: t(key, { free: match[1] ?? "", needed: match[2] ?? "" }), seconds: waiting[2], minutes: waiting[3] });
  }
  return tail;
}

/** Translates an engine step; unknown steps come back unchanged. */
export function jobStepLabel(t: T, step: string): string {
  if (Object.prototype.hasOwnProperty.call(STEP_KEYS, step)) return t(STEP_KEYS[step]);
  for (const [pattern, key, params] of STEP_PATTERNS) {
    const match = pattern.exec(step);
    if (match) return t(key, params(match));
  }
  const split = step.indexOf(" · ");
  if (split > 0) {
    const head = step.slice(0, split);
    if (Object.prototype.hasOwnProperty.call(STEP_HEADS, head)) return `${t(STEP_HEADS[head])} · ${stepTail(t, step.slice(split + 3))}`;
  }
  return step;
}
