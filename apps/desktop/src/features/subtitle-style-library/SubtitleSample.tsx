import { useEffect, useState, type CSSProperties } from "react";
import { ensureSubtitleSampleFaces, SUBTITLE_SAMPLE_FAMILY } from "@/features/editor/preview/bundled-fonts";
import type { LibraryStyleValue } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import { FRAME_COLOUR } from "@/features/watermark-library/watermark-form";
import { SAMPLE_MARGIN_PX, STYLE_FRAMES } from "./style-form";

/** The family an uploaded font file is registered under, once it has loaded; null before that or when there is none. */
function useUploadedFont(src: string | undefined): string | null {
  const [loaded, setLoaded] = useState<{ src: string; family: string } | null>(null);
  useEffect(() => {
    if (!src || !globalThis.FontFace || !document.fonts) return;
    const family = `frameflow-style-${src.replace(/[^a-z0-9]/gi, "-")}`;
    const face = new FontFace(family, `url(${JSON.stringify(src)})`);
    let active = true;
    void face.load().then(() => { if (active) { document.fonts.add(face); setLoaded({ src, family }); } }).catch(() => undefined);
    return () => { active = false; document.fonts.delete(face); setLoaded(null); };
  }, [src]);
  return src && loaded?.src === src ? loaded.family : null;
}

const cqh = (px: number, frameHeight: number) => `${Math.round((px / frameHeight) * 1e6) / 1e4}cqh`;

/**
 * One sample subtitle line on a fixed frame. Sizes are absolute output pixels, so the same style looks smaller on the
 * 1080-wide portrait frame than on the 1920-wide landscape one, as it does in an export. The position is the studio's
 * default (bottom centre): a library style has none of its own.
 */
export function SubtitleSample({ value: style, frame, fontSrc, text, label, className }: {
  value: LibraryStyleValue; frame: keyof typeof STYLE_FRAMES; fontSrc?: string; text: string; label: string; className?: string;
}) {
  const { width, height } = STYLE_FRAMES[frame];
  useEffect(() => { ensureSubtitleSampleFaces(); }, []);
  const uploaded = useUploadedFont(fontSrc);
  const family = uploaded ?? (style.font_family === "Noto Sans" ? SUBTITLE_SAMPLE_FAMILY : `"${style.font_family}", ${SUBTITLE_SAMPLE_FAMILY}`);
  const shape = style.background_shape;
  const gradient = style.background_rgba && style.background_end_rgba
    ? `linear-gradient(${style.background_direction === "vertical" ? "to bottom" : "to right"}, ${style.background_rgba}, ${style.background_end_rgba})`
    : undefined;
  const line: CSSProperties = {
    fontFamily: family,
    fontWeight: uploaded ? 400 : style.font_weight,
    fontSize: cqh(style.font_size_px, height),
    color: style.primary_color,
    WebkitTextStroke: `${cqh(2 * style.outline_px, height)} ${style.outline_color}`,
    textShadow: style.shadow_px > 0 ? `${cqh(style.shadow_px, height)} ${cqh(style.shadow_px, height)} 0 #000000` : undefined,
    background: gradient ?? style.background_rgba ?? undefined,
    borderRadius: !style.background_rgba ? undefined : shape === "pill" ? "9999px" : shape === "rounded" ? cqh(style.background_radius_px, height) : 0,
    padding: style.background_rgba ? "0.15em 0.5em" : undefined,
  };
  return <div role="img" aria-label={label} data-frame={frame} className={cn("relative overflow-hidden rounded-md border border-border container-size", className)}
    style={{ aspectRatio: `${width} / ${height}`, backgroundColor: FRAME_COLOUR }}>
    <div className="absolute inset-x-0 flex justify-center sample-inset" style={{ bottom: `${(SAMPLE_MARGIN_PX / height) * 100}%` }}>
      <span data-sample-line="" className="paint-stroke-first max-w-full truncate leading-tight whitespace-nowrap" style={line}>{text}</span>
    </div>
  </div>;
}
