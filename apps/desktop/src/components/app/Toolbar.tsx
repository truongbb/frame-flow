import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export function Toolbar({ label, orientation = "horizontal", children }: {
  label: string;
  /** A vertical toolbar stacks its controls and fills its container's height (e.g. a rail). */
  orientation?: "horizontal" | "vertical";
  children: ReactNode;
}) {
  return (
    <div data-slot="toolbar" role="toolbar" aria-label={label} aria-orientation={orientation}
      className={cn("flex gap-1", orientation === "vertical" ? "h-full flex-col items-center" : "items-center")}>
      {children}
    </div>
  );
}
