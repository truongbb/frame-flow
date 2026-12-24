import type { ReactNode } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Icons } from "./icons";

export interface PageHeaderProps {
  title: string;
  description?: string;
  /** A small line right under the title, e.g. a path or a status badge. */
  detail?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
}

export function PageHeader({ title, description, detail, actions, back }: PageHeaderProps) {
  return (
    <header data-slot="page-header" className="flex items-start gap-3">
      {back ? (
        <Button asChild variant="ghost" size="icon">
          <Link to={back.to} aria-label={back.label}><Icons.back aria-hidden="true" /></Link>
        </Button>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h1 className="text-xl font-semibold text-text-strong">{title}</h1>
        {detail ? <div className="min-w-0 text-xs text-muted">{detail}</div> : null}
        {description ? <p className="text-base text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </header>
  );
}
