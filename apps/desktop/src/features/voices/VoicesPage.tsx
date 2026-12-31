import { useId, useState, type FormEvent, type MouseEvent } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { EmptyState } from "@/components/app/EmptyState";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { LoadingState } from "@/components/app/LoadingState";
import { PageHeader } from "@/components/app/PageHeader";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useLocale, useT } from "@/i18n";
import { formatDurationMs } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { toApiError, useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { transcriptFromFile } from "@/features/sources/transcript-file";
import { createVoice, deleteVoice, listVoices, updateVoice, type Voice } from "./api";
import { useVoiceUrl } from "./use-voice-url";
import { VOICE_TRANSCRIPT_MAX, voiceErrorMessage } from "./voice-form";

/** The engine's limit for a voice name is 1–120 characters (the transcript limit is `VOICE_TRANSCRIPT_MAX`). */
const NAME_MAX = 120;
/** A native file input styled as an outline button (same look as the preset editor's). */
const FILE_INPUT_CLASS = "block w-full min-w-0 text-sm text-muted file:mr-3 file:h-7 file:cursor-pointer file:rounded-md file:border file:border-border-strong file:bg-surface file:px-2.5 file:text-sm file:font-medium file:text-text hover:file:bg-accent-tint disabled:cursor-not-allowed disabled:opacity-50";

type FormTarget = { mode: "upload" } | { mode: "edit"; voice: Voice };

export function VoicesPage() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listVoices(api), [api, generation]);
  const voices = res.data ?? [];
  const [form, setForm] = useState<FormTarget | null>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Voice | null>(null);
  const [deletePending, setDeletePending] = useState(false);
  const [deleteError, setDeleteError] = useState<ReturnType<typeof toApiError> | null>(null);

  const uploadButton = <Button size="lg" onClick={() => setForm({ mode: "upload" })}><Icons.upload aria-hidden="true" />{t("voices.upload")}</Button>;

  async function remove(voice: Voice) {
    setDeletePending(true); setDeleteError(null);
    try {
      await deleteVoice(api, voice.id);
      notify(t("voices.deletedToast", { name: voice.name }));
      if (playingId === voice.id) setPlayingId(null);
      setDeleting(null);
      await res.reload();
    } catch (e) { setDeleteError(toApiError(e)); setDeleting(null); }
    finally { setDeletePending(false); }
  }

  return <div className="flex flex-col gap-6">
    <PageHeader title={t("voices.title")} description={t("voices.description")} actions={uploadButton} />
    {res.loading && voices.length === 0 && !res.error && <LoadingState label={t("voices.loading")} />}
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <ErrorBanner error={deleteError} onDismiss={() => setDeleteError(null)} />
    {!res.loading && voices.length === 0 && !res.error && <EmptyState icon={Icons.audio} title={t("voices.emptyTitle")} description={t("voices.emptyDescription")} action={uploadButton} />}
    {voices.length > 0 && <ul aria-label={t("voices.title")} className="grid gap-3 lg:grid-cols-2">
      {voices.map((v) => <VoiceCard key={v.id} voice={v} playing={playingId === v.id}
        onTogglePlay={() => setPlayingId(playingId === v.id ? null : v.id)} onEnded={() => setPlayingId((id) => (id === v.id ? null : id))}
        onEdit={() => setForm({ mode: "edit", voice: v })} onDelete={() => setDeleting(v)} />)}
    </ul>}
    {form && <VoiceFormDialog key={form.mode === "edit" ? form.voice.id : "new"} target={form} onClose={() => setForm(null)}
      onSaved={(name, mode) => { notify(t(mode === "upload" ? "voices.uploadedToast" : "voices.savedToast", { name })); setForm(null); void res.reload(); }} />}
    <ConfirmDialog open={deleting !== null} title={t("voices.deleteTitle")}
      message={deleting ? (deleting.used_by.length > 0
        ? t("voices.deleteUsedMessage", { presets: deleting.used_by.join(", ") })
        : t("voices.deleteMessage", { name: deleting.name })) : ""}
      confirmLabel={t("voices.deleteTitle")} pending={deletePending}
      onCancel={() => setDeleting(null)} onConfirm={() => deleting && void remove(deleting)} />
  </div>;
}

