import type { ReactNode } from "react";
import type { LucideIcon } from "./icons";

export interface FieldProps {
  label: string;
  htmlFor?: string;
  /** Rendered below the control with id `${htmlFor}-help`; linking it via aria-describedby is the caller's job. */
  help?: string;
  error?: string | string[];
  icon?: LucideIcon;
  children: ReactNode;
}

/** One-column field: the label above the control, then help and one alert line per error. */
export function Field({ label, htmlFor, help, error, icon: Icon, children }: FieldProps) {
  const errors = error === undefined ? [] : Array.isArray(error) ? error : [error];
  return (
    <div data-slot="field" className="flex flex-col gap-1.5">
      <label htmlFor={htmlFor} className="inline-flex items-center gap-1.5 text-sm font-medium text-text-strong">
        {Icon ? <Icon aria-hidden="true" className="size-3.5 text-muted" /> : null}
        {label}
      </label>
      {children}
      {help ? <p id={htmlFor ? `${htmlFor}-help` : undefined} className="text-sm text-muted">{help}</p> : null}
      {errors.map((message, index) => (
        <p key={index} role="alert" className="text-sm text-danger">{message}</p>
      ))}
    </div>
  );
}
