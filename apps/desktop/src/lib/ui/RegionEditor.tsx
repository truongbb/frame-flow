import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { isValidNormRect, moveRect, rectFromDrag, resizeRect, toNormalized, type Handle, type NormRect, type Point } from "@/lib/geometry";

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

const HANDLES: Handle[] = ["nw", "ne", "sw", "se"];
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
    if (rects.length >= maxRects && maxRects !== 1) { onSelect(null); setStatus(`At most ${maxRects} areas`); return; }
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
      if (!result.draft || !isValidNormRect(result.draft)) { setStatus("Region too small"); return; }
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
  return <div className="region-editor">
    <div ref={surface} className="region-surface" data-testid="region-surface" aria-label={label} role="application"
      style={{ aspectRatio: `${frame.width} / ${frame.height}` }}
      onPointerDown={onSurfaceDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => setDrag(null)}>
      {frame.src && frame.kind === "image" && <img src={frame.src} alt="" draggable={false} className="region-media" />}
      {frame.src && frame.kind === "video" && <video ref={video} src={frame.src} muted playsInline preload="auto" className="region-media" />}
      {!frame.src && <div className="region-neutral" aria-hidden="true">{frame.width} × {frame.height}</div>}
      {view.rects.map((r) => {
        const selected = r.id === selectedId;
        return <div key={r.id} role="group" aria-label={r.label} tabIndex={0}
          className={`region-rect tone-${r.tone ?? "region"} ${selected ? "is-selected" : ""}`}
          style={{ left: pct(r.rect.x), top: pct(r.rect.y), width: pct(r.rect.width), height: pct(r.rect.height) }}
          onFocus={() => onSelect(r.id)} onKeyDown={(e) => onKey(e, r)}
          onPointerDown={(e) => { onSelect(r.id); const p = point(e); begin(e, { kind: "move", id: r.id, start: p, current: p, pointerId: e.pointerId }); }}>
          {renderRect?.(r)}
          <span className="region-label">{r.label}</span>
          {selected && HANDLES.map((h) => <span key={h} className={`region-handle handle-${h}`} data-handle={h}
            onPointerDown={(e) => { const p = point(e); begin(e, { kind: "resize", id: r.id, handle: h, start: p, current: p, pointerId: e.pointerId }); }} />)}
        </div>;
      })}
      {view.draft && <div className="region-rect is-draft" style={{ left: pct(view.draft.x), top: pct(view.draft.y), width: pct(view.draft.width), height: pct(view.draft.height) }} />}
    </div>
    <p className="region-status" role="status" aria-live="polite">{status}</p>
  </div>;
}
