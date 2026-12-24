import type { ReactNode } from "react";

/** A two-column grid for short related fields. Labels, controls and messages share rows, so a label that wraps does not push its control out of line. A wrapper around one field needs `contents`. */
export function FieldPair({ children }: { children: ReactNode }) {
  return <div data-slot="field-pair" className="-mb-3 grid grid-cols-2 gap-x-3 [&_[data-slot=field]]:row-span-3 [&_[data-slot=field]]:mb-3 [&_[data-slot=field]]:grid [&_[data-slot=field]]:min-w-0 [&_[data-slot=field]]:grid-rows-subgrid [&_[data-slot=field-notes]]:flex!">{children}</div>;
}
