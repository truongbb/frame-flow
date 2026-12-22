import type { ReactNode } from "react";
import type { LucideIcon } from "./icons";

export interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  action?: ReactNode;
}

export function EmptyState({ icon: Icon, title, description, action }: EmptyStateProps) {
  return (
    <div data-slot="empty-state" className="flex flex-col items-center justify-center gap-3 px-6 py-12 text-center">
      <div className="flex size-12 items-center justify-center rounded-lg bg-surface-2 text-muted">
        <Icon aria-hidden="true" className="size-6" />
      </div>
      <h2 className="text-lg font-semibold text-text-strong">{title}</h2>
      {description ? <p className="max-w-sm text-base text-muted">{description}</p> : null}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}
