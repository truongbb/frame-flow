import { useEffect, useState } from "react";
import type { SubtitleStyle, Watermark } from "@/lib/api/types";
import { BUNDLED_FONT_URLS } from "./bundled-fonts";
import { useMediaUrl } from "./useMediaUrl";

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

/** The same live content in the still-frame editor and the playable stage. Selection controls stay opaque. */
export function WatermarkContent({ projectId, watermark: w, outputHeight, subtitleStyle }: {
  projectId: string; watermark: Watermark; outputHeight: number; subtitleStyle?: SubtitleStyle;
}) {
  const fontId = w.font_artifact_id ?? subtitleStyle?.font_artifact_id ?? null;
  const artifactId = w.kind === "image" ? w.image_artifact_id ?? null : fontId;
  const { url } = useMediaUrl(projectId, artifactId);
  const fontUrl = fontId ? url : BUNDLED_FONT_URLS["NotoSans-Regular.ttf"];
  const family = `frameflow-watermark-${fontId ?? "noto-sans"}`;
  const [loadedFont, setLoadedFont] = useState<string | null>(null);
  useEffect(() => {
    if (w.kind !== "text" || !fontUrl || !globalThis.FontFace || !document.fonts) return;
    const font = new FontFace(family, `url(${JSON.stringify(fontUrl)})`);
    let active = true;
    void font.load().then(() => { if (active) { document.fonts.add(font); setLoadedFont(fontUrl); } }).catch(() => undefined);
    return () => { active = false; document.fonts.delete(font); setLoadedFont(null); };
  }, [w.kind, family, fontUrl]);

  const boxHeight = Math.max(1, w.rect.height * outputHeight);
  const fontSize = w.font_size_px ?? boxHeight * 0.8;
  // drawtext draws whole pixels outside the letters; a CSS stroke is centred on their edge, so half of it is covered.
  const stroke = 2 * Math.round(w.outline_px ?? 2);
  const lift = w.kind === "text" && fontUrl && loadedFont === fontUrl ? liftToTop(family, w.text ?? "") : 0;
  return <div data-watermark-content="" aria-hidden="true"
    // Text is sized by this element's height, which must be the whole box: the boxes draw their line as a separate layer.
    className="pointer-events-none absolute inset-0 container-size overflow-hidden"
    style={{ opacity: w.enabled ? w.opacity : 0 }}>
    {w.kind === "image"
      ? url && <img src={url} alt="" draggable={false} className="size-full object-fill" />
      : <span className="paint-stroke-first block whitespace-pre leading-none" style={{
        fontFamily: `"${family}", "Noto Sans", sans-serif`,
        fontSize: `${fontSize / boxHeight * 100}cqh`,
        color: w.font_color ?? "#FFFFFFFF",
        WebkitTextStroke: `${stroke / boxHeight * 100}cqh ${w.outline_color ?? "#000000FF"}`,
        transform: lift ? `translateY(${lift}em)` : undefined,
      }}>{w.text}</span>}
  </div>;
}
