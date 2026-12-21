import { useId, useState } from "react";
import { Modal } from "@/lib/ui/Modal";

export type PipelineUntil = "translated" | "preview_rendered";

/** The selected endpoint is enforced by the engine: review mode never queues TTS. */
export function PipelineStartDialog({ pending = false, onClose, onStart }: {
  pending?: boolean; onClose(): void; onStart(until: PipelineUntil): void;
}) {
  const [until, setUntil] = useState<PipelineUntil>("translated");
  const id = useId();
  return <Modal title="Choose how to run" onClose={onClose} busy={pending}>
    <fieldset className="pipeline-run-options" disabled={pending}>
      <legend>After translating Vietnamese subtitles</legend>
      <label className="pipeline-run-option"><input type="radio" name={id} value="translated" checked={until === "translated"} onChange={() => setUntil("translated")} />
        <span><strong>Review Vietsub before voice</strong><small>Stop after translation. Edit subtitles in the Editor, then generate voice when ready.</small></span></label>
      <label className="pipeline-run-option"><input type="radio" name={id} value="preview_rendered" checked={until === "preview_rendered"} onChange={() => setUntil("preview_rendered")} />
        <span><strong>Continue automatically</strong><small>Translate, generate voice and render a preview without a review stop.</small></span></label>
    </fieldset>
    <div className="dialog-actions"><button type="button" className="button secondary" disabled={pending} onClick={onClose}>Cancel</button>
      <button type="button" className="button primary" disabled={pending} onClick={() => onStart(until)}>{pending ? "Starting…" : "Start processing"}</button></div>
  </Modal>;
}
