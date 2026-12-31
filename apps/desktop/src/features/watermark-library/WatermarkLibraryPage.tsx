import { useState, type MouseEvent } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { LoadingState } from "@/components/app/LoadingState";
import { PageHeader } from "@/components/app/PageHeader";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { createWatermarkItem, deleteWatermarkItem, fetchWatermarkContent, listWatermarkItems, type WatermarkLibraryItem } from "./api";
import { LibraryAlert } from "./LibraryAlert";
import { useBlobUrl } from "./use-library-blob";
import { ANCHOR_LABELS, copyName, createPayload, formFromItem, libraryErrorText, previewWatermarkOfItem } from "./watermark-form";
import { WatermarkLibraryEditor, type EditorTarget } from "./WatermarkLibraryEditor";
import { WatermarkPreview } from "./WatermarkPreview";

/** The stored files of an item as blob: URLs (the content routes need the API token). */
function useItemSources(item: WatermarkLibraryItem): { imageSrc?: string; fontSrc?: string } {
  const api = useApi();
  const imageSrc = useBlobUrl(item.kind === "image" && item.image_sha256 ? `${item.id}:image:${item.image_sha256}` : null, () => fetchWatermarkContent(api, item.id, "image"));
  const fontSrc = useBlobUrl(item.kind === "text" && item.font_sha256 ? `${item.id}:font:${item.font_sha256}` : null, () => fetchWatermarkContent(api, item.id, "font"));
  return { imageSrc, fontSrc };
}

/** Extension for a copied file: the engine reads the type from the name, and the original's name is not kept. */
function copyFile(blob: Blob, part: "image" | "font"): File {
  const type = `${blob.type}`.toLowerCase();
  const ext = part === "image"
    ? type.includes("jpeg") || type.includes("jpg") ? "jpg" : type.includes("webp") ? "webp" : "png"
    : type.includes("otf") || type.includes("opentype") ? "otf" : "ttf";
  return new File([blob], `${part}.${ext}`, { type: blob.type });
}

