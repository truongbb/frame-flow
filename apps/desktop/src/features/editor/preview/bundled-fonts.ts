import notoThin from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Thin.ttf?url";
import notoExtraLight from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-ExtraLight.ttf?url";
import notoLight from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Light.ttf?url";
import notoRegular from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Regular.ttf?url";
import notoMedium from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Medium.ttf?url";
import notoSemiBold from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-SemiBold.ttf?url";
import notoBold from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Bold.ttf?url";
import notoExtraBold from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-ExtraBold.ttf?url";
import notoBlack from "../../../../../../engine/frameflow/media/render/fonts/NotoSans-Black.ttf?url";

/** The engine's own subtitle fonts by file name (`bundled_file` in the preview manifest), so the preview draws with the font FFmpeg renders with. */
export const BUNDLED_FONT_URLS: Record<string, string> = {
  "NotoSans-Thin.ttf": notoThin,
  "NotoSans-ExtraLight.ttf": notoExtraLight,
  "NotoSans-Light.ttf": notoLight,
  "NotoSans-Regular.ttf": notoRegular,
  "NotoSans-Medium.ttf": notoMedium,
  "NotoSans-SemiBold.ttf": notoSemiBold,
  "NotoSans-Bold.ttf": notoBold,
  "NotoSans-ExtraBold.ttf": notoExtraBold,
  "NotoSans-Black.ttf": notoBlack,
};

/** The bundled Noto Sans faces by CSS weight, for the stage's sample line. */
export const NOTO_SANS_WEIGHTS: readonly { weight: number; file: string }[] = [
  { weight: 100, file: "NotoSans-Thin.ttf" },
  { weight: 200, file: "NotoSans-ExtraLight.ttf" },
  { weight: 300, file: "NotoSans-Light.ttf" },
  { weight: 400, file: "NotoSans-Regular.ttf" },
  { weight: 500, file: "NotoSans-Medium.ttf" },
  { weight: 600, file: "NotoSans-SemiBold.ttf" },
  { weight: 700, file: "NotoSans-Bold.ttf" },
  { weight: 800, file: "NotoSans-ExtraBold.ttf" },
  { weight: 900, file: "NotoSans-Black.ttf" },
];

/** Family name the sample line's `@font-face` faces are registered under. */
export const SUBTITLE_SAMPLE_FAMILY = "frameflow-subtitle-sample";

let facesRequested = false;
/** Registers every bundled weight with the document once, so CSS `font-weight` picks a real face (no synthetic bold). */
export function ensureSubtitleSampleFaces(): void {
  if (facesRequested || !globalThis.FontFace || !globalThis.document?.fonts) return;
  facesRequested = true;
  for (const { weight, file } of NOTO_SANS_WEIGHTS) {
    const face = new FontFace(SUBTITLE_SAMPLE_FAMILY, `url(${JSON.stringify(BUNDLED_FONT_URLS[file])})`, { weight: String(weight) });
    document.fonts.add(face);
    void face.load().catch(() => undefined);
  }
}
