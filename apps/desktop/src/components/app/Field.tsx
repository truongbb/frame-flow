import type { ReactNode } from "react";
import type { LucideIcon } from "./icons";

export interface FieldProps {
  label: string;
  htmlFor?: string;
  /** Rendered below the control with id `${htmlFor}-help`; linking it via aria-describedby is the caller's job. */
  help?: string;
  error?: string | string[];
  icon?: LucideIcon;
  /** Shown beside the label but not part of it (e.g. a status pill), so the control keeps its plain name. */
  labelExtra?: ReactNode;
  children: ReactNode;
}

/** One-column field: the label above the control, then help and one alert line per error. Always these three blocks, which FieldPair lines up. */
export function Field({ label, htmlFor, help, error, icon: Icon, labelExtra, children }: FieldProps) {
  const errors = error === undefined ? [] : Array.isArray(error) ? error : [error];
  const labelElement = (
    <label htmlFor={htmlFor} className="inline-flex items-center gap-1.5 text-sm font-medium text-text-strong">
      {Icon ? <Icon aria-hidden="true" className="size-3.5 text-muted" /> : null}
      {label}
    </label>
  );
  return (
    <div data-slot="field" className="flex flex-col gap-1.5">
      {labelExtra ? <div className="flex flex-wrap items-center gap-2">{labelElement}{labelExtra}</div> : labelElement}
      <div className="flex min-w-0 flex-col gap-1.5">{children}</div>
      {/* Hidden while empty, except in a FieldPair: WebKit sizes the shared rows wrongly when a field lacks its last block. */}
      <div data-slot="field-notes" className="flex flex-col gap-1.5 empty:hidden">
      {help ? <p id={htmlFor ? `${htmlFor}-help` : undefined} className="text-sm text-muted">{help}</p> : null}
      {errors.map((message, index) => (
        <p key={index} role="alert" className="text-sm text-danger">{message}</p>
      ))}
      </div>
    </div>
  );
}
