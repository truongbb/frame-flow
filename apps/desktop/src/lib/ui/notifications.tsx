import { toast } from "sonner";
import { Toaster } from "@/components/ui/sonner";

type Tone = "error" | "warning" | "success";

/** A button on the toast, for the one thing the user is likely to do next. */
export interface NotifyAction { label: string; onClick: () => void }

/** Shows a toast; the same message and tone at once shows only one toast (the id dedupes it). */
export function notify(message: string, tone: Tone = "success", action?: NotifyAction): void {
  toast[tone](message, {
    id: `${tone}:${message}`,
    duration: tone === "success" ? 5000 : 12000,
    ...(action ? { action: { label: action.label, onClick: () => action.onClick() } } : {}),
  });
}

/** The app's toast region (AppShell mounts it once). */
export function ToastViewport() {
  return <Toaster />;
}
