import { useId, type ReactNode } from "react";

/**
 * A hover/focus tooltip. The trigger must be focusable (a button or link) so keyboard users get the text too;
 * the text is also linked as the trigger's description for screen readers.
 */
export function Tooltip({ content, children, align = "center", placement = "above", className = "" }: {
  content: ReactNode; children(describedBy: string): ReactNode; align?: "center" | "start" | "end"; placement?: "above" | "below"; className?: string;
}) {
  const id = useId();
  return <span className={`tip-anchor ${className}`}>
    {children(id)}
    <span role="tooltip" id={id} className={`tip ${align === "center" ? "" : `align-${align}`} ${placement === "below" ? "below" : ""}`}>{content}</span>
  </span>;
}
