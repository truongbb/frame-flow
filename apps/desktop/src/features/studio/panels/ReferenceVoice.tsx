import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { TRANSCRIPT_MAX, transcriptFromFile } from "@/features/sources/transcript-file";
import { useT } from "@/i18n";
import type { LocalizationSettings, Preset } from "@/lib/api/types";
import { useMediaUrl } from "@/lib/media-url";
import type { PendingReference } from "../studio-store";

const SELECT = "h-7 w-full rounded-md border border-border-strong bg-surface px-2 text-sm text-text-body disabled:opacity-50";

export interface ReferenceVoiceProps {
  projectId: string;
  voice: LocalizationSettings["voice"] | null;
  /** The voice is cloned on this machine, so it needs a reference clip. */
  cloneVoice: boolean;
  /** The clip and transcript waiting to be saved. */
  pending: PendingReference;
  onPending(patch: Partial<PendingReference>): void;
  /** Library voices (presets with a sample); null while they load or when they cannot be read. */
  library: Preset[] | null;
  selectedLibraryId: string | null;
  libraryBusy: boolean;
  onSelectLibrary(presetId: string): void;
  /** Remove is off until the studio has no unsaved changes; `removeHint` says so. */
  canRemove: boolean;
  removeHint: string | null;
  onRemove(): void;
  /** Only in AI auto, which has no Save step for the clip. */
  onSaveNow?: () => void;
  canSaveNow: boolean;
  error: string | null;
}

/** The clip a cloned voice copies: the saved one, a new one from a file or the voice library, and what it says (VideoSetupPage.tsx:296-386). */
export function ReferenceVoice(p: ReferenceVoiceProps) {
  const t = useT();
  const id = useId();
  const { voice, cloneVoice, pending } = p;
  const hasReference = !!voice?.reference_artifact_id;
  const referenceUrl = useMediaUrl(p.projectId, voice?.reference_artifact_id ?? null);
  const hasText = pending.transcript.trim() !== "";
  const fileInput = useRef<HTMLInputElement>(null);
  // A saved or discarded clip leaves the file input too, which would otherwise keep showing its name.
  useEffect(() => { if (!pending.file && fileInput.current) fileInput.current.value = ""; }, [pending.file]);
  const name = pending.file?.name ?? "";
  return <>
    {cloneVoice && !hasReference && <p className="text-sm text-danger">{t("studio.audio.referenceRequired")}</p>}
    {cloneVoice && <p className="text-sm text-muted">{t("studio.audio.referenceShared")}</p>}
    <Field label={t("studio.audio.library")} htmlFor={`${id}-library`}>
      <select id={`${id}-library`} className={SELECT} value={p.selectedLibraryId ?? ""} disabled={p.libraryBusy || !p.library}
        onChange={(e) => { if (e.target.value) p.onSelectLibrary(e.target.value); }}>
        <option value="">{t("studio.audio.libraryPlaceholder")}</option>
        {p.library?.filter((preset) => preset.voice?.reference_asset_id).map((preset) => <option key={preset.id} value={preset.id}>{preset.name}</option>)}
      </select>
    </Field>
    {hasReference ? <div className="flex flex-col items-start gap-2">
      {referenceUrl && <audio controls src={referenceUrl} aria-label={t("studio.audio.playReference")} className="w-full" />}
      <p className="text-sm text-text-body wrap-anywhere">{`“${voice?.reference_text ?? ""}”`}</p>
      <Button type="button" variant="destructive" size="sm" disabled={!p.canRemove} onClick={p.onRemove}>
        <Icons.delete aria-hidden="true" />{t("studio.audio.removeReference")}
      </Button>
      {p.removeHint && <p className="text-sm text-muted">{p.removeHint}</p>}
    </div> : <p className={cloneVoice ? "rounded-md border border-warn-border bg-warn-bg px-3 py-2 text-sm text-text-body" : "text-sm text-muted"}>
      {cloneVoice ? t("studio.audio.cloneHelp") : t("studio.audio.noReference")}
    </p>}
    <Field label={hasReference ? t("studio.audio.replaceClip") : t("studio.audio.clip")} htmlFor={`${id}-clip`}>
      <Input ref={fileInput} id={`${id}-clip`} type="file" accept="audio/*" disabled={p.libraryBusy}
        onChange={(e) => p.onPending({ file: e.target.files?.[0] ?? null })} />
    </Field>
    {pending.file && <ReferenceAudio file={pending.file} />}
    {(pending.file || !hasReference) && <TranscriptField value={pending.transcript} disabled={p.libraryBusy} onChange={(transcript) => p.onPending({ transcript })} />}
    {pending.file && hasText && <p className="text-sm text-muted">{t("studio.audio.clipChecks")}</p>}
    {pending.file && <p className={hasText ? "text-sm text-muted wrap-anywhere" : "text-sm text-danger wrap-anywhere"}>
      {t(!hasText ? "studio.audio.clipNeedsText" : p.onSaveNow ? "studio.audio.clipSaveNow" : "studio.audio.clipOnSave", { name })}
    </p>}
    {p.onSaveNow && pending.file && hasText && <Button type="button" variant="outline" size="sm" className="self-start" disabled={!p.canSaveNow} onClick={p.onSaveNow}>
      <Icons.save aria-hidden="true" />{t("studio.audio.saveReference")}
    </Button>}
    {p.error && <p role="alert" className="text-sm text-danger wrap-anywhere">{p.error}</p>}
  </>;
}

