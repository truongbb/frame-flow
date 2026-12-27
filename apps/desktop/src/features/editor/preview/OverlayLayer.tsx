import {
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
import type { SubtitleStyle } from "@/lib/api/types";
import { ResizeHandles } from "@/lib/ui/ResizeHandles";
type S = components["schemas"];
export interface OverlayLayerProps {
  layout: StageLayout;
  geometry: PreviewGeometry;
  projectId: string;
  masks: readonly S["Mask"][];
  watermarks: readonly S["Watermark"][];
  subtitleStyle?: SubtitleStyle;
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
/** The export's margin around a detected caption, so its stroke edges are hidden too. */
function captionMargin(r: Mask["rect"]): Mask["rect"] {
  const padX = r.height * 0.25 + 0.01, padY = r.height * 0.35;
  const x = Math.max(0, r.x - padX), y = Math.max(0, r.y - padY);
  return {
    x, y,
    width: Math.min(1, r.x + r.width + padX) - x,
    height: Math.min(1, r.y + r.height + padY) - y,
  };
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
  return (
    <div
      data-layer="source-overlay"
      className="pointer-events-none absolute overflow-hidden"
      style={{ left: clip.x, top: clip.y, width: clip.width, height: clip.height }}
    >
      {masks.map((m) => {
        if (!m.enabled) return null;
        const at = (k: { start_ms: number; end_ms: number }) => k.start_ms <= (p.positionMs ?? 0) && (p.positionMs ?? 0) < k.end_ms;
        const frames = m.keyframes ?? [];
        const frame = frames.find(at);
        const cover = m.mode === "solid"
          ? { background: m.fill_rgba ?? "#000000FF" }
          : { backdropFilter: `blur(${((m.blur_radius ?? 20) * l.content.width) / g.crop_width}px)` };
        if (m.captions?.length) return m.captions.filter(at).map((k, i) => {
          const o = display(captionMargin(k.rect));
          return <div key={`${m.id}:${k.start_ms}:${i}`} data-cover-caption="" className="absolute"
            style={{ left: o.x, top: o.y, width: o.width, height: o.height, ...cover }} />;
        });
        if (frames.length && !frame) return null;
        const rect = frame?.rect ?? m.rect;
        return (
          <RectBox
            label={t("studio.stage.maskBox", { id: m.id })}
            key={m.id}
            box={display(rect)}
            selected={m.id === selectedId}
            enabled={m.enabled}
            onSelect={() => onSelect(m.id)}
            style={cover}
            onDelta={(dx, dy, key, handle) => {
              const d = key.startsWith("keyboard:")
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
                key,
              );
            }}
          />
        );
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
  const t = useT();
  if (l.mode !== "output") return null;
  return (
    <div
      data-layer="output-overlay"
      className="pointer-events-none absolute"
      style={{ left: l.stage.x, top: l.stage.y, width: l.stage.width, height: l.stage.height }}
    >
      {watermarks.map((w) => (
        <RectBox
          label={t("studio.stage.watermarkBox", { id: w.id })}
          key={w.id}
          box={{
            x: w.rect.x * l.stage.width,
            y: w.rect.y * l.stage.height,
            width: w.rect.width * l.stage.width,
            height: w.rect.height * l.stage.height,
          }}
          selected={w.id === selectedId}
          enabled={w.enabled}
          onSelect={() => onSelect(w.id)}
          onDelta={(dx, dy, key, handle) => {
            const d = key.startsWith("keyboard:")
              ? { dx, dy }
              : displayDeltaToOutputNorm(l, dx, dy);
            onWatermarkChange(
              {
                ...w,
                rect: handle
                  ? resizeRect(w.rect, handle, d.dx, d.dy)
                  : moveRect(w.rect, d.dx, d.dy),
              },
              key,
            );
          }}
        >
          <WatermarkContent projectId={projectId} watermark={w} outputHeight={geometry.output_height} subtitleStyle={subtitleStyle} />
        </RectBox>
      ))}
    </div>
  );
}
