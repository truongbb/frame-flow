import type { ComponentProps, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { hasMessage, useT, type MessageKey } from "@/i18n";
import type { LucideIcon } from "./icons";

export type IconButtonProps = Omit<ComponentProps<typeof Button>, "children" | "variant" | "size" | "asChild" | "aria-label" | "aria-pressed" | "aria-keyshortcuts"> & {
  icon: LucideIcon;
  /** A message key, or text that is already translated. */
  label: MessageKey | string;
  variant?: "ghost" | "outline" | "default";
  size?: "sm" | "md";
  pressed?: boolean;
  /** Keyboard shortcut in ARIA notation (e.g. "Mod+S"); shown in the tooltip and set as aria-keyshortcuts. */
  shortcut?: string;
  /** Extra detail shown under the label in the tooltip (e.g. an issue list); already translated. The accessible name stays `label`. */
  tooltip?: ReactNode;
};

/** An icon-only button that always carries an accessible name and a tooltip with the same text. */
export function IconButton({ icon: Icon, label, variant = "ghost", size = "md", pressed, shortcut, tooltip, ...props }: IconButtonProps) {
  const t = useT();
  const name = hasMessage(label) ? t(label) : label;
  const button = (
    <Button
      data-slot="icon-button"
      type="button"
      variant={variant}
      size={size === "sm" ? "icon-sm" : "icon"}
      aria-label={name}
      aria-pressed={pressed}
      aria-keyshortcuts={shortcut}
      {...props}
    >
      <Icon aria-hidden="true" />
    </Button>
  );
  // The tooltip hangs on a wrapper: a disabled button gets no pointer events or focus, so the wrapper is what opens
  // its tooltip (e.g. why Save is disabled), and it becomes focusable only then. It is always rendered, so the button
  // keeps its identity (and focus) when it toggles. The accessible name stays on the button.
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span data-slot="icon-button-trigger" tabIndex={props.disabled ? 0 : undefined}
          className="inline-flex shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent/40">{button}</span>
      </TooltipTrigger>
      <TooltipContent>
        <span className="inline-flex items-center gap-2">
          {name}
          {shortcut ? <kbd className="font-sans text-xs opacity-70">{shortcut}</kbd> : null}
        </span>
        {tooltip ? <div className="mt-1 text-xs">{tooltip}</div> : null}
      </TooltipContent>
    </Tooltip>
  );
}
