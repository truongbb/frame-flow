import {
  useMemo,
  useRef,
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
} from "react";
import { useT } from "@/i18n";
import type { components } from "@/lib/api/schema";
import type { Mask, PreviewGeometry } from "@/lib/api/types";
import {
  displayDeltaToSourceNorm,
  displayDeltaToOutputNorm,
  moveRect,
  resizeRect,
  sourceNormToDisplay,
  type Box,
  type Handle,
  type StageLayout,
} from "./geometry";
import { cn } from "@/lib/utils";
import { WatermarkContent } from "./WatermarkContent";
import { usePlacementInputs } from "./watermark-measure";
import { rectChanged, resolveWatermarkRect } from "./watermark-placement";
import type { SubtitleStyle } from "@/lib/api/types";
import { ResizeHandles } from "@/lib/ui/ResizeHandles";
import {
  captionLines,
  coverRect,
  drawnLineRect,
  glyphHeight,
  hasOwnRect,
  lineRect,
  medianCaption,
  nearestInTime,
  padCover,
  clippedTo,
} from "./cover";
type S = components["schemas"];
export interface OverlayLayerProps {
  layout: StageLayout;
  geometry: PreviewGeometry;
  projectId: string;
  masks: readonly S["Mask"][];
  watermarks: readonly S["Watermark"][];
  subtitleStyle?: SubtitleStyle;
  segments?: readonly { start_ms: number; end_ms: number; translated_text: string | null; region_id?: string | null }[];
  subtitleMaskId?: string | null;
  /** Where the Vietnamese lines are placed; the box mask's own rect when unset. */
  subtitleBox?: Mask["rect"] | null;
  /** The detected subtitle regions: their masks are covered as wide as the line drawn in them. */
  regions?: readonly S["SubtitleRegion"][];
  selectedId: string | null;
  positionMs?: number;
  onSelect(id: string | null): void;
  onMaskChange(m: S["Mask"], key: string): void;
  onWatermarkChange(w: S["Watermark"], key: string): void;
}
let gestureSequence = 0;
function RectBox({
  label,
  box,
  selected,
  enabled,
  onSelect,
  onDelta,
  className,
  style,
  children,
}: {
  label: string;
  box: Box;
  selected: boolean;
  enabled: boolean;
  onSelect(): void;
  onDelta(dx: number, dy: number, key: string, handle: Handle | null): void;
  className?: string;
  /** Only values computed at run time: the fill or blur, the watermark's size and opacity. */
  style?: CSSProperties;
  children?: ReactNode;
}) {
  const gesture = useRef<{
    x: number;
    y: number;
    key: string;
    handle: Handle | null;
  } | null>(null);
  const down = (e: PointerEvent<HTMLElement>, handle: Handle | null) => {
    e.preventDefault();
    e.stopPropagation();
    onSelect();
    gesture.current = {
      x: e.clientX,
      y: e.clientY,
      key: `gesture:${++gestureSequence}`,
      handle,
    };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const g = gesture.current;
    if (!g) return;
    e.stopPropagation();
    const dx = e.clientX - g.x,
      dy = e.clientY - g.y;
    gesture.current = { ...g, x: e.clientX, y: e.clientY };
    onDelta(dx, dy, g.key, g.handle);
  };
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={label}
      aria-pressed={selected}
      onClick={onSelect}
      onPointerDown={(e) => down(e, null)}
      onPointerMove={move}
      onPointerUp={() => {
        gesture.current = null;
      }}
      onPointerCancel={() => {
        gesture.current = null;
      }}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 0.05 : 0.005;
        const deltas: Record<string, [number, number]> = {
          ArrowLeft: [-step, 0],
          ArrowRight: [step, 0],
          ArrowUp: [0, -step],
          ArrowDown: [0, step],
        };
        const d = deltas[e.key];
        if (!d) return;
        e.preventDefault();
        onDelta(d[0], d[1], `keyboard:${++gestureSequence}`, e.shiftKey ? "se" : null);
      }}
      className={cn(
        "pointer-events-auto absolute cursor-move touch-none",
        !enabled && "opacity-30",
        className,
      )}
      style={{ left: box.x, top: box.y, width: box.width, height: box.height, ...style }}
    >
      {children}
      {/* Its own layer: a border on the box would shrink what the box holds, and the export has no border. */}
      <span aria-hidden="true" className={cn("pointer-events-none absolute inset-0 border-accent", selected ? "border-2" : "border border-dashed")} />
      {selected && <ResizeHandles label={label} onPointerDown={down} />}
    </div>
  );
}
export function SourceOverlay(p: OverlayLayerProps) {
  const {
    layout: l,
    geometry: g,
    masks,
    selectedId,
    onSelect,
    onMaskChange,
  } = p;
  const t = useT();
  const clip = l.mode === "output" ? l.content : l.stage;
  const display = (rect: Mask["rect"]): Box => {
    const a = sourceNormToDisplay(l, g, { x: rect.x, y: rect.y }),
      b = sourceNormToDisplay(l, g, { x: rect.x + rect.width, y: rect.y + rect.height });
    return {
      x: Math.min(a.x, b.x) - clip.x,
      y: Math.min(a.y, b.y) - clip.y,
      width: Math.abs(b.x - a.x),
      height: Math.abs(b.y - a.y),
    };
  };
  const style = p.subtitleStyle;
  const mainLines = useMemo(
    () => (p.segments ?? []).filter((s) => s.region_id == null && s.translated_text?.trim()),
    [p.segments],
  );
  // The line each followed caption carries.
  const owned = useMemo(
    () => new Map(masks.map((m) => [m.id, m.captions?.length ? captionLines(m.captions, mainLines) : null] as const)),
    [masks, mainLines],
  );
  const staticCover = useMemo(
    () => {
      const rect = masks.find((m) => m.id === p.subtitleMaskId)?.rect;
      if (!rect) return null;
      const lines = mainLines.map((s) => drawnLineRect(rect, s.translated_text, style, g))
        .filter((r): r is Mask["rect"] => r !== null);
      return coverRect(rect, 0, lines);
    },
    [masks, mainLines, style, g, p.subtitleMaskId],
  );
  const aspect = g.source_width ? g.source_height / g.source_width : 1;
  // A line with a background: its box (drawn by the engine's ASS) is grown to hold the caption it
  // replaces, so the blur stays on the caption's own glyphs, inside that box.
  const boxed = style?.background_rgba != null;
  return (
    <div
      data-layer="source-overlay"
      className="pointer-events-none absolute overflow-hidden"
      style={{ left: clip.x, top: clip.y, width: clip.width, height: clip.height }}
    >
      {masks.map((m) => {
        if (!m.enabled) return null;
        const position = p.positionMs ?? 0;
        const at = (k: { start_ms: number; end_ms: number }) => k.start_ms <= position && position < k.end_ms;
        const isBox = m.id === p.subtitleMaskId;
        const frames = m.keyframes ?? [];
        const cover = m.mode === "solid"
          ? { background: m.fill_rgba ?? "#000000FF" }
          : { backdropFilter: `blur(${((m.blur_radius ?? 20) * l.content.width) / g.crop_width}px)` };
        if (m.captions?.length) {
          const lines = owned.get(m.id);
          return m.captions.flatMap((k, i) => {
            if (!at(k)) return [];
            const drawn = boxed ? [] : (lines?.[i] ?? []).map((s) => drawnLineRect(lineRect(k.rect), s.translated_text, style, g))
              .filter((r): r is Mask["rect"] => r !== null);
            const o = display(coverRect(k.rect, glyphHeight(k), drawn, aspect));
            return [<div key={`${m.id}:${k.start_ms}:${i}`} data-cover-caption="" className="absolute"
              style={{ left: o.x, top: o.y, width: o.width, height: o.height, ...cover }} />];
          });
        }
        const region = p.regions?.find((r) => r.mask_id === m.id);
        const placement = p.subtitleBox ?? m.rect;
        const rectOf = (k: NonNullable<Mask["keyframes"]>[number]): Mask["rect"] | null => {
          const during = (s: { start_ms: number; end_ms: number }) => s.end_ms > k.start_ms && s.start_ms < k.end_ms;
          if (region) {
            const regionStyle = region.style ?? style;
            const lines = regionStyle?.background_rgba != null ? [] : (p.segments ?? [])
              .filter((s) => s.region_id === region.id && during(s))
              .map((s) => drawnLineRect(region.rect, s.translated_text, regionStyle, g))
              .filter((r): r is Mask["rect"] => r !== null);
            return coverRect(region.rect, glyphHeight(k), lines, aspect);
          }
          if (!isBox) return padCover(k.rect, glyphHeight(k), aspect);
          const drawnOf = (lines: readonly { translated_text: string | null }[]) => lines
            .map((s) => drawnLineRect(placement, s.translated_text, style, g))
            .filter((r): r is Mask["rect"] => r !== null);
          if (hasOwnRect(k, p.subtitleBox, m.rect)) {
            return coverRect(k.rect, glyphHeight(k), boxed ? [] : drawnOf(mainLines.filter(during)), aspect);
          }
          if (!boxed) return coverRect(k.rect, 0, drawnOf(mainLines.filter(during)), aspect);
          // Where in the box the caption is was never saved (engine `_clipped_pieces`): the part of
          // the box the background of the line on screen hides, else of the nearest line; with no
          // line, a caption-sized band in the middle of the box (nothing for the Studio's own windows).
          const candidates = mainLines.filter(during);
          const onScreen = candidates.filter(at);
          const near = onScreen.length ? onScreen : nearestInTime(candidates, position);
          const clipped = clippedTo(k.rect, drawnOf(near));
          if (clipped) return clipped;
          if (k.glyph_height === 0) return null;
          return band ? band(k.rect) : k.rect;
        };
        const band = isBox ? medianCaption(frames.filter((k) => hasOwnRect(k, p.subtitleBox, m.rect))
          .map((k) => padCover(k.rect, glyphHeight(k), aspect))) : null;
        const seen = new Set<string>();
        const shown: { key: string; rect: Mask["rect"] }[] = frames.length
          ? frames.filter(at).flatMap((k, i) => {
            const rect = rectOf(k);
            const id = rect && `${rect.x}:${rect.y}:${rect.width}:${rect.height}`;
            // Identical covers at the same moment are one (the engine joins them).
            if (!rect || seen.has(id!)) return [];
            seen.add(id!);
            return [{ key: `${m.id}:${k.start_ms}:${i}`, rect }];
          })
          : [{ key: m.id, rect: isBox ? staticCover ?? m.rect : m.rect }];
        return shown.map(({ key, rect }) => (
          <RectBox
            label={t("studio.stage.maskBox", { id: m.id })}
            key={key}
            box={display(rect)}
            selected={m.id === selectedId}
            enabled={m.enabled}
            onSelect={() => onSelect(m.id)}
            style={cover}
            onDelta={(dx, dy, dragKey, handle) => {
              const d = dragKey.startsWith("keyboard:")
                ? { dx: l.mirror && l.mode === "output" ? -dx : dx, dy }
                : displayDeltaToSourceNorm(l, g, dx, dy);
              const mirroredHandle =
                l.mirror && l.mode === "output" && handle
                  ? (handle.replace(/w|e/g, (c) =>
                      c === "w" ? "e" : "w",
                    ) as Handle)
                  : handle;
              onMaskChange(
                {
                  ...m,
                  keyframes: [],
                  rect: mirroredHandle
                    ? resizeRect(rect, mirroredHandle, d.dx, d.dy)
                    : moveRect(rect, d.dx, d.dy),
                },
                dragKey,
              );
            }}
          />
        ));
      })}
    </div>
  );
}
export function OutputOverlay({
  layout: l,
  projectId,
  watermarks,
  selectedId,
  onSelect,
  onWatermarkChange,
  geometry,
  subtitleStyle,
}: OverlayLayerProps) {
  if (l.mode !== "output") return null;
  return (
    <div
      data-layer="output-overlay"
      className="pointer-events-none absolute"
      style={{ left: l.stage.x, top: l.stage.y, width: l.stage.width, height: l.stage.height }}
    >
      {watermarks.map((w) => (
        <PlacedWatermarkBox key={w.id} w={w} l={l} geometry={geometry} projectId={projectId} selected={w.id === selectedId}
          subtitleStyle={subtitleStyle} onSelect={onSelect} onWatermarkChange={onWatermarkChange} />
      ))}
    </div>
  );
}

