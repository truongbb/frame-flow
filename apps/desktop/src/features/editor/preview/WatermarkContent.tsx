import { useEffect } from "react";
import type { SubtitleStyle, Watermark } from "@/lib/api/types";
import { BUNDLED_FONT_URLS } from "./bundled-fonts";
import { useMediaUrl } from "./useMediaUrl";

/** The same live content in the still-frame editor and the playable stage. Selection controls stay opaque. */
export function WatermarkContent({ projectId, watermark: w, outputHeight, subtitleStyle }: {
  projectId: string; watermark: Watermark; outputHeight: number; subtitleStyle?: SubtitleStyle;
}) {
  const fontId = w.font_artifact_id ?? subtitleStyle?.font_artifact_id ?? null;
  const artifactId = w.kind === "image" ? w.image_artifact_id ?? null : fontId;
  const { url } = useMediaUrl(projectId, artifactId);
  const fontUrl = fontId ? url : BUNDLED_FONT_URLS["NotoSans-Regular.ttf"];
  const family = `frameflow-watermark-${fontId ?? "noto-sans"}`;
  useEffect(() => {
    if (w.kind !== "text" || !fontUrl || !globalThis.FontFace || !document.fonts) return;
    const font = new FontFace(family, `url(${JSON.stringify(fontUrl)})`);
    let active = true;
    void font.load().then(() => { if (active) document.fonts.add(font); }).catch(() => undefined);
    return () => { active = false; document.fonts.delete(font); };
  }, [w.kind, family, fontUrl]);

  const boxHeight = Math.max(1, w.rect.height * outputHeight);
  const fontSize = w.font_size_px ?? boxHeight * 0.8;
  const stroke = w.outline_px ?? 2;
  return <div data-watermark-content="" aria-hidden="true"
    className="pointer-events-none absolute inset-0 container-size overflow-hidden"
    style={{ opacity: w.enabled ? w.opacity : 0 }}>
    {w.kind === "image"
      ? url && <img src={url} alt="" draggable={false} className="size-full object-fill" />
      : <span className="block whitespace-pre leading-none" style={{
        fontFamily: `"${family}", "Noto Sans", sans-serif`,
        fontSize: `${fontSize / boxHeight * 100}cqh`,
        color: w.font_color ?? "#FFFFFFFF",
        WebkitTextStroke: `${stroke / boxHeight * 100}cqh ${w.outline_color ?? "#000000FF"}`,
        paintOrder: "stroke fill",
      }}>{w.text}</span>}
  </div>;
}
