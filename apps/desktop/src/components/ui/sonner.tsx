import type * as React from "react"
import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react"
import { Toaster as Sonner, type ToasterProps } from "sonner"
import { useT } from "@/i18n"
import { useTheme } from "@/lib/theme"

// Sonner injects its own unlayered stylesheet, which beats every Tailwind layer; the stacking order
// (above Radix overlays at z-100) and the tone colours therefore go in as inline style.
const TONES = {
  zIndex: 110,
  "--normal-bg": "var(--color-surface)",
  "--normal-text": "var(--color-text)",
  "--normal-border": "var(--color-border)",
  "--success-bg": "var(--color-ok-bg)",
  "--success-text": "var(--color-ok)",
  "--success-border": "var(--color-ok-border)",
  "--error-bg": "var(--color-danger-bg)",
  "--error-text": "var(--color-danger)",
  "--error-border": "var(--color-danger-border)",
  "--warning-bg": "var(--color-warn-bg)",
  "--warning-text": "var(--color-warn)",
  "--warning-border": "var(--color-warn-border)",
  "--info-bg": "var(--color-info-bg)",
  "--info-text": "var(--color-info)",
  "--info-border": "var(--color-info-border)",
  "--border-radius": "var(--radius-lg)",
} as React.CSSProperties

function Toaster({ toastOptions, ...props }: Omit<ToasterProps, "style">) {
  const t = useT()
  // Sonner themes its own chrome (close button, loader) from this; the tone colours come from TONES.
  const theme = useTheme((s) => s.choice)
  // Sonner does not forward unknown props, so the data-slot marker sits on a layout-neutral wrapper.
  return (
    <div data-slot="toaster" className="contents">
      <Sonner
        theme={theme}
        className="toaster group z-110"
        position="bottom-right"
        visibleToasts={4}
        closeButton
        richColors
        containerAriaLabel={t("common.notifications")}
        toastOptions={{ closeButtonAriaLabel: t("common.dismissNotification"), ...toastOptions }}
        icons={{
          success: <CircleCheckIcon className="size-4" />,
          info: <InfoIcon className="size-4" />,
          warning: <TriangleAlertIcon className="size-4" />,
          error: <OctagonXIcon className="size-4" />,
          loading: <Loader2Icon className="size-4 animate-spin" />,
        }}
        style={TONES}
        {...props}
      />
    </div>
  )
}

export { Toaster }
