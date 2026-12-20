import { useId, type ReactNode } from "react";
import type { WorkflowMode } from "@/lib/api/types";
import { WORKFLOW_MODES, workflowModeLabel } from "@/features/settings/workflow-modes";

export const WORKFLOW_NOTE_MAX = 3000;

export interface WorkflowModePickerProps {
  /** The video's own override; null follows the Settings default. */
  mode: WorkflowMode | null;
  effectiveMode: WorkflowMode;
  /** The Settings default, named in "Theo mặc định (<mode>)". */
  defaultMode: WorkflowMode | null;
  note: string;
  busy?: boolean;
  onModeChange(mode: WorkflowMode | null): void;
  onNoteChange(note: string): void;
  /** The Bắt đầu button (AI modes) sits at the foot of the block. */
  action?: ReactNode;
}

/** Top block of Video Setup: how this video is processed, a note for the AI, and Bắt đầu. */
export function WorkflowModePicker({ mode, effectiveMode, defaultMode, note, busy = false, onModeChange, onNoteChange, action }: WorkflowModePickerProps) {
  const id = useId();
  const followedDefault = defaultMode ?? effectiveMode;
  return <section className="editor-section setup-workflow" aria-label="Chế độ xử lý">
    <div className="field mode-options" role="radiogroup" aria-labelledby={`${id}-mode`}>
      <span className="form-label" id={`${id}-mode`}>Chế độ</span>
      {WORKFLOW_MODES.map((option) => <div key={option.value} className="mode-option">
        <label><input type="radio" name={`${id}-mode`} value={option.value} checked={effectiveMode === option.value} disabled={busy}
          aria-describedby={`${id}-${option.value}-help`} onChange={() => onModeChange(option.value)} /> {option.label}</label>
        <span className="field-help" id={`${id}-${option.value}-help`}>{option.help}</span>
      </div>)}
      {mode === null
        ? <p className="field-help">Theo mặc định ({workflowModeLabel(followedDefault)})</p>
        : <button type="button" className="button secondary small" disabled={busy} onClick={() => onModeChange(null)}>Dùng mặc định</button>}
    </div>
    <div className="field"><label className="form-label" htmlFor={`${id}-note`}>Ghi chú cho AI</label>
      <textarea id={`${id}-note`} className="form-input" rows={3} maxLength={WORKFLOW_NOTE_MAX} disabled={busy} value={note}
        placeholder="giọng nữ trẻ, giữ tên riêng tiếng Trung …" onChange={(e) => onNoteChange(e.target.value)} />
      <span className="char-count">{note.length} / {WORKFLOW_NOTE_MAX}</span>
    </div>
    {action && <div className="setup-workflow-action">{action}</div>}
  </section>;
}
