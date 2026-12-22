import { useId, type ReactNode } from "react";
import type { LucideIcon } from "./icons";

export interface SectionProps {
  icon?: LucideIcon;
  title: string;
  actions?: ReactNode;
  children: ReactNode;
}

/** A panel or form group with a titled header; the section is named by its heading. */
export function Section({ icon: Icon, title, actions, children }: SectionProps) {
  const titleId = useId();
  return (
    <section data-slot="section" aria-labelledby={titleId} className="rounded-lg border border-border bg-surface">
      <header className="flex items-center gap-2 border-b border-border px-4 py-3">
        {Icon ? <Icon aria-hidden="true" className="size-4 text-muted" /> : null}
        <h2 id={titleId} className="text-md font-semibold text-text-strong">{title}</h2>
        {actions ? <div className="ml-auto flex items-center gap-2">{actions}</div> : null}
      </header>
      <div className="flex flex-col gap-4 p-4">{children}</div>
    </section>
  );
}
