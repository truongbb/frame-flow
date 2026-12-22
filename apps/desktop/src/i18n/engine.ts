import { hasMessage, type MessageKey, type Params, type T } from "./index";

/** Unknown error codes return the engine's own text, so nothing is dropped. */
export function errorMessage(t: T, code: string | undefined, fallback: string): string {
  const key = code ? `errors.${code}` : "";
  return code && hasMessage(key) ? t(key) : fallback;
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
    if (Object.prototype.hasOwnProperty.call(STEP_HEADS, head)) return `${t(STEP_HEADS[head])}${step.slice(split)}`;
  }
  return step;
}
