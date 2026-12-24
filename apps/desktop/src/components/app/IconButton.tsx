import type { ComponentProps, ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { hasMessage, useT, type MessageKey } from "@/i18n";
import type { LucideIcon } from "./icons";

export type IconButtonProps = Omit<ComponentProps<typeof Button>, "children" | "variant" | "size" | "asChild" | "aria-label" | "aria-pressed" | "aria-keyshortcuts"> & {
  icon: LucideIcon;
  /** A message key, or text that is already translated. */
  label: MessageKey | string;
  /** `destructive` is the app's one icon-only delete look: a red icon that fills red on hover. */
  variant?: "ghost" | "outline" | "default" | "destructive";
  size?: "sm" | "md";
  pressed?: boolean;
  /** Keyboard shortcut in ARIA notation (e.g. "Mod+S"); shown in the tooltip and set as aria-keyshortcuts. */
  shortcut?: string;
  /** Extra detail shown under the label in the tooltip (e.g. an issue list); already translated. The accessible name stays `label`. */
  tooltip?: ReactNode;
  /**
   * Opt-in: why the button is disabled (e.g. what blocks Save), shown in its tooltip while it is disabled. A disabled
   * button gets no pointer events or focus, so with this prop the tooltip hangs on a wrapper that is always rendered
   * (the button never remounts) and is focusable only while the button is disabled. Pass a stable value, `null` when
   * there is no reason: switching between `undefined` and a value changes the DOM.
   */
  disabledReason?: ReactNode;
};

/** An icon-only button that always carries an accessible name and a tooltip with the same text. */
export function IconButton({ icon: Icon, label, variant = "ghost", size = "md", pressed, shortcut, tooltip, disabledReason, className, ...props }: IconButtonProps) {
  const t = useT();
  const name = hasMessage(label) ? t(label) : label;
  const destructive = variant === "destructive";
  const button = (
    <Button
      data-slot="icon-button"
      type="button"
      variant={destructive ? "ghost" : variant}
      data-variant={variant}
      size={size === "sm" ? "icon-sm" : "icon"}
      aria-label={name}
      aria-pressed={pressed}
      aria-keyshortcuts={shortcut}
      className={cn("aria-pressed:bg-accent-tint aria-pressed:text-accent-strong", destructive && "text-danger hover:bg-danger hover:text-on-danger focus-visible:ring-danger/30", className)}
      {...props}
    >
      <Icon aria-hidden="true" />
    </Button>
  );
  const reason = props.disabled && disabledReason != null ? disabledReason : null;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        {disabledReason === undefined ? button : (
          <span data-slot="icon-button-trigger" tabIndex={props.disabled ? 0 : undefined}
            className="inline-flex shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent/40">{button}</span>
        )}
      </TooltipTrigger>
      <TooltipContent>
        <span className="inline-flex items-center gap-2">
          {name}
          {shortcut ? <kbd className="font-sans text-xs opacity-70">{shortcut}</kbd> : null}
        </span>
        {tooltip ? <div className="mt-1 text-xs">{tooltip}</div> : null}
        {reason ? <div className="mt-1 text-xs">{reason}</div> : null}
      </TooltipContent>
    </Tooltip>
  );
}
