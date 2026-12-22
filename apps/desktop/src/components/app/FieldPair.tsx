import type { ReactNode } from "react";

/** A two-column grid for short related fields. */
export function FieldPair({ children }: { children: ReactNode }) {
  return <div data-slot="field-pair" className="grid grid-cols-2 gap-3">{children}</div>;
}
