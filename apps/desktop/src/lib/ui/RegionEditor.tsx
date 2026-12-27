import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { isValidNormRect, moveRect, rectFromDrag, resizeRect, toNormalized, type Handle, type NormRect, type Point } from "@/lib/geometry";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { ResizeHandles } from "./ResizeHandles";

export interface EditableRect { id: string; rect: NormRect; label: string; tone?: "region" | "mask" | "watermark" }
export interface RegionEditorProps {
  label: string;
  frame: { src: string | null; kind: "image" | "video"; width: number; height: number; timeMs?: number };
  rects: EditableRect[];
  selectedId: string | null;
  onSelect(id: string | null): void;
  /** Only ever receives valid rects. */
  onChange(rects: EditableRect[]): void;
  createId?: () => string;
  /** Drawing on empty space creates a rect while rects.length < maxRects (default 1). With maxRects 1 a new drag replaces the rect. */
  maxRects?: number;
  /** Tone used for rectangles created by drawing when the editor manages several box kinds. */
  defaultTone?: EditableRect["tone"];
  /** Optional content rendered inside a rect (e.g. a watermark image preview). */
  renderRect?(r: EditableRect): ReactNode;
}

type Drag =
  | { kind: "draw"; start: Point; current: Point; pointerId: number }
  | { kind: "move"; id: string; start: Point; current: Point; pointerId: number }
  | { kind: "resize"; id: string; handle: Handle; start: Point; current: Point; pointerId: number };

const TONE_CLASS: Record<NonNullable<EditableRect["tone"]>, string> = {
  region: "bg-accent/15", mask: "bg-danger/15", watermark: "bg-ok/10",
};
const TONE_LINE: Record<NonNullable<EditableRect["tone"]>, string> = {
  region: "border-accent", mask: "border-danger", watermark: "border-ok",
};
const RECT = "absolute rounded-sm";
/** The box's line is its own layer: a border on the box would shrink what `renderRect` draws in it. */
const LINE = "pointer-events-none absolute inset-0 rounded-sm border-2";
/** The frame is as wide as its container allows while its height stays within `--region-max-height` (default 420px),
 *  so the aspect ratio always holds and the boxes line up with the media. A container may set the variable. */
const surfaceWidth = (ratio: number) => `min(100%, calc(var(--region-max-height, 420px) * ${ratio}))`;
const STEP = 0.01;
let fallbackId = 0;
const pct = (v: number) => `${v * 100}%`;

function preview(drag: Drag | null, rects: EditableRect[]): { rects: EditableRect[]; draft: NormRect | null } {
  if (!drag) return { rects, draft: null };
  const dx = drag.current.x - drag.start.x; const dy = drag.current.y - drag.start.y;
  if (drag.kind === "draw") return { rects, draft: rectFromDrag(drag.start, drag.current) };
  return {
    rects: rects.map((r) => (r.id !== drag.id ? r : { ...r, rect: drag.kind === "move" ? moveRect(r.rect, dx, dy) : resizeRect(r.rect, drag.handle, dx, dy) })),
    draft: null,
  };
}

