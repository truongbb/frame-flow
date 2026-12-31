// The only exceptions to the hygiene tests. `file` is relative to apps/desktop/src.

/** Product and engine names, never translated. */
export const PROPER_NOUNS: ReadonlySet<string> = new Set([
  "FrameFlow", "Ollama", "Gemini", "Claude", "Azure", "F5", "F5-TTS", "ViZipVoice", "VieNeu-TTS", "yt-dlp", "FFmpeg",
  "HDemucs", "RapidOCR", "Noto Sans", "OCR", "ASR", "TTS", "MP4",
]);

export const ALLOWED_VIETNAMESE: readonly { file: string; literal: string; reason: string }[] = [
  {
    file: "features/sources/video-setup-model.ts",
    literal: "Phụ đề tiếng Việt mẫu…",
    reason: "sample of the Vietnamese output subtitle shown in the text-style preview; it is output content, not UI copy, so it is the same in both locales",
  },
];

/** Engine protocol messages used only as keys in the translated detail lookup. */
export const PROTOCOL_LITERALS: readonly { file: string; literal: string }[] = [
  "Automatic retry time limit reached",
  "Automatic action failed; scheduled another attempt",
  "Work changed before the automatic action; checking again later",
].map((literal) => ({ file: "features/settings/AutoModeSection.tsx", literal }));

/** Files that may set inline styles, with the keys whose values are computed at run time. */
export const STYLE_ALLOWLIST: Readonly<Record<string, { keys: readonly string[]; reason: string }>> = {
  "components/ui/progress.tsx": {
    keys: ["transform"],
    reason: "shadcn Progress: the Radix indicator is shifted by translateX(-(100 - value)%), computed from the value prop on every render",
  },
  "components/ui/sonner.tsx": {
    keys: [],
    reason: "opaque style={TONES}: Sonner injects an unlayered stylesheet that beats every Tailwind layer, so the Toaster takes its stacking (zIndex 110, above the z-100 overlays) and its tone variables as inline style from the module constant TONES only; its keys, and that no caller style is merged in, are pinned by the 'sonner TONES' test",
  },
  "features/editor/SubtitleTimeline.tsx": {
    keys: ["top", "height"],
    reason: "virtualised rows: the list height and each row's offset are index × ROW_HEIGHT",
  },
  "features/editor/preview/OverlayLayer.tsx": {
    keys: ["left", "top", "width", "height", "background", "backdropFilter", "opacity", "fontSize", "..."],
    reason: "stage geometry of the masks and watermarks in displayed video pixels, the user's fill colour, blur and opacity, and a watermark text size that follows its box; `...style` in RectBox carries only those, from the two callers in the file",
  },
  "features/editor/preview/SubtitleLayer.tsx": {
    keys: ["left", "top", "width", "height"],
    reason: "stage geometry: the subtitle canvas host covers the displayed video rect",
  },
  "features/editor/preview/VideoCanvas.tsx": {
    keys: ["left", "top", "width", "height", "transform", "clipPath"],
    reason: "stage geometry: the measured container height, the video rect, its mirroring and the crop to the output area",
  },
  "features/editor/preview/WatermarkContent.tsx": {
    keys: ["opacity", "fontFamily", "fontSize", "color", "WebkitTextStroke", "transform"],
    reason: "the user's watermark drawn as the export draws it: its font, size, colours, outline and opacity, and the measured lift to the top of its box",
  },
  "features/jobs/BatchReviewPage.tsx": {
    keys: ["width"],
    reason: "data-driven widths of the completed and failed parts of the batch bar (two segments, which Progress cannot draw)",
  },
  "features/presets/PresetEditor.tsx": {
    keys: ["opacity"],
    reason: "preview of the user's watermark opacity",
  },
  "features/presets/PresetWatermarkSlots.tsx": {
    keys: ["left", "top", "width", "height", "visibility", "aspectRatio"],
    reason: "preset watermark preview: each box is the watermark's resolved rect (placement resolved against the frame and the measured text or image), hidden until it has a size; the sample frame's shape is the frame's width / height data",
  },
  "features/studio/StageRegionEditor.tsx": {
    keys: ["fontFamily", "fontWeight", "fontSize", "color", "background", "borderRadius", "padding", "WebkitTextStroke"],
    reason: "sample line in the user's subtitle style (font weight, box corners and padding included), sized against its box; FittedFrame passes the measured height as --region-max-height; `style={spec.subtitle_style}` is SubtitleSample's own prop, not a CSS style",
  },
  "features/subtitle-style-library/SubtitleSample.tsx": {
    keys: ["aspectRatio", "backgroundColor", "bottom"],
    reason: "library subtitle sample: the frame's shape is its width / height data on the shared FRAME_COLOUR, the line sits at the export margin over the frame height, and the opaque line style is computed from the style being edited (font, size and outline in cqh, colours, background)",
  },
  "features/watermark-library/WatermarkPreview.tsx": {
    keys: ["aspectRatio", "backgroundColor", "left", "top", "width", "height"],
    reason: "library watermark preview: the frame's shape is its width / height data on the shared FRAME_COLOUR, and the box is the watermark's rect resolved from its anchor, margins and measured size",
  },
  "lib/ui/RegionEditor.tsx": {
    keys: ["aspectRatio", "left", "top", "width", "height"],
    reason: "stage geometry: the frame's aspect ratio and width, and the region rects as percentages of it",
  },
};
