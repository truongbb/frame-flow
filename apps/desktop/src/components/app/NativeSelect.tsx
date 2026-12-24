import { forwardRef, type ComponentProps } from "react";
import { cn } from "@/lib/utils";
import { Icons } from "./icons";

/**
 * A native `<select>` styled like `Input`, with a chevron overlay. The app's only dropdown picker:
 * it keeps the platform's keyboard and screen-reader behaviour. `className` styles the select.
 */
export const NativeSelect = forwardRef<HTMLSelectElement, ComponentProps<"select">>(function NativeSelect({ className, children, ...props }, ref) {
  return (
    <div data-slot="native-select-wrapper" className="relative w-full min-w-0">
      <select
        ref={ref}
        data-slot="native-select"
        className={cn(
          "h-8 w-full min-w-0 appearance-none rounded-md border border-border-strong bg-surface py-1 pr-8 pl-3 text-base text-text transition outline-none disabled:cursor-not-allowed disabled:opacity-50",
          "focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/40",
          "aria-invalid:border-danger aria-invalid:ring-danger/30",
          className,
        )}
        {...props}
      >
        {children}
      </select>
      <Icons.expand aria-hidden="true" className="pointer-events-none absolute top-1/2 right-2 size-4 -translate-y-1/2 text-muted" />
    </div>
  );
});
