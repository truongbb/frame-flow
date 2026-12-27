import type { PointerEvent } from "react";
import type { Handle } from "@/lib/geometry";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";

const POSITIONS: Record<Handle, string> = {
  nw: "-left-3 -top-3 cursor-nwse-resize", ne: "-right-3 -top-3 cursor-nesw-resize",
  sw: "-left-3 -bottom-3 cursor-nesw-resize", se: "-right-3 -bottom-3 cursor-nwse-resize",
  n: "left-1/2 -top-3 -translate-x-1/2 cursor-ns-resize",
  s: "left-1/2 -bottom-3 -translate-x-1/2 cursor-ns-resize",
  w: "-left-3 top-1/2 -translate-y-1/2 cursor-ew-resize",
  e: "-right-3 top-1/2 -translate-y-1/2 cursor-ew-resize",
};

/** A 24 px hit target around each visible grip; pointer-down never reaches the move gesture. */
export function ResizeHandles({ label, onPointerDown }: {
  label: string; onPointerDown(e: PointerEvent<HTMLSpanElement>, handle: Handle): void;
}) {
  const t = useT();
  return (Object.keys(POSITIONS) as Handle[]).map((handle) => <span key={handle} data-handle={handle}
    aria-label={t("studio.stage.resizeHandle", { label, handle })}
    title={t("studio.stage.resizeHandle", { label, handle })}
    className={cn("absolute z-10 grid size-6 touch-none place-items-center", POSITIONS[handle])}
    onPointerDown={(e) => { e.preventDefault(); e.stopPropagation(); onPointerDown(e, handle); }}>
    <span className={cn("pointer-events-none rounded-sm border-2 border-accent bg-surface shadow-sm",
      handle.length === 2 ? "size-2.5" : handle === "n" || handle === "s" ? "h-2 w-4" : "h-4 w-2")} />
  </span>);
}
