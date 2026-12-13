import { Modal } from "./Modal";

/** Confirmation for destructive actions only (delete preset, delete provider key, delete cookies). */
export function ConfirmDialog({ title, message, confirmLabel, onConfirm, onCancel, pending = false }: {
  title: string; message: string; confirmLabel: string; onConfirm(): void; onCancel(): void; pending?: boolean;
}) {
  return <Modal title={title} onClose={onCancel} busy={pending}>
    <p className="dialog-intro">{message}</p>
    <div className="dialog-actions">
      <button type="button" className="button secondary" disabled={pending} onClick={onCancel}>Cancel</button>
      <button type="button" className="button danger" disabled={pending} onClick={onConfirm}>{confirmLabel}</button>
    </div>
  </Modal>;
}
