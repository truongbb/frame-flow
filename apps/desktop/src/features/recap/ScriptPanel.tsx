import { useState } from "react";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { listAIConnections } from "@/features/ai/ai-api";
import { useT } from "@/i18n";
import { useApi } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { createRecapScript, regenerateRecapScript, updateRecapScript } from "./api";
import type { RecapStore } from "./recap-store";
import type { RecapScript } from "./types";

export function ScriptPanel({ store }: { store: RecapStore }) {
  const t = useT();
  const itemId = store((state) => state.selectedItemId);
  const script = store((state) => itemId ? state.scripts[itemId] : undefined);
  if (!itemId) return <p className="text-sm text-muted">{t("recap.common.selectItem")}</p>;
  return <section className="flex flex-col gap-4" aria-labelledby="recap-script-title">
    <div>
      <h2 id="recap-script-title" className="text-lg font-semibold text-text-strong">{t("recap.script.title")}</h2>
      <p className="text-sm text-muted">{t("recap.script.help")}</p>
    </div>
    <ScriptEditor key={script?.id ?? itemId} store={store} itemId={itemId} script={script} />
  </section>;
}

function ScriptEditor({ store, itemId, script }: { store: RecapStore; itemId: string; script?: RecapScript }) {
  const t = useT();
  const api = useApi();
  const { projectId, recapId, project } = store.getState();
  const configured = project?.settings?.ai_connection_id;
  const connections = useResource(async () => {
    if (script || typeof configured === "string") return [];
    return (await listAIConnections(api)).connections.filter((c) => c.enabled !== false);
  }, [api, script, configured]);
  const [selectedConnection, setSelectedConnection] = useState("");
  const [busy, setBusy] = useState(false);
  const [segments, setSegments] = useState(() => Array.isArray(script?.scene_segments)
    ? script.scene_segments : script?.scene_segments?.segments ?? []);
  const submit = async (action: () => Promise<RecapScript>) => {
    if (busy) return;
    setBusy(true);
    try { store.getState().setScript(itemId, await action()); }
    catch (error) { store.getState().setError(error); }
    finally { setBusy(false); }
  };
  if (!script) {
    const connectionId = typeof configured === "string" ? configured : selectedConnection;
    return <div className="flex flex-wrap items-end gap-2">
      {typeof configured !== "string" && <label className="flex flex-col gap-1 text-sm">
        {t("recap.connection")}
        <NativeSelect value={selectedConnection} onChange={(event) => setSelectedConnection(event.target.value)}>
          <option value="">{t("recap.script.chooseConnection")}</option>
          {(connections.data ?? []).map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
        </NativeSelect>
      </label>}
      <Button type="button" disabled={busy || !connectionId} onClick={() => void submit(
        () => createRecapScript(api, projectId, recapId, itemId, { connection_id: connectionId }),
      )}>{busy ? t("recap.common.working") : t("recap.script.generate")}</Button>
    </div>;
  }
  const save = (approve: boolean) => void submit(() => updateRecapScript(api, projectId, recapId, script.id, {
    scene_segments: segments, approve,
  }));
  const saveDisabled = busy || segments.length === 0 || segments.some((segment) => !segment.text.trim());
  return <>
    <div className="flex items-center justify-between text-sm">
      <span className="text-muted">{t("recap.script.version", { version: script.version })}</span>
      <span className={script.status === "approved" ? "text-ok" : "text-warning"}>
        {t(script.status === "approved" ? "recap.script.approved" : "recap.script.needsApproval")}
      </span>
    </div>
    {segments.map((segment, index) => <label key={segment.scene_id} className="flex flex-col gap-1 text-sm">
      {t("recap.script.scene", { number: index + 1 })}
      <Textarea value={segment.text} rows={3} onChange={(event) => {
        const text = event.target.value;
        setSegments((current) => current.map((entry, i) => i === index ? { ...entry, text } : entry));
      }} />
    </label>)}
    <div className="flex flex-wrap gap-2">
      <Button type="button" onClick={() => save(true)} disabled={saveDisabled}>{t("recap.script.approve")}</Button>
      <Button type="button" variant="outline" onClick={() => save(false)} disabled={saveDisabled}>{t("recap.script.saveDraft")}</Button>
      <Button type="button" variant="outline" onClick={() => void submit(
        () => regenerateRecapScript(api, projectId, recapId, script.id),
      )} disabled={busy}>{t("recap.script.regenerate")}</Button>
    </div>
  </>;
}