/** Draws, moves and resizes normalized rectangles over a frame. Drags clamp to the frame; zero-area rects never reach onChange. */
export function RegionEditor({ label, frame, rects, selectedId, onSelect, onChange, createId, maxRects = 1, defaultTone, renderRect }: RegionEditorProps) {
  const t = useT();
  const surface = useRef<HTMLDivElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [status, setStatus] = useState("");
  useEffect(() => {
    if (video.current && frame.kind === "video" && frame.timeMs !== undefined) {
      try { video.current.currentTime = frame.timeMs / 1000; } catch { /* media not ready */ }
    }
  }, [frame.kind, frame.timeMs, frame.src]);

  const point = (e: ReactPointerEvent): Point => toNormalized(e.clientX, e.clientY, surface.current!.getBoundingClientRect());
  function begin(e: ReactPointerEvent, next: Drag) {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as Element & { setPointerCapture?(id: number): void }).setPointerCapture?.(e.pointerId);
    setDrag(next);
  }
  function onSurfaceDown(e: ReactPointerEvent) {
    if (e.button !== undefined && e.button !== 0) return;
    const p = point(e);
    if (rects.length >= maxRects && maxRects !== 1) { onSelect(null); setStatus(t("common.p2.maxAreas", { n: maxRects })); return; }
    onSelect(null);
    begin(e, { kind: "draw", start: p, current: p, pointerId: e.pointerId });
  }
  function onMove(e: ReactPointerEvent) {
    if (!drag) return;
    const p = point(e);
    setDrag({ ...drag, current: p });
  }
  function onUp(e: ReactPointerEvent) {
    if (!drag) return;
    const final = { ...drag, current: point(e) } as Drag;
    setDrag(null);
    const result = preview(final, rects);
    if (final.kind === "draw") {
      if (!result.draft || !isValidNormRect(result.draft)) { setStatus(t("common.p2.regionTooSmall")); return; }
      const id = createId?.() ?? `rect-${++fallbackId}`;
      const created: EditableRect = { id, rect: result.draft, label, tone: defaultTone ?? rects[0]?.tone };
      setStatus("");
      onChange(maxRects === 1 ? [created] : [...rects, created]);
      onSelect(id);
      return;
    }
    const moved = result.rects.find((r) => r.id === final.id);
    if (moved && isValidNormRect(moved.rect) && (final.current.x !== final.start.x || final.current.y !== final.start.y)) onChange(result.rects);
  }
  function onKey(e: KeyboardEvent, r: EditableRect) {
    const dirs: Record<string, [number, number]> = { ArrowLeft: [-STEP, 0], ArrowRight: [STEP, 0], ArrowUp: [0, -STEP], ArrowDown: [0, STEP] };
    if (dirs[e.key]) {
      e.preventDefault();
      const [dx, dy] = dirs[e.key];
      const next = e.shiftKey ? resizeRect(r.rect, "se", dx, dy) : moveRect(r.rect, dx, dy);
      if (isValidNormRect(next)) onChange(rects.map((x) => (x.id === r.id ? { ...x, rect: next } : x)));
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      onChange(rects.filter((x) => x.id !== r.id));
      onSelect(null);
    }
  }

  const view = preview(drag, rects);
  return <div className="flex flex-col gap-1.5">
    <div ref={surface} data-testid="region-surface" aria-label={label} role="application"
      className="relative mx-auto max-w-full cursor-crosshair touch-none overflow-visible rounded-md border border-border bg-surface-3 select-none"
      style={{ aspectRatio: `${frame.width} / ${frame.height}`, width: surfaceWidth(frame.width / frame.height) }}
      onPointerDown={onSurfaceDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => setDrag(null)}>
      {frame.src && frame.kind === "image" && <img src={frame.src} alt="" draggable={false} className="pointer-events-none absolute inset-0 size-full object-contain" />}
      {frame.src && frame.kind === "video" && <video ref={video} src={frame.src} muted playsInline preload="auto" className="pointer-events-none absolute inset-0 size-full object-contain" />}
      {!frame.src && <div className="absolute inset-0 grid place-items-center text-sm text-faint" aria-hidden="true">{frame.width} × {frame.height}</div>}
      {view.rects.map((r) => {
        const selected = r.id === selectedId;
        return <div key={r.id} role="group" aria-label={r.label} tabIndex={0}
          className={cn(RECT, TONE_CLASS[r.tone ?? "region"], "cursor-move focus-visible:outline-3 focus-visible:outline-offset-2 focus-visible:outline-accent",
            "[&_img]:pointer-events-none [&_img]:size-full [&_img]:object-contain",
            selected && "ring-2 ring-accent/50 ring-offset-2 ring-offset-surface")}
          style={{ left: pct(r.rect.x), top: pct(r.rect.y), width: pct(r.rect.width), height: pct(r.rect.height) }}
          onFocus={() => onSelect(r.id)} onKeyDown={(e) => onKey(e, r)}
          onPointerDown={(e) => { onSelect(r.id); const p = point(e); begin(e, { kind: "move", id: r.id, start: p, current: p, pointerId: e.pointerId }); }}>
          {renderRect?.(r)}
          <span aria-hidden="true" className={cn(LINE, TONE_LINE[r.tone ?? "region"])} />
          <span className="pointer-events-none absolute -top-5 left-0 rounded-sm bg-accent-solid px-1 text-xs whitespace-nowrap text-on-accent">{r.label}</span>
          {selected && <ResizeHandles label={r.label} onPointerDown={(e, handle) => {
            const p = point(e); begin(e, { kind: "resize", id: r.id, handle, start: p, current: p, pointerId: e.pointerId });
          }} />}
        </div>;
      })}
      {view.draft && <div className={cn(RECT, TONE_CLASS.region, "pointer-events-none border-2 border-accent border-dashed")}
        style={{ left: pct(view.draft.x), top: pct(view.draft.y), width: pct(view.draft.width), height: pct(view.draft.height) }} />}
    </div>
    <p className="min-h-4.5 text-sm text-danger" role="status" aria-live="polite">{status}</p>
  </div>;
}