/** Plays the clip that is waiting to be saved. */
function ReferenceAudio({ file }: { file: File }) {
  const t = useT();
  const ref = useRef<HTMLAudioElement>(null);
  useEffect(() => {
    const audio = ref.current;
    const url = URL.createObjectURL(file);
    if (audio) audio.src = url;
    return () => { if (audio) audio.removeAttribute("src"); URL.revokeObjectURL(url); };
  }, [file]);
  return <audio ref={ref} controls aria-label={t("studio.audio.playNewReference")} className="w-full" />;
}

/** What the reference clip says: typed, pasted, or loaded from a .txt / .srt / .vtt file. */
function TranscriptField({ value, disabled, onChange }: { value: string; disabled: boolean; onChange(text: string): void }) {
  const t = useT();
  const id = useId();
  const fileInput = useRef<HTMLInputElement>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const load = async (file: File) => {
    setFileError(null);
    try {
      const text = await transcriptFromFile(file);
      if (text) onChange(text); else setFileError(t("studio.audio.transcriptEmpty", { name: file.name }));
    } catch {
      setFileError(t("studio.audio.transcriptUnreadable", { name: file.name }));
    }
  };
  return <div className="flex flex-col gap-1.5">
    <label htmlFor={id} className="text-sm font-medium text-text-strong">{t("studio.audio.transcript")}</label>
    <Textarea id={id} aria-describedby={`${id}-count`} rows={5} maxLength={TRANSCRIPT_MAX} disabled={disabled} value={value}
      placeholder={t("studio.audio.transcriptPlaceholder")} onChange={(e) => onChange(e.target.value)} />
    <div className="flex flex-col gap-1 text-sm text-muted">
      <span>{t("studio.audio.transcriptHelp")}</span>
      <span id={`${id}-count`} className="tabular-nums">{t("studio.audio.transcriptCount", { count: value.length, max: TRANSCRIPT_MAX })}</span>
    </div>
    <Button type="button" variant="outline" size="sm" className="self-start" disabled={disabled} onClick={() => fileInput.current?.click()}>
      <Icons.file aria-hidden="true" />{t("studio.audio.transcriptLoad")}
    </Button>
    <input ref={fileInput} type="file" className="hidden" aria-label={t("studio.audio.transcriptFile")} accept=".txt,.srt,.vtt,text/plain" disabled={disabled}
      onChange={(e) => { const file = e.target.files?.[0]; if (file) void load(file); e.target.value = ""; }} />
    {fileError && <p role="alert" className="text-sm text-danger">{fileError}</p>}
  </div>;
}
