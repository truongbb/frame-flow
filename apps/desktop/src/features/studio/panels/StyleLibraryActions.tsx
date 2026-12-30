import { useState } from "react";
import { useT } from "@/i18n";
import type { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";
import { Button } from "@/components/ui/button";
import { LibraryNameDialog, LibraryPickerDialog } from "../LibraryPickerDialog";
import { useStudio, useStudioContext } from "../StudioContext";

/** Library actions for the subtitle style panel header (apply from / save to the library). */
export function StyleLibraryActions() {
  const t = useT();
  const { studio } = useStudioContext();
  const blocked = useStudio((s) => s.saving || s.busy || s.detail?.workflow_status === "ai_running");
  const [dialog, setDialog] = useState<"pick" | "save" | null>(null);
  const [kept, setKept] = useState<{ libraryId: string; n: number } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const apply = async (libraryId: string, overwriteAll: boolean) => {
    const result = await studio.getState().applyLibraryStyle(libraryId, { overwriteAll });
    setKept(result.kept > 0 ? { libraryId, n: result.kept } : null);
  };
  const overwrite = async () => {
    if (!kept) return;
    setError(null);
    try { await apply(kept.libraryId, true); } catch (e) { setError(toApiError(e)); }
  };
  return <div className="flex flex-col gap-2">
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" variant="outline" disabled={blocked} onClick={() => setDialog("pick")}>{t("studioLibrary.applyStyle")}</Button>
      <Button type="button" size="sm" variant="outline" disabled={blocked} onClick={() => setDialog("save")}>{t("studioLibrary.saveStyle")}</Button>
    </div>
    <ErrorBanner error={error} />
    {kept && <div role="status" className="flex items-center justify-between gap-2 rounded border border-border px-2 py-1 text-sm">
      <span>{t("studioLibrary.kept", { n: kept.n })}</span>
      <Button type="button" size="sm" variant="ghost" disabled={blocked} onClick={() => void overwrite()}>{t("studioLibrary.overwriteAll")}</Button>
    </div>}
    {dialog === "pick" && <LibraryPickerDialog kind="style" onClose={() => setDialog(null)} onPick={(id) => apply(id, false)} />}
    {dialog === "save" && <LibraryNameDialog kind="style" onClose={() => setDialog(null)} onSave={async (name) => {
      await studio.getState().saveStyleToLibrary(name);
      notify(t("studioLibrary.saved", { name }));
    }} />}
  </div>;
}
