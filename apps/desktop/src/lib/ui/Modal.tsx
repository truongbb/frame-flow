import { useEffect, useId, useRef, type ReactNode } from "react";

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
  return <div className="modal-backdrop" onKeyDown={(e) => { if (e.key === "Escape" && !busy) { e.stopPropagation(); onClose(); } }}>
    <div ref={ref} className={`modal-panel ${className}`} role="dialog" aria-modal="true" aria-labelledby={id}>
      <div className="dialog-heading"><div>{eyebrow && <span className="eyebrow">{eyebrow}</span>}<h2 id={id}>{title}</h2></div>
        <button type="button" className="icon-button" aria-label="Close" disabled={busy} onClick={onClose}>×</button></div>
      {children}
    </div>
  </div>;
}
