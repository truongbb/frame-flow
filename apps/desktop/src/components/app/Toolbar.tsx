import type { ReactNode } from "react";

export function Toolbar({ label, children }: { label: string; children: ReactNode }) {
  return <div data-slot="toolbar" role="toolbar" aria-label={label} className="flex items-center gap-1">{children}</div>;
}
