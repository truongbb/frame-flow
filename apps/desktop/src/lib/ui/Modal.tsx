import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** A modal dialog (role="dialog", aria-modal). Escape calls onClose unless `busy`. Focus moves into the dialog on open. */
export function Modal({ title, eyebrow, onClose, busy = false, children, className = "" }: { title: string; eyebrow?: string; onClose(): void; busy?: boolean; children: ReactNode; className?: string }) {
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>("input:not([disabled]),select,textarea,button:not([disabled])");
    first?.focus();
    return () => previous?.focus?.();
  }, []);
  return createPortal(<div className="modal-backdrop" onKeyDown={(e) => {
    if (e.key === "Escape" && !busy) { e.stopPropagation(); onClose(); }
    if (e.key === "Tab") {
      const controls = ref.current?.querySelectorAll<HTMLElement>("button:not([disabled]),a[href],input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex='0']");
      const first = controls?.[0], last = controls?.[controls.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
      if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    }
  }}>
    <div ref={ref} className={`modal-panel ${className}`} role="dialog" aria-modal="true" aria-labelledby={id}>
      <div className="dialog-heading"><div>{eyebrow && <span className="eyebrow">{eyebrow}</span>}<h2 id={id}>{title}</h2></div>
        <button type="button" className="icon-button" aria-label="Close" disabled={busy} onClick={onClose}>×</button></div>
      {children}
    </div>
  </div>, document.body);
}
