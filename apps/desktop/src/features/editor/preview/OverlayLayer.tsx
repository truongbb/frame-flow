import {
  useRef,
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
} from "react";
import type { components } from "@/lib/api/schema";
import type { PreviewGeometry } from "@/lib/api/types";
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
import { useMediaUrl } from "./useMediaUrl";
type S = components["schemas"];
export interface OverlayLayerProps {
  layout: StageLayout;
  geometry: PreviewGeometry;
  projectId: string;
  masks: readonly S["Mask"][];
  watermarks: readonly S["Watermark"][];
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
  style,
  children,
}: {
  label: string;
  box: Box;
  selected: boolean;
  enabled: boolean;
  onSelect(): void;
  onDelta(dx: number, dy: number, key: string, handle: Handle | null): void;
  style?: CSSProperties;
  children?: ReactNode;
}) {
  const gesture = useRef<{
    x: number;
    y: number;
    key: string;
    handle: Handle | null;
  } | null>(null);
  const down = (e: PointerEvent<HTMLDivElement>, handle: Handle | null) => {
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
        onDelta(d[0], d[1], `keyboard:${++gestureSequence}`, null);
      }}
      style={{
        position: "absolute",
        left: box.x,
        top: box.y,
        width: box.width,
        height: box.height,
        border: selected ? "2px solid var(--accent)" : "1px dashed var(--accent)",
        opacity: enabled ? 1 : 0.3,
        pointerEvents: "auto",
        touchAction: "none",
        ...style,
      }}
    >
      {children}
      {selected &&
        (["nw", "ne", "sw", "se"] as const).map((handle) => (
          <div
            key={handle}
            aria-label={`${label} resize ${handle}`}
            onPointerDown={(e) => down(e, handle)}
            style={{
              position: "absolute",
              width: 8,
              height: 8,
              background: "var(--accent-solid)",
              left: handle.includes("w") ? -4 : undefined,
              right: handle.includes("e") ? -4 : undefined,
              top: handle.includes("n") ? -4 : undefined,
              bottom: handle.includes("s") ? -4 : undefined,
            }}
          />
        ))}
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
  const clip = l.mode === "output" ? l.content : l.stage;
  return (
    <div
      data-layer="source-overlay"
      style={{
        position: "absolute",
        left: clip.x,
        top: clip.y,
        width: clip.width,
        height: clip.height,
        overflow: "hidden",
        pointerEvents: "none",
      }}
    >
      {masks.map((m) => {
        if (!m.enabled) return null;
        const frames = m.keyframes ?? [];
        const frame = frames.find((k) => k.start_ms <= (p.positionMs ?? 0) && (p.positionMs ?? 0) < k.end_ms);
        if (frames.length && !frame) return null;
        const rect = frame?.rect ?? m.rect;
        const a = sourceNormToDisplay(l, g, { x: rect.x, y: rect.y }),
          b = sourceNormToDisplay(l, g, {
            x: rect.x + rect.width,
            y: rect.y + rect.height,
          });
        const box = {
          x: Math.min(a.x, b.x) - clip.x,
          y: Math.min(a.y, b.y) - clip.y,
          width: Math.abs(b.x - a.x),
          height: Math.abs(b.y - a.y),
        };
        return (
          <RectBox
            label={`Mask ${m.id}`}
            key={m.id}
            box={box}
            selected={m.id === selectedId}
            enabled={m.enabled}
            onSelect={() => onSelect(m.id)}
            style={
              m.mode === "solid"
                ? { background: m.fill_rgba ?? "#000000FF" }
                : {
                    backdropFilter: `blur(${((m.blur_radius ?? 20) * l.content.width) / g.crop_width}px)`,
                  }
            }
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
function ImageWatermark({
  projectId,
  artifactId,
}: {
  projectId: string;
  artifactId: string | null;
}) {
  const { url } = useMediaUrl(projectId, artifactId);
  return url ? (
    <img
      src={url}
      alt=""
      draggable={false}
      style={{
        width: "100%",
        height: "100%",
        objectFit: "contain",
        pointerEvents: "none",
      }}
    />
  ) : null;
}
export function OutputOverlay({
  layout: l,
  projectId,
  watermarks,
  selectedId,
  onSelect,
  onWatermarkChange,
}: OverlayLayerProps) {
  if (l.mode !== "output") return null;
  return (
    <div
      data-layer="output-overlay"
      style={{
        position: "absolute",
        left: l.stage.x,
        top: l.stage.y,
        width: l.stage.width,
        height: l.stage.height,
        pointerEvents: "none",
      }}
    >
      {watermarks.map((w) => (
        <RectBox
          label={`Watermark ${w.id}`}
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
          style={{
            opacity: (w.enabled ? 1 : 0.3) * w.opacity,
            fontSize: w.rect.height * l.stage.height * 0.7,
            color: "white",
            overflow: "hidden",
          }}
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
          {w.kind === "text" ? (
            w.text
          ) : (
            <ImageWatermark
              projectId={projectId}
              artifactId={w.image_artifact_id ?? null}
            />
          )}
        </RectBox>
      ))}
    </div>
  );
}
