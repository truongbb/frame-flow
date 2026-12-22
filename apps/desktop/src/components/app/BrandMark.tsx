import { cn } from "@/lib/utils";

/** The FrameFlow three-bar mark (decorative; pair it with the brand name or an aria-label). */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg data-slot="brand-mark" aria-hidden="true" focusable="false" viewBox="-4 -3 37 40" className={cn("h-8 w-auto shrink-0", className)}>
      <g transform="rotate(-10 14.5 17)">
        <rect x="0" y="4" width="7" height="26" rx="2" className="fill-accent-solid" />
        <rect x="10" y="0" width="7" height="34" rx="2" className="fill-accent-border-strong" />
        <rect x="20" y="7.5" width="7" height="19" rx="2" className="fill-accent-border-strong" />
      </g>
    </svg>
  );
}
