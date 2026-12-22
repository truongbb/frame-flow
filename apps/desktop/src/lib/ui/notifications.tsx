import { toast } from "sonner";
import { Toaster } from "@/components/ui/sonner";

type Tone = "error" | "warning" | "success";

/** Shows a toast; the same message and tone at once shows only one toast (the id dedupes it). */
export function notify(message: string, tone: Tone = "success"): void {
  toast[tone](message, { id: `${tone}:${message}`, duration: tone === "success" ? 5000 : 12000 });
}

/** The app's toast region (AppShell mounts it once). */
export function ToastViewport() {
  return <Toaster />;
}