/** A click on the card's background opens it, like a preset card; its own controls keep their action. */
function openOnBackground(open: () => void) {
  return (e: MouseEvent<HTMLElement>) => {
    const target = e.target as HTMLElement;
    if (!e.currentTarget.contains(target) || target.closest("a, button, input, audio, video, [role=dialog]")) return;
    open();
  };
}

function VoiceCard({ voice, playing, onTogglePlay, onEnded, onEdit, onDelete }: {
  voice: Voice; playing: boolean; onTogglePlay(): void; onEnded(): void; onEdit(): void; onDelete(): void;
}) {
  const t = useT();
  const { locale } = useLocale();
  return <li className="flex cursor-pointer flex-col gap-3 rounded-lg border border-border bg-surface p-4 transition-colors hover:border-accent-border-strong" onClick={openOnBackground(onEdit)}>
    <div className="flex min-w-0 items-start gap-3">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-accent-tint text-accent-strong"><Icons.audio aria-hidden="true" className="size-4" /></span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h2 className="min-w-0 truncate text-md font-semibold text-text-strong">{voice.name}</h2>
          {voice.needs_replacement && <StatusBadge tone="danger" icon={Icons.warning}>{t("voices.needsReplacement")}</StatusBadge>}
        </div>
        <p className="text-sm text-muted">
          <span className="inline-flex items-center gap-1"><Icons.duration aria-hidden="true" className="size-3.5" /><span className="sr-only">{t("voices.duration")}: </span>
            {voice.duration_ms === null ? t("voices.noDuration") : formatDurationMs(voice.duration_ms, locale)}</span>
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <IconButton icon={playing ? Icons.pause : Icons.start} label={t("voices.play", { name: voice.name })} pressed={playing} onClick={onTogglePlay} />
        <IconButton icon={Icons.edit} label={t("voices.edit", { name: voice.name })} onClick={onEdit} />
        <IconButton icon={Icons.delete} variant="destructive" label={t("voices.delete", { name: voice.name })} onClick={onDelete} />
      </div>
    </div>
    <p className="max-h-24 overflow-y-auto text-base whitespace-pre-wrap text-text wrap-anywhere">{voice.transcript}</p>
    <p className="text-sm text-muted">{voice.used_by.length > 0 ? t("voices.usedBy", { presets: voice.used_by.join(", ") }) : t("voices.unused")}</p>
    {voice.needs_replacement && <p className="text-sm text-danger">{t("voices.needsReplacementHint")}</p>}
    {playing && <VoicePlayer voice={voice} onEnded={onEnded} />}
  </li>;
}

function VoicePlayer({ voice, onEnded }: { voice: Voice; onEnded(): void }) {
  const t = useT();
  const url = useVoiceUrl(voice.id);
  const [failed, setFailed] = useState(false);
  if (url === "failed" || failed) return <p role="alert" className="text-sm text-danger">{t("voices.playbackError")}</p>;
  if (!url) return null;
  return <audio key={url} className="w-full" controls autoPlay preload="metadata" src={url} aria-label={t("voices.playback", { name: voice.name })} onEnded={onEnded} onError={() => setFailed(true)} />;
}

