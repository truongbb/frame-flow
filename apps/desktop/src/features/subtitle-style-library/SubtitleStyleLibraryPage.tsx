import { useId, useState, type FormEvent, type MouseEvent } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { EmptyState } from "@/components/app/EmptyState";
import { Field } from "@/components/app/Field";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { LoadingState } from "@/components/app/LoadingState";
import { PageHeader } from "@/components/app/PageHeader";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SubtitleStyleFields } from "@/features/studio/panels/SubtitleStyleFields";
import { LibraryAlert } from "@/features/watermark-library/LibraryAlert";
import { useBlobUrl, useFileUrl } from "@/features/watermark-library/use-library-blob";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { isRevisionConflict } from "@/lib/api/errors";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { createStyleItem, deleteStyleItem, fetchStyleFont, listStyleItems, updateStyleItem, type SubtitleStyleLibraryItem } from "./api";
import {
  copyName, createPayload, EMPTY_STYLE_FORM, formFromItem, libraryErrorText, NAME_MAX, updatePayload, type StyleForm,
} from "./style-form";
import { SubtitleSample } from "./SubtitleSample";

/** A native file input styled as an outline button (same look as the preset editor's). */
const FILE_INPUT_CLASS = "block w-full min-w-0 text-sm text-muted file:mr-3 file:h-7 file:cursor-pointer file:rounded-md file:border file:border-border-strong file:bg-surface file:px-2.5 file:text-sm file:font-medium file:text-text hover:file:bg-accent-tint disabled:cursor-not-allowed disabled:opacity-50";

type EditorTarget = { mode: "create" } | { mode: "edit"; item: SubtitleStyleLibraryItem };

function useStyleFont(item: SubtitleStyleLibraryItem | null, skip = false): string | undefined {
  const api = useApi();
  return useBlobUrl(item?.font_sha256 && !skip ? `${item.id}:font:${item.font_sha256}` : null, () => fetchStyleFont(api, item!.id));
}

