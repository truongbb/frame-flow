import { create } from "zustand";
import { Icon, type IconName } from "./Icon";
import "@/features/sources/library-repair.css";

type Toast = { id: number; message: string; tone: "error" | "warning" | "success" };
let sequence = 0;
const useToasts = create<{ items: Toast[] }>(() => ({ items: [] }));
export function notify(message: string, tone: Toast["tone"] = "success") {
  if (useToasts.getState().items.some((t) => t.message === message && t.tone === tone)) return;
  const id = ++sequence;
  useToasts.setState((s) => ({ items: [...s.items.filter((t) => t.message !== message), { id, message, tone }].slice(-4) }));
  setTimeout(() => dismiss(id), tone === "success" ? 5000 : 12000);
}
function dismiss(id: number) { useToasts.setState((s) => ({ items: s.items.filter((t) => t.id !== id) })); }
const ICON: Record<Toast["tone"], IconName> = { success: "check", error: "alert", warning: "alert" };
export function ToastViewport() {
  const items = useToasts((s) => s.items);
  return <div className="toast-viewport" aria-live="polite" aria-label="Notifications">
    {items.map((t) => <div key={t.id} className={`toast toast-${t.tone}`} role="status">
      <span className="toast-icon" aria-hidden="true"><Icon name={ICON[t.tone]} size={15} /></span>
      <span>{t.message}</span>
      <button type="button" className="icon-button" aria-label="Dismiss notification" onClick={() => dismiss(t.id)}><Icon name="close" size={15} /></button>
    </div>)}
  </div>;
}
