import { useId, useRef } from "react";
import { useT } from "@/i18n";
import type { WatermarkAnchor } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import { ANCHOR_LABELS, ANCHOR_ROWS } from "./watermark-form";

/** The 3×3 quick placement: one radio per anchor. Arrow keys move the choice, like any radio group. */
export function AnchorGrid({ value, onChange, disabled = false, label }: {
  value: WatermarkAnchor; onChange(anchor: WatermarkAnchor): void; disabled?: boolean; label: string;
}) {
  const t = useT();
  const labelId = useId();
  const cells = ANCHOR_ROWS.flat();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  function move(index: number, dx: number, dy: number) {
    const row = Math.floor(index / 3) + dy;
    const col = (index % 3) + dx;
    if (row < 0 || row > 2 || col < 0 || col > 2) return;
    const next = row * 3 + col;
    onChange(cells[next]!);
    buttons.current[next]?.focus();
  }
  return <div className="flex flex-col gap-1.5">
    <span id={labelId} className="text-sm font-medium text-text-strong">{label}</span>
    <div role="radiogroup" aria-labelledby={labelId} className="grid w-30 grid-cols-3 gap-1.5 rounded-md border border-border bg-surface-2 p-1.5">
      {cells.map((anchor, index) => {
        const on = anchor === value;
        return <button key={anchor} ref={(el) => { buttons.current[index] = el; }} type="button" role="radio" aria-checked={on} aria-label={t(ANCHOR_LABELS[anchor])} title={t(ANCHOR_LABELS[anchor])}
          disabled={disabled} tabIndex={on ? 0 : -1}
          onClick={() => onChange(anchor)}
          onKeyDown={(e) => {
            const step = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[e.key];
            if (!step) return;
            e.preventDefault();
            move(index, step[0]!, step[1]!);
          }}
          className={cn("h-7 rounded-sm border transition outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:cursor-not-allowed disabled:opacity-50",
            on ? "border-accent-solid bg-accent-solid" : "border-border-strong bg-surface hover:bg-accent-tint")} />;
      })}
    </div>
  </div>;
}
