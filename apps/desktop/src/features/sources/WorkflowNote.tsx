import { useId, type ReactNode } from "react";
import { useT } from "@/i18n";
import { Section } from "@/components/app/Section";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { Textarea } from "@/components/ui/textarea";

const WORKFLOW_NOTE_MAX = 3000;

export interface WorkflowNoteProps {
  note: string;
  busy?: boolean;
  onNoteChange(note: string): void;
  /** What belongs next to the note: the AI connection and the AI run. Start is the top bar's. */
  children?: ReactNode;
}

/** The note the AI reads before it runs, and the AI's own controls under it. */
export function WorkflowNote({ note, busy = false, onNoteChange, children }: WorkflowNoteProps) {
  const t = useT();
  const id = useId();
  return <Section icon={Icons.ai} title={t("studio.ai.title")}>
    <Field label={t("studio.ai.note")} htmlFor={`${id}-note`}>
      <Textarea id={`${id}-note`} rows={3} maxLength={WORKFLOW_NOTE_MAX} disabled={busy} value={note}
        placeholder={t("studio.ai.notePlaceholder")} onChange={(e) => onNoteChange(e.target.value)} />
      <span className="self-end text-xs text-muted tabular-nums">{t("studio.ai.noteCount", { count: note.length, max: WORKFLOW_NOTE_MAX })}</span>
    </Field>
    {children}
  </Section>;
}