/** One watermark box: its rect is the resolved one (anchor placement), and only a real move or resize drops the placement. */
function PlacedWatermarkBox({ w, l, geometry, projectId, selected, subtitleStyle, onSelect, onWatermarkChange }: {
  w: S["Watermark"]; l: StageLayout; geometry: PreviewGeometry; projectId: string; selected: boolean; subtitleStyle?: SubtitleStyle;
  onSelect(id: string | null): void; onWatermarkChange(w: S["Watermark"], key: string): void;
}) {
  const t = useT();
  const inputs = usePlacementInputs(w.id);
  const rect = resolveWatermarkRect(w, geometry.output_width, geometry.output_height, inputs);
  return (
    <RectBox
      label={t("studio.stage.watermarkBox", { id: w.id })}
      box={{
        x: rect.x * l.stage.width,
        y: rect.y * l.stage.height,
        width: rect.width * l.stage.width,
        height: rect.height * l.stage.height,
      }}
      selected={selected}
      enabled={w.enabled}
      onSelect={() => onSelect(w.id)}
      onDelta={(dx, dy, key, handle) => {
        const d = key.startsWith("keyboard:")
          ? { dx, dy }
          : displayDeltaToOutputNorm(l, dx, dy);
        const next = handle ? resizeRect(rect, handle, d.dx, d.dy) : moveRect(rect, d.dx, d.dy);
        onWatermarkChange(rectChanged(rect, next) ? { ...w, rect: next, placement: null } : w, key);
      }}
    >
      <WatermarkContent projectId={projectId} watermark={{ ...w, rect }} outputHeight={geometry.output_height} subtitleStyle={subtitleStyle} />
    </RectBox>
  );
}
