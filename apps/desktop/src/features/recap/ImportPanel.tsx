import { useRef, useState } from "react";
import { useApi } from "@/lib/api/context";
import type { NativeBridge } from "@/app/providers";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import { useT } from "@/i18n";
import { importRecapItems, deleteRecapItem, understandRecapItem, cancelRecapJob, retryRecapJob } from "./api";
import type { RecapItem, RecapImportFailure } from "./types";
import type { RecapStore } from "./recap-store";
import { isDesktop } from "@/lib/sidecar";

export function ImportPanel({ store, native }: { store: RecapStore; native?: NativeBridge }) {
  const t = useT(); const api = useApi();
  const [input, setInput] = useState(""); const [filePaths, setFilePaths] = useState<string[]>([]); const [rights, setRights] = useState(false); const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const { projectId, recapId, items, itemState, setItemState, updateItem, appendItems, selectItem, selectedItemId, error, importErrors } = store();
  const importItems = async () => {
    setBusy(true); store.getState().clearError();
    try {
      const values = input.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
      const results = filePaths.length
        ? await Promise.all(filePaths.map((path) => importRecapItems(api, projectId, recapId, { path, rights_acknowledged: rights })))
        : [await importRecapItems(api, projectId, recapId, { urls: values.join("\n"), rights_acknowledged: rights })];
      const result = results.flat();
      const imported = result.filter((item): item is RecapItem => "id" in item);
      const failures = result.filter((item): item is RecapImportFailure => !("id" in item));
      appendItems(imported);
      if (failures.length) {
        store.getState().setImportErrors(failures);
      }
      if (imported.length) selectItem(imported[0].id);
      await store.getState().load(api);
      setInput(""); setFilePaths([]); if (fileInput.current) fileInput.current.value = "";
    } catch (error) { store.getState().setError(error); } finally { setBusy(false); }
  };
  const runUnderstanding = async (item: RecapItem) => {
    setItemState(item.id, { progress: 10, error: null });
    try { const job = await understandRecapItem(api, projectId, recapId, item.id); setItemState(item.id, { progress: 25, job }); updateItem(item.id, { status: "understanding" }); store.getState().watchJob(api, item.id, job); }
    catch (error) { setItemState(item.id, { error: { message: error instanceof Error ? error.message : String(error) } }); }
  };
  const runAction = async (item: RecapItem, action: "cancel" | "retry") => {
    const job = itemState[item.id]?.job; if (!job) return;
    try { const next = action === "cancel" ? await cancelRecapJob(api, projectId, recapId, job.id) : await retryRecapJob(api, projectId, recapId, job.id); setItemState(item.id, { job: next, error: null }); store.getState().watchJob(api, item.id, next); }
    catch (error) { setItemState(item.id, { error: { message: error instanceof Error ? error.message : String(error) } }); }
  };
  return <section className="flex flex-col gap-4" aria-labelledby="recap-import-title">
    <div><h2 id="recap-import-title" className="text-lg font-semibold text-text-strong">{t("recap.import.title")}</h2><p className="text-sm text-muted">{t("recap.import.help")}</p></div>
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface p-4">
      <label htmlFor="recap-import-input" className="text-sm font-medium text-text-strong">{t("recap.import.sources")}</label>
      <Input id="recap-import-input" value={input} onChange={(event) => { setInput(event.target.value); setFilePaths([]); if (fileInput.current) fileInput.current.value = ""; }} placeholder={t("recap.import.placeholder")} aria-label={t("recap.import.sources")} />
      <label className="flex items-center gap-2 text-sm text-muted"><Checkbox checked={rights} onCheckedChange={(value) => setRights(value === true)} />{t("recap.import.rights")}</label>
      <input ref={fileInput} id="recap-import-file" type="file" multiple accept="video/*,.mp4,.mkv,.mov,.webm" className="hidden" aria-label={t("recap.import.file")} onChange={(event) => {
        const files = Array.from(event.target.files ?? []);
        const paths = files.map((file) => (file as File & { path?: string }).path);
        if (paths.length && paths.every((path): path is string => Boolean(path))) {
          setFilePaths(paths); setInput(files.map((file) => file.name).join("\n"));
        } else if (files.length) {
          // Browser File objects do not expose a filesystem path. Sending the
          // display name as `path` would make the import fail later and could
          // cause the worker to read an unrelated file. Use the native picker
          // (desktop mode) or a future upload endpoint instead.
          setFilePaths([]); setInput(""); event.currentTarget.value = "";
          store.getState().setError(new Error("Selecting local files from a browser is not supported. Use the desktop app's file picker."));
        }
      }} />
      <Button type="button" variant="outline" onClick={() => {
        if (!native || !isDesktop()) { fileInput.current?.click(); return; }
        void native.pickVideoFiles().then((files) => {
          if (files.length) { setFilePaths(files); setInput(files.join("\n")); }
        }).catch((cause) => store.getState().setError(cause));
      }} disabled={busy}>{t("recap.import.chooseFile")}</Button>
      <Button onClick={() => void importItems()} disabled={busy || (!input.trim() && !filePaths.length) || !rights}>{busy ? t("recap.common.working") : t("recap.import.add")}</Button>
    </div>
    {importErrors.map((failure, index) => <p role="alert" key={`import-error-${index}`} className="text-sm text-danger">{failure.error_message ?? failure.error_code ?? t("recap.import.failed")}</p>)}{error && <p role="alert" className="text-sm text-danger">{error.message}</p>}
    <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label={t("recap.import.items")}>
      {items.map((item) => { const state = itemState[item.id]; return <li key={item.id} className={`rounded-lg border p-3 ${selectedItemId === item.id ? "border-accent-border-strong bg-accent-tint" : "border-border bg-surface"}`}>
        <button type="button" className="flex w-full items-start justify-between gap-3 text-left" onClick={() => selectItem(item.id)}><span className="min-w-0"><strong className="block truncate text-sm text-text-strong">{item.source_url || item.id}</strong><span className="text-xs text-muted">{item.status}</span></span><span className="text-xs text-muted">#{item.ordinal}</span></button>
        {state && state.progress > 0 && <Progress value={state.progress} aria-label={`${state.progress}%`} className="mt-2" />}
        {(item.error_message || state?.error) && <p role="alert" className="mt-2 text-sm text-danger">{item.error_message || state?.error?.message}</p>}
        <div className="mt-2 flex flex-wrap gap-2"><Button size="sm" variant="outline" onClick={() => void runUnderstanding(item)} disabled={item.status === "understanding"}>{t("recap.import.understand")}</Button>{state?.job && <Button size="sm" variant="ghost" onClick={() => void runAction(item, state.job?.status === "failed" ? "retry" : "cancel")}>{state.job.status === "failed" ? t("recap.common.retry") : t("recap.common.cancel")}</Button>}<Button size="sm" variant="ghost" onClick={() => void deleteRecapItem(api, projectId, recapId, item.id).then(() => { store.getState().removeItem(item.id); return store.getState().load(api); })}>{t("recap.common.remove")}</Button></div>
      </li>; })}
    </ul>
  </section>;
}
