// The only exceptions to the hygiene tests. `file` is relative to apps/desktop/src.

/** Product and engine names, never translated. */
export const PROPER_NOUNS: ReadonlySet<string> = new Set([
  "FrameFlow", "Ollama", "Gemini", "Claude", "Azure", "F5", "F5-TTS", "ViZipVoice", "VieNeu-TTS", "yt-dlp", "FFmpeg",
  "HDemucs", "RapidOCR", "OCR", "ASR", "TTS", "MP4",
]);

export const ALLOWED_VIETNAMESE: readonly { file: string; literal: string; reason: string }[] = [
  {
    file: "features/sources/video-setup-model.ts",
    literal: "Phụ đề tiếng Việt mẫu…",
    reason: "sample of the Vietnamese output subtitle shown in the text-style preview; it is output content, not UI copy, so it is the same in both locales",
  },
];

/** Files that may set inline styles, with the keys whose values are computed at run time. */
export const STYLE_ALLOWLIST: Readonly<Record<string, { keys: readonly string[]; reason: string }>> = {};
