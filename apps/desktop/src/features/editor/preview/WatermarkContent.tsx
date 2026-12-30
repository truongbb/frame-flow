import { useEffect, useState } from "react";
import type { SubtitleStyle, Watermark } from "@/lib/api/types";
import { BUNDLED_FONT_URLS } from "./bundled-fonts";
import { useMediaUrl } from "./useMediaUrl";
import { measureWatermarkText, reportImageSize, reportMetrics } from "./watermark-measure";
import { textInset } from "./watermark-placement";

/**
 * How far (in em) a one-em line of `text` has to move so that its tallest letter touches the top of the box. FFmpeg's
 * drawtext puts it there at y=0; a CSS line also leaves room for the font's accents.
 */
function liftToTop(family: string, text: string): number {
  const ctx = document.createElement("canvas").getContext("2d");
  if (!ctx) return 0;
  ctx.font = `100px "${family}"`;
  const m = ctx.measureText(text);
  const baseline = 50 + (m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2;
  return Math.round(m.actualBoundingBoxAscent - baseline) / 100;
}

/** `px` of a `boxHeight`-px box as container-height percent, without float noise. */
const cqh = (px: number, boxHeight: number) => Math.round((px / boxHeight) * 1e6) / 1e4;

/**
 * The same live content in the still-frame editor and the playable stage. Selection controls stay opaque.
 * `imageSrc` and `fontSrc` win over the project-artifact lookup, so library pages can show an item from its own
 * content route. A watermark with `placement` is fitted in its box (image) or inset like the export (text), and
 * reports its image size or text metrics for whoever resolves its rect; one without keeps the free-rect layout.
 */
export function WatermarkContent({ projectId, watermark: w, outputHeight, subtitleStyle, imageSrc, fontSrc }: {
  projectId: string; watermark: Watermark; outputHeight: number; subtitleStyle?: SubtitleStyle;
  imageSrc?: string; fontSrc?: string;
}) {
  const fontId = w.font_artifact_id ?? subtitleStyle?.font_artifact_id ?? null;
  const artifactId = imageSrc || fontSrc ? null : w.kind === "image" ? w.image_artifact_id ?? null : fontId;
  const { url } = useMediaUrl(projectId, artifactId);
  const imageUrl = imageSrc ?? url;
  const fontUrl = fontSrc ?? (fontId ? url : BUNDLED_FONT_URLS["NotoSans-Regular.ttf"]);
  const family = fontSrc ? `frameflow-watermark-${fontSrc.replace(/[^a-z0-9]/gi, "-")}` : `frameflow-watermark-${fontId ?? "noto-sans"}`;
  const [loadedFont, setLoadedFont] = useState<string | null>(null);
  useEffect(() => {
    if (w.kind !== "text" || !fontUrl || !globalThis.FontFace || !document.fonts) return;
    const font = new FontFace(family, `url(${JSON.stringify(fontUrl)})`);
    let active = true;
    void font.load().then(() => { if (active) { document.fonts.add(font); setLoadedFont(fontUrl); } }).catch(() => undefined);
    return () => { active = false; document.fonts.delete(font); setLoadedFont(null); };
  }, [w.kind, family, fontUrl]);

  const placed = w.placement != null;
  const fontReady = w.kind === "text" && !!fontUrl && loadedFont === fontUrl;
  const text = w.text ?? "";
  const sizePx = w.font_size_px;
  // The layout of a placed text depends on these; until the font is in, the rect stays the last resolved one.
  useEffect(() => {
    if (!placed || w.kind !== "text") return;
    reportMetrics(w.id, fontReady && sizePx != null ? measureWatermarkText(family, text, sizePx) : null);
  }, [placed, w.kind, w.id, fontReady, family, text, sizePx]);

  const boxHeight = Math.max(1, w.rect.height * outputHeight);
  const fontSize = sizePx ?? boxHeight * 0.8;
  // drawtext draws whole pixels outside the letters; a CSS stroke is centred on their edge, so half of it is covered.
  const stroke = 2 * Math.round(w.outline_px ?? 2);
  const lift = fontReady ? liftToTop(family, text) : 0;
  const inset = textInset(w);
  const transform = placed
    ? `translate(${cqh(inset.x, boxHeight)}cqh, ${cqh(inset.y, boxHeight)}cqh)${lift ? ` translateY(${lift}em)` : ""}`
    : lift ? `translateY(${lift}em)` : undefined;
  return <div data-watermark-content="" aria-hidden="true"
    // Text is sized by this element's height, which must be the whole box: the boxes draw their line as a separate layer.
    className="pointer-events-none absolute inset-0 container-size overflow-hidden"
    style={{ opacity: w.enabled ? w.opacity : 0 }}>
    {w.kind === "image"
      // A placed image's box already has the image's aspect, so fitting only guards a rounding gap; a rect-only one is stretched, as in the export.
      ? imageUrl && <img src={imageUrl} alt="" draggable={false} className={placed ? "size-full object-contain" : "size-full object-fill"}
        onLoad={placed ? (e) => reportImageSize(w.id, { width: e.currentTarget.naturalWidth, height: e.currentTarget.naturalHeight }) : undefined} />
      : <span className="paint-stroke-first block whitespace-pre leading-none" style={{
        fontFamily: `"${family}", "Noto Sans", sans-serif`,
        fontSize: `${fontSize / boxHeight * 100}cqh`,
        color: w.font_color ?? "#FFFFFFFF",
        WebkitTextStroke: `${stroke / boxHeight * 100}cqh ${w.outline_color ?? "#000000FF"}`,
        transform,
      }}>{w.text}</span>}
  </div>;
}