export function SubtitleStyleLibraryPage() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listStyleItems(api), [api, generation]);
  const items = res.data ?? [];
  const [editor, setEditor] = useState<EditorTarget | null>(null);
  const [deleting, setDeleting] = useState<SubtitleStyleLibraryItem | null>(null);
  const [pending, setPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const createButton = <Button size="lg" onClick={() => setEditor({ mode: "create" })}><Icons.add aria-hidden="true" />{t("subtitleStyleLibrary.create")}</Button>;

  async function remove(item: SubtitleStyleLibraryItem) {
    setPending(true); setActionError(null);
    try {
      await deleteStyleItem(api, item.id);
      notify(t("subtitleStyleLibrary.deletedToast", { name: item.name }));
      setDeleting(null);
      await res.reload();
    } catch (e) {
      // A used style is blocked by the engine (LIBRARY_ITEM_IN_USE); the text names the presets that use it.
      setActionError(libraryErrorText(t, e));
      setDeleting(null);
    } finally { setPending(false); }
  }

  async function duplicate(item: SubtitleStyleLibraryItem) {
    setActionError(null);
    try {
      const font = item.font_sha256 ? await fetchStyleFont(api, item.id) : null;
      const type = font ? `${font.type}`.toLowerCase() : "";
      const file = font ? new File([font], type.includes("otf") || type.includes("opentype") ? "font.otf" : "font.ttf", { type: font.type }) : null;
      const copy = await createStyleItem(api, { ...createPayload(formFromItem(item)), name: copyName(item.name, items.map((i) => i.name)) }, file);
      notify(t("subtitleStyleLibrary.duplicatedToast", { name: copy.name }));
      await res.reload();
    } catch (e) { setActionError(libraryErrorText(t, e)); }
  }

  return <div className="flex flex-col gap-6">
    <PageHeader title={t("subtitleStyleLibrary.title")} description={t("subtitleStyleLibrary.description")} actions={createButton} />
    {res.loading && items.length === 0 && !res.error && <LoadingState label={t("subtitleStyleLibrary.loading")} />}
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <LibraryAlert message={actionError} onDismiss={() => setActionError(null)} />
    {!res.loading && items.length === 0 && !res.error && <EmptyState icon={Icons.textStyle} title={t("subtitleStyleLibrary.emptyTitle")}
      description={t("subtitleStyleLibrary.emptyDescription")} action={createButton} />}
    {items.length > 0 && <ul aria-label={t("subtitleStyleLibrary.title")} className="grid gap-3 lg:grid-cols-2">
      {items.map((item) => <StyleCard key={item.id} item={item}
        onEdit={() => setEditor({ mode: "edit", item })} onDuplicate={() => void duplicate(item)} onDelete={() => setDeleting(item)} />)}
    </ul>}
    {editor && <StyleEditor key={editor.mode === "edit" ? editor.item.id : "new"} target={editor} onClose={() => setEditor(null)}
      onSaved={(name, mode) => { notify(t(mode === "create" ? "subtitleStyleLibrary.createdToast" : "subtitleStyleLibrary.savedToast", { name })); setEditor(null); void res.reload(); }}
      onConflict={() => { notify(t("subtitleStyleLibrary.conflictToast"), "error"); setEditor(null); void res.reload(); }} />}
    <ConfirmDialog open={deleting !== null} title={t("subtitleStyleLibrary.deleteTitle")}
      message={deleting ? t(deleting.used_by.length > 0 ? "subtitleStyleLibrary.deleteUsedMessage" : "subtitleStyleLibrary.deleteMessage",
        { name: deleting.name, presets: deleting.used_by.join(", ") }) : ""}
      confirmLabel={t("subtitleStyleLibrary.deleteTitle")} pending={pending}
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

function StyleCard({ item, onEdit, onDuplicate, onDelete }: { item: SubtitleStyleLibraryItem; onEdit(): void; onDuplicate(): void; onDelete(): void }) {
  const t = useT();
  const fontSrc = useStyleFont(item);
  return <li className="flex cursor-pointer flex-col gap-3 rounded-lg border border-border bg-surface p-4 transition-colors hover:border-accent-border-strong" onClick={openOnBackground(onEdit)}>
    <div className="flex min-w-0 items-start gap-3">
      <div className="w-36 shrink-0">
        <SubtitleSample value={item.style} frame="landscape" fontSrc={fontSrc} text={t("subtitleStyleLibrary.sampleLine")}
          label={t("subtitleStyleLibrary.cardPreview", { name: item.name })} />
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h2 className="min-w-0 truncate text-md font-semibold text-text-strong">{item.name}</h2>
        <p className="text-sm text-muted">{t("subtitleStyleLibrary.summary", { font: item.font_sha256 ? t("subtitleStyleLibrary.ownFont") : item.style.font_family, size: item.style.font_size_px })}</p>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <IconButton icon={Icons.edit} label={t("subtitleStyleLibrary.edit", { name: item.name })} onClick={onEdit} />
        <IconButton icon={Icons.copy} label={t("subtitleStyleLibrary.duplicate", { name: item.name })} onClick={onDuplicate} />
        <IconButton icon={Icons.delete} variant="destructive" label={t("subtitleStyleLibrary.delete", { name: item.name })} onClick={onDelete} />
      </div>
    </div>
    <p className="text-sm text-muted">{item.used_by.length > 0 ? t("subtitleStyleLibrary.usedBy", { presets: item.used_by.join(", ") }) : t("subtitleStyleLibrary.unused")}</p>
  </li>;
}

/** Create or edit one library style: name, optional font file, the shared style fields and a sample line on both frames. */
function StyleEditor({ target, onClose, onSaved, onConflict }: {
  target: EditorTarget; onClose(): void; onSaved(name: string, mode: EditorTarget["mode"]): void; onConflict(): void;
}) {
  const t = useT();
  const api = useApi();
  const id = useId();
  const editing = target.mode === "edit" ? target.item : null;
  const [form, setForm] = useState<StyleForm>(() => (editing ? formFromItem(editing) : EMPTY_STYLE_FORM));
  const [fontFile, setFontFile] = useState<File | null>(null);
  const [clearFont, setClearFont] = useState(false);
  const [nameError, setNameError] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pickedFont = useFileUrl(fontFile);
  const storedFont = useStyleFont(editing, clearFont);
  const fontSrc = pickedFont ?? storedFont;
  const hasStoredFont = !!editing?.font_sha256 && !clearFont && fontFile === null;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const name = form.name.trim();
    const invalid = !name || name.length > NAME_MAX;
    setNameError(invalid);
    if (invalid) return;
    setBusy(true); setFormError(null);
    try {
      const saved = editing
        ? await updateStyleItem(api, editing.id, updatePayload(form, editing.revision, fontFile === null && clearFont), fontFile)
        : await createStyleItem(api, createPayload(form), fontFile);
      onSaved(saved.name, target.mode);
    } catch (e) {
      if (isRevisionConflict(e)) { onConflict(); return; }
      setFormError(libraryErrorText(t, e));
      setBusy(false);
    }
  }
  const nameId = `${id}-name`, fontId = `${id}-font`;
  const sample = t("subtitleStyleLibrary.sampleLine");
  return <Dialog open onOpenChange={(next) => { if (!next && !busy) onClose(); }}>
    <DialogContent className="max-w-4xl overflow-y-auto max-h-dialog" onInteractOutside={(e) => e.preventDefault()}>
      <DialogHeader>
        <DialogTitle>{t(editing ? "subtitleStyleLibrary.form.editTitle" : "subtitleStyleLibrary.form.createTitle")}</DialogTitle>
        <DialogDescription>{t("subtitleStyleLibrary.form.description")}</DialogDescription>
      </DialogHeader>
      <form className="grid gap-6 md:grid-cols-3" onSubmit={(e) => void submit(e)} noValidate>
        <div className="flex min-w-0 flex-col gap-4 md:col-span-2">
          <Field label={t("subtitleStyleLibrary.form.name")} htmlFor={nameId} error={nameError ? t("subtitleStyleLibrary.validation.name", { max: NAME_MAX }) : undefined}>
            <Input id={nameId} maxLength={NAME_MAX} value={form.name} disabled={busy} aria-invalid={nameError ? true : undefined}
              onChange={(e) => { setForm((f) => ({ ...f, name: e.target.value })); setFormError(null); }} />
          </Field>
          <Field label={t("subtitleStyleLibrary.form.font")} htmlFor={fontId} help={t("subtitleStyleLibrary.form.fontHelp")}>
            <input id={fontId} type="file" accept=".ttf,.otf,font/ttf,font/otf" className={FILE_INPUT_CLASS} disabled={busy} aria-describedby={`${fontId}-help`}
              onChange={(e) => { setFontFile(e.target.files?.[0] ?? null); setClearFont(false); e.target.value = ""; }} />
            {fontFile && <p className="truncate text-sm text-muted">{fontFile.name}</p>}
            {hasStoredFont && <div className="flex items-center justify-between gap-2 text-sm text-muted">
              <span>{t("subtitleStyleLibrary.form.fontKept")}</span>
              <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setClearFont(true)}>{t("subtitleStyleLibrary.form.fontClear")}</Button>
            </div>}
            {clearFont && <p className="text-sm text-muted">{t("subtitleStyleLibrary.form.fontCleared")}</p>}
          </Field>
          <SubtitleStyleFields value={form.style} customFont={fontSrc !== undefined || fontFile !== null}
            onChange={(patch) => { setForm((f) => ({ ...f, style: { ...f.style, ...patch } })); setFormError(null); }} />
        </div>
        <div className="flex min-w-0 flex-col gap-3">
          <h3 className="text-sm font-medium text-text-strong">{t("subtitleStyleLibrary.form.previews")}</h3>
          <div className="flex items-end gap-3 md:flex-col md:items-stretch">
            <figure className="flex w-1/3 flex-col gap-1 md:mx-auto md:w-1/2">
              <SubtitleSample value={form.style} frame="portrait" fontSrc={fontSrc} text={sample} label={t("subtitleStyleLibrary.form.previewPortrait")} />
              <figcaption className="text-center text-xs text-muted">{t("subtitleStyleLibrary.form.previewPortrait")} · 1080 × 1920</figcaption>
            </figure>
            <figure className="flex min-w-0 flex-1 flex-col gap-1">
              <SubtitleSample value={form.style} frame="landscape" fontSrc={fontSrc} text={sample} label={t("subtitleStyleLibrary.form.previewLandscape")} />
              <figcaption className="text-center text-xs text-muted">{t("subtitleStyleLibrary.form.previewLandscape")} · 1920 × 1080</figcaption>
            </figure>
          </div>
          <p className="text-sm text-muted">{t("subtitleStyleLibrary.form.previewHelp")}</p>
        </div>
        <div className="flex flex-col gap-3 md:col-span-2">
          {formError && <p role="alert" className="text-sm text-danger">{formError}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={busy} aria-busy={busy || undefined}>{busy ? t("subtitleStyleLibrary.form.saving") : t("common.save")}</Button>
          </DialogFooter>
        </div>
      </form>
    </DialogContent>
  </Dialog>;
}
