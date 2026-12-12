import { useState } from "react";
import { Modal } from "@/lib/ui/Modal";

/** The outcome-unknown acknowledgement. Retry stays disabled until the possible charge is acknowledged. */
export function RetryDialog({ open, onConfirm, onClose, pending }: { open: boolean; onConfirm(): void; onClose(): void; pending: boolean }) {
  const [acknowledged, setAcknowledged] = useState(false);
  if (!open) return null;
  const close = () => { setAcknowledged(false); onClose(); };
  return <Modal title="Retry may charge again" onClose={close} busy={pending}>
    <p className="dialog-intro">The provider may already have processed and billed this request. Retrying sends it again.</p>
    <label className="check-row"><input type="checkbox" checked={acknowledged} disabled={pending} onChange={(e) => setAcknowledged(e.target.checked)} />I understand this request may be charged again</label>
    <div className="dialog-actions">
      <button type="button" className="button secondary" disabled={pending} onClick={close}>Cancel</button>
      <button type="button" className="button primary" disabled={!acknowledged || pending} onClick={() => { if (acknowledged && !pending) onConfirm(); }}>Retry</button>
    </div>
  </Modal>;
}