export function WatermarkLibraryPage() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listWatermarkItems(api), [api, generation]);
  const items = res.data ?? [];
  const [editor, setEditor] = useState<EditorTarget | null>(null);
  const [deleting, setDeleting] = useState<WatermarkLibraryItem | null>(null);
  const [pending, setPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const createButton = <Button size="lg" onClick={() => setEditor({ mode: "create" })}><Icons.add aria-hidden="true" />{t("watermarkLibrary.create")}</Button>;

  async function remove(item: WatermarkLibraryItem) {
    setPending(true); setActionError(null);
    try {
      await deleteWatermarkItem(api, item.id);
      notify(t("watermarkLibrary.deletedToast", { name: item.name }));
      setDeleting(null);
      await res.reload();
    } catch (e) {
      // A used item is blocked by the engine (LIBRARY_ITEM_IN_USE); the text names the presets that use it.
      setActionError(libraryErrorText(t, e));
      setDeleting(null);
    } finally { setPending(false); }
  }

  async function duplicate(item: WatermarkLibraryItem) {
    setActionError(null);
    try {
      const [image, font] = await Promise.all([
        item.image_sha256 ? fetchWatermarkContent(api, item.id, "image") : null,
        item.font_sha256 ? fetchWatermarkContent(api, item.id, "font") : null,
      ]);
      const data = { ...createPayload(formFromItem(item)), name: copyName(item.name, items.map((i) => i.name)) };
      const copy = await createWatermarkItem(api, data, { image: image && copyFile(image, "image"), font: font && copyFile(font, "font") });
      notify(t("watermarkLibrary.duplicatedToast", { name: copy.name }));
      await res.reload();
    } catch (e) { setActionError(libraryErrorText(t, e)); }
  }

  return <div className="flex flex-col gap-6">
    <PageHeader title={t("watermarkLibrary.title")} description={t("watermarkLibrary.description")} actions={createButton} />
    {res.loading && items.length === 0 && !res.error && <LoadingState label={t("watermarkLibrary.loading")} />}
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <LibraryAlert message={actionError} onDismiss={() => setActionError(null)} />
    {!res.loading && items.length === 0 && !res.error && <EmptyState icon={Icons.watermark} title={t("watermarkLibrary.emptyTitle")}
      description={t("watermarkLibrary.emptyDescription")} action={createButton} />}
    {items.length > 0 && <ul aria-label={t("watermarkLibrary.title")} className="grid gap-3 lg:grid-cols-2">
      {items.map((item) => <WatermarkCard key={item.id} item={item}
        onEdit={() => setEditor({ mode: "edit", item })} onDuplicate={() => void duplicate(item)} onDelete={() => setDeleting(item)} />)}
    </ul>}
    {editor && <WatermarkLibraryEditor key={editor.mode === "edit" ? editor.item.id : "new"} target={editor} onClose={() => setEditor(null)}
      onSaved={(name, mode) => { notify(t(mode === "create" ? "watermarkLibrary.createdToast" : "watermarkLibrary.savedToast", { name })); setEditor(null); void res.reload(); }}
      onConflict={() => { notify(t("watermarkLibrary.conflictToast"), "error"); setEditor(null); void res.reload(); }} />}
    <ConfirmDialog open={deleting !== null} title={t("watermarkLibrary.deleteTitle")}
      message={deleting ? t(deleting.used_by.length > 0 ? "watermarkLibrary.deleteUsedMessage" : "watermarkLibrary.deleteMessage",
        { name: deleting.name, presets: deleting.used_by.join(", ") }) : ""}
      confirmLabel={t("watermarkLibrary.deleteTitle")} pending={pending}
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

function WatermarkCard({ item, onEdit, onDuplicate, onDelete }: { item: WatermarkLibraryItem; onEdit(): void; onDuplicate(): void; onDelete(): void }) {
  const t = useT();
  const sources = useItemSources(item);
  const placement = item.placement;
  return <li className="flex cursor-pointer flex-col gap-3 rounded-lg border border-border bg-surface p-4 transition-colors hover:border-accent-border-strong" onClick={openOnBackground(onEdit)}>
    <div className="flex min-w-0 items-start gap-3">
      <div className="w-36 shrink-0">
        <WatermarkPreview watermark={previewWatermarkOfItem(item, `card-${item.id}`)} frame="landscape" imageSrc={sources.imageSrc} fontSrc={sources.fontSrc}
          label={t("watermarkLibrary.cardPreview", { name: item.name })} />
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h2 className="min-w-0 truncate text-md font-semibold text-text-strong">{item.name}</h2>
          <StatusBadge tone="info">{t(item.kind === "text" ? "watermarkLibrary.kind.text" : "watermarkLibrary.kind.image")}</StatusBadge>
        </div>
        {item.kind === "text" && item.text && <p className="truncate text-base text-text">{item.text}</p>}
        <p className="text-sm text-muted">{placement.mode === "anchor"
          ? t("watermarkLibrary.placementAnchor", { anchor: t(ANCHOR_LABELS[placement.anchor]), x: placement.margin_x_pct, y: placement.margin_y_pct })
          : t("watermarkLibrary.placementFree")}</p>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <IconButton icon={Icons.edit} label={t("watermarkLibrary.edit", { name: item.name })} onClick={onEdit} />
        <IconButton icon={Icons.copy} label={t("watermarkLibrary.duplicate", { name: item.name })} onClick={onDuplicate} />
        <IconButton icon={Icons.delete} variant="destructive" label={t("watermarkLibrary.delete", { name: item.name })} onClick={onDelete} />
      </div>
    </div>
    <p className="text-sm text-muted">{item.used_by.length > 0 ? t("watermarkLibrary.usedBy", { presets: item.used_by.join(", ") }) : t("watermarkLibrary.unused")}</p>
  </li>;
}