/** The upload form (file, name, transcript) and, for an existing voice, the rename/transcript form. */
function VoiceFormDialog({ target, onClose, onSaved }: { target: FormTarget; onClose(): void; onSaved(name: string, mode: FormTarget["mode"]): void }) {
  const t = useT();
  const api = useApi();
  const id = useId();
  const editing = target.mode === "edit" ? target.voice : null;
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState(editing?.name ?? "");
  const [transcript, setTranscript] = useState(editing?.transcript ?? "");
  const [errors, setErrors] = useState<{ name?: string; transcript?: string; file?: string; form?: string }>({});
  const [busy, setBusy] = useState(false);

  function pickFile(next: File | null) {
    setFile(next);
    setErrors((e) => ({ ...e, file: undefined, form: undefined }));
    // A fresh upload starts from the file's name; the user can still change it.
    if (next && name.trim() === "") setName(next.name.replace(/\.[^./\\]+$/, "").slice(0, NAME_MAX));
  }
  async function loadTranscript(source: File | undefined) {
    if (!source) return;
    try {
      const text = await transcriptFromFile(source);
      // Keep the whole text so it can be trimmed by hand; saving is blocked until it fits.
      setTranscript(text);
      setErrors((e) => ({ ...e, transcript: text.length > VOICE_TRANSCRIPT_MAX ? t("voices.validation.txtTooLong", { max: VOICE_TRANSCRIPT_MAX }) : undefined }));
    } catch { setErrors((e) => ({ ...e, transcript: t("voices.validation.txtRead") })); }
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const trimmedName = name.trim();
    const trimmedText = transcript.trim();
    const next: typeof errors = {};
    if (!trimmedName || trimmedName.length > NAME_MAX) next.name = t("voices.validation.name", { max: NAME_MAX });
    if (!trimmedText || trimmedText.length > VOICE_TRANSCRIPT_MAX) next.transcript = t("voices.validation.transcript", { max: VOICE_TRANSCRIPT_MAX });
    if (!editing && !file) next.file = t("voices.validation.file");
    setErrors(next);
    if (Object.keys(next).length > 0) return;
    setBusy(true);
    try {
      const saved = editing
        ? await updateVoice(api, editing.id, { name: trimmedName, transcript: trimmedText })
        : await createVoice(api, { file: file!, name: trimmedName, transcript: trimmedText });
      onSaved(saved.name, target.mode);
    } catch (e) {
      setErrors({ form: voiceErrorMessage(e) });
      setBusy(false);
    }
  }
  const nameId = `${id}-name`, textId = `${id}-text`, fileId = `${id}-file`;
  return <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <DialogContent onInteractOutside={(e) => e.preventDefault()}>
      <DialogHeader>
        <DialogTitle>{t(editing ? "voices.form.editTitle" : "voices.form.uploadTitle")}</DialogTitle>
        {!editing && <DialogDescription>{t("voices.form.uploadDescription")}</DialogDescription>}
      </DialogHeader>
      <form className="flex flex-col gap-4" onSubmit={(e) => void submit(e)} noValidate>
        {!editing && <Field label={t("voices.form.audio")} htmlFor={fileId} help={t("voices.form.audioHelp")} error={errors.file}>
          <input id={fileId} type="file" accept="audio/*,.wav,.mp3,.flac,.m4a,.ogg" className={FILE_INPUT_CLASS} disabled={busy} aria-describedby={`${fileId}-help`}
            onChange={(e) => { pickFile(e.target.files?.[0] ?? null); e.target.value = ""; }} />
          {file && <p className="truncate text-sm text-muted">{file.name}</p>}
        </Field>}
        <Field label={t("voices.form.name")} htmlFor={nameId} error={errors.name}>
          <Input id={nameId} maxLength={NAME_MAX} value={name} disabled={busy} aria-invalid={errors.name ? true : undefined} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label={t("voices.form.transcript")} htmlFor={textId} help={t("voices.form.transcriptHelp")} error={errors.transcript}>
          <Textarea id={textId} maxLength={VOICE_TRANSCRIPT_MAX} value={transcript} disabled={busy} aria-describedby={`${textId}-help ${id}-count`}
            aria-invalid={errors.transcript ? true : undefined} onChange={(e) => setTranscript(e.target.value)} />
          <div className="flex items-center justify-between gap-2">
            <p id={`${id}-count`} className="text-sm text-muted tabular-nums">{t("voices.form.count", { count: transcript.length, max: VOICE_TRANSCRIPT_MAX })}</p>
            <Button asChild variant="outline" size="sm" className="cursor-pointer has-focus-visible:ring-2 has-focus-visible:ring-accent/40">
              <label>{t("voices.form.loadTxt")}
                <input type="file" accept=".txt,.srt,.vtt,text/plain" className="sr-only" aria-label={t("voices.form.loadTxtLabel")} disabled={busy}
                  onChange={(e) => { void loadTranscript(e.target.files?.[0]); e.target.value = ""; }} />
              </label>
            </Button>
          </div>
        </Field>
        {errors.form && <p role="alert" className="text-sm text-danger">{errors.form}</p>}
        <DialogFooter>
          <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={busy} aria-busy={busy || undefined}>
            {busy ? t(editing ? "voices.form.saving" : "voices.form.uploading") : t(editing ? "common.save" : "voices.form.upload")}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  </Dialog>;
}
