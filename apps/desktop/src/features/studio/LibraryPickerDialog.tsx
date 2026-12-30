import { useId, useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/app/Field";
import { listWatermarkItems } from "@/features/watermark-library/api";
import { listStyleItems } from "@/features/subtitle-style-library/api";
import { useStudioContext } from "./StudioContext";

export interface LibraryPickerDialogProps {
  kind: "watermark" | "style";
  onClose(): void;
  /** Resolves when the choice was applied; a rejection is shown in the dialog and keeps it open. */
  onPick(id: string): Promise<void>;
}

/** Lists the library's watermarks or subtitle styles; choosing one runs `onPick`. */
export function LibraryPickerDialog({ kind, onClose, onPick }: LibraryPickerDialogProps) {
  const t = useT();
  const { api } = useStudioContext();
  const items = useResource<{ id: string; name: string }[]>(() => (kind === "watermark" ? listWatermarkItems(api) : listStyleItems(api)), [api, kind]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const pick = async (id: string) => {
    if (pending) return;
    setPending(true); setError(null);
    try { await onPick(id); onClose(); } catch (e) { setError(toApiError(e)); setPending(false); }
  };
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(kind === "watermark" ? "studioLibrary.pickWatermarkTitle" : "studioLibrary.pickStyleTitle")}</DialogTitle>
          <DialogDescription>{t("studioLibrary.pickHelp")}</DialogDescription>
        </DialogHeader>
        <ErrorBanner error={items.error} onRetry={() => void items.reload()} />
        <ErrorBanner error={error} />
        {items.loading && <p className="text-sm text-muted">{t("studioLibrary.pickLoading")}</p>}
        {!items.loading && items.data && !items.data.length && <p className="text-sm text-muted">{t("studioLibrary.pickEmpty")}</p>}
        <ul className="flex max-h-72 flex-col gap-1 overflow-auto">
          {items.data?.map((item) => <li key={item.id} className="flex items-center justify-between gap-2 rounded border border-border px-2 py-1 text-sm">
            <span className="truncate">{item.name}</span>
            <Button type="button" size="sm" disabled={pending} aria-label={`${t("studioLibrary.pick")} ${item.name}`} onClick={() => void pick(item.id)}>{t("studioLibrary.pick")}</Button>
          </li>)}
        </ul>
        <DialogFooter>
          <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export interface LibraryNameDialogProps {
  kind: "watermark" | "style";
  onClose(): void;
  /** Saves under the trimmed name; a rejection is shown in the dialog and keeps it open. */
  onSave(name: string): Promise<void>;
}

/** Asks for the name a watermark or style is saved under in the library. */
export function LibraryNameDialog({ kind, onClose, onSave }: LibraryNameDialogProps) {
  const t = useT();
  const id = useId();
  const [name, setName] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const save = async () => {
    if (pending || !name.trim()) return;
    setPending(true); setError(null);
    try { await onSave(name.trim()); onClose(); } catch (e) { setError(toApiError(e)); setPending(false); }
  };
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !pending) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(kind === "watermark" ? "studioLibrary.nameWatermarkTitle" : "studioLibrary.nameStyleTitle")}</DialogTitle>
          <DialogDescription>{t("studioLibrary.saveToLibrary")}</DialogDescription>
        </DialogHeader>
        <form className="contents" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <ErrorBanner error={error} />
          <Field label={t("studioLibrary.nameLabel")} htmlFor={id}>
            <Input id={id} maxLength={120} disabled={pending} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={pending} onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={pending || !name.trim()}>{t("studioLibrary.save")}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
