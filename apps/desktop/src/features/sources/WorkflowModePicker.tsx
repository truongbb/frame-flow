import { useId, type ReactNode } from "react";
import type { WorkflowMode } from "@/lib/api/types";
import { useT } from "@/i18n";
import { Section } from "@/components/app/Section";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { WORKFLOW_MODES, workflowModeLabel } from "@/features/settings/workflow-modes";

export const WORKFLOW_NOTE_MAX = 3000;

export interface WorkflowModePickerProps {
  /** The video's own override; null follows the Settings default. */
  mode: WorkflowMode | null;
  effectiveMode: WorkflowMode;
  /** The Settings default, named in "Follows the default (<mode>)". */
  defaultMode: WorkflowMode | null;
  note: string;
  busy?: boolean;
  onModeChange(mode: WorkflowMode | null): void;
  onNoteChange(note: string): void;
  /** The Start button (AI modes) sits at the foot of the block. */
  action?: ReactNode;
}

/** How this video is processed, a note for the AI, and Start. */
export function WorkflowModePicker({ mode, effectiveMode, defaultMode, note, busy = false, onModeChange, onNoteChange, action }: WorkflowModePickerProps) {
  // useT() also re-renders the mode labels when the locale changes (they may read it).
  const t = useT();
  const id = useId();
  const followedDefault = defaultMode ?? effectiveMode;
  return <Section icon={Icons.ai} title={t("studio.ai.mode.title")}>
    <div className="flex flex-col gap-2" role="radiogroup" aria-labelledby={`${id}-mode`}>
      <span id={`${id}-mode`} className="text-sm font-medium text-text-strong">{t("studio.ai.mode.label")}</span>
      {WORKFLOW_MODES.map((option) => <div key={option.value}
        className="flex flex-col gap-0.5 rounded-md border border-border px-2.5 py-2 has-checked:border-accent">
        <label className="flex cursor-pointer items-center gap-2 text-base font-medium text-text">
          <input type="radio" name={`${id}-mode`} value={option.value} checked={effectiveMode === option.value} disabled={busy}
            className="accent-accent-solid" aria-describedby={`${id}-${option.value}-help`} onChange={() => onModeChange(option.value)} />
          {option.label}
        </label>
        <span className="pl-6 text-sm text-muted" id={`${id}-${option.value}-help`}>{option.help}</span>
      </div>)}
      {mode === null
        ? <p className="text-sm text-muted">{t("studio.ai.mode.followsDefault", { mode: workflowModeLabel(followedDefault) })}</p>
        : <Button type="button" variant="outline" size="sm" className="self-start" disabled={busy} onClick={() => onModeChange(null)}>
          {t("studio.ai.mode.useDefault")}
        </Button>}
    </div>
    <Field label={t("studio.ai.note")} htmlFor={`${id}-note`}>
      <Textarea id={`${id}-note`} rows={3} maxLength={WORKFLOW_NOTE_MAX} disabled={busy} value={note}
        placeholder={t("studio.ai.mode.notePlaceholder")} onChange={(e) => onNoteChange(e.target.value)} />
      <span className="self-end text-xs text-muted tabular-nums">{t("studio.ai.mode.noteCount", { count: note.length, max: WORKFLOW_NOTE_MAX })}</span>
    </Field>
    {action && <div className="flex flex-wrap items-center justify-end gap-3">{action}</div>}
  </Section>;
}
