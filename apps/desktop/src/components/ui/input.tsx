import * as React from "react"
import { cn } from "@/lib/utils"

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "h-8 w-full min-w-0 rounded-md border border-border-strong bg-transparent px-3 py-1 text-base transition outline-none selection:bg-accent-solid selection:text-on-accent file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-base file:font-medium file:text-text placeholder:text-muted disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50",
        "focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/40",
        "aria-invalid:border-danger aria-invalid:ring-danger/30",
        className
      )}
      {...props}
    />
  )
}

export { Input }
