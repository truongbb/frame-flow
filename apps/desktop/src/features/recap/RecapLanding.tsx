import { useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useParams } from "react-router";
import { paths } from "@/app/paths";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { listAIConnections } from "@/features/ai/ai-api";
import { getWorkflowSettings } from "@/features/settings/api";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { toApiError, useResource } from "@/lib/use-resource";
import { createRecap, deleteRecap, listRecaps } from "./api";
import type { RecapProject } from "./types";

export function RecapLanding() {
  const { projectId = "" } = useParams();
  return <RecapProjects key={projectId} projectId={projectId} />;
}

function RecapProjects({ projectId }: { projectId: string }) {
  const api = useApi();
  const generation = useGeneration();
  const t = useT();
  const collection = useResource(async () => {
    const capabilities = await api.get<{ ai_recap_studio?: boolean }>("/capabilities");
    if (!capabilities.ai_recap_studio) return null;
    return listRecaps(api, projectId);
  }, [api, generation, projectId]);
  const enabled = Array.isArray(collection.data);
  const choices = useResource(async () => {
    if (!enabled) return undefined;
    const [{ connections }, workflow] = await Promise.all([
      listAIConnections(api),
      getWorkflowSettings(api).catch(() => undefined),
    ]);
    return { connections, defaultId: workflow?.ai_connection_id };
  }, [api, generation, enabled]);
  const [name, setName] = useState("");
  const [connection, setConnection] = useState("");
  const [confirmDelete, setConfirmDelete] = useState<RecapProject | null>(null);
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const connections = choices.data?.connections ?? [];
  const connectionId = connections.find(({ id }) => id === connection)?.id
    ?? connections.find(({ id }) => id === choices.data?.defaultId)?.id
    ?? connections[0]?.id;

  const runAction = async (action: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setActionError("");
    try { await action(); }
    catch (error) { setActionError(toApiError(error).message); }
    finally { inFlight.current = false; setBusy(false); }
  };
  const create = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !connectionId) return;
    void runAction(async () => {
      const recap = await createRecap(api, projectId, {
        name: name.trim(), ai_connection_id: connectionId, rights_acknowledged: false,
      });
      collection.setData((current) => [recap, ...(current ?? [])]);
      setName("");
    });
  };
  const remove = (recap: RecapProject) => void runAction(async () => {
    await deleteRecap(api, projectId, recap.id);
    collection.setData((current) => current?.filter(({ id }) => id !== recap.id) ?? []);
    setConfirmDelete(null);
  });

  if (collection.data === null) return <Navigate replace to={paths.project(projectId)} />;
  if (collection.error) return <div role="alert" className="flex flex-col gap-3 text-danger">
    <p>{collection.error.message}</p>
    <Button variant="outline" onClick={() => void collection.reload()}>{t("recap.common.retry")}</Button>
  </div>;
  if (!collection.data) return <LoadingState label={t("recap.common.loading")} />;
  return <section className="flex flex-col gap-4" aria-labelledby="recap-landing-title">
    <div>
      <h1 id="recap-landing-title" className="text-2xl font-semibold text-text-strong">{t("recap.title")}</h1>
      <p className="text-sm text-muted">{t("recap.subtitle")}</p>
    </div>
    <form onSubmit={create} className="flex flex-wrap items-end gap-3">
      <label className="flex flex-col gap-1 text-sm">
        {t("recap.name")}
        <Input required value={name} onChange={(event) => setName(event.target.value)} disabled={busy} />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        {t("recap.connection")}
        <NativeSelect value={connectionId ?? ""} onChange={(event) => setConnection(event.target.value)} disabled={busy || !connectionId}>
          {connections.length === 0 && <option value="">{t("recap.connectionRequired")}</option>}
          {connections.filter((c) => c.enabled !== false || c.id === connection).map(({ id, label, model }) => <option key={id} value={id}>{label} · {model}</option>)}
        </NativeSelect>
      </label>
      <Button type="submit" disabled={busy || !name.trim() || !connectionId}>{t("recap.create")}</Button>
    </form>
    {choices.error && <div role="alert" className="flex items-center gap-2 text-sm text-danger">
      <p>{choices.error.message}</p><Button variant="outline" onClick={() => void choices.reload()}>{t("recap.common.retry")}</Button>
    </div>}
    {actionError && <p role="alert" className="text-sm text-danger">{actionError}</p>}
    {confirmDelete && <div role="group" aria-label={t("recap.confirmDelete", { name: confirmDelete.name })} className="flex flex-wrap items-center gap-2">
      <p>{t("recap.confirmDelete", { name: confirmDelete.name })}</p>
      <Button type="button" variant="destructive" onClick={() => remove(confirmDelete)} disabled={busy}>{t("recap.common.remove")}</Button>
      <Button type="button" variant="outline" onClick={() => setConfirmDelete(null)} disabled={busy}>{t("recap.common.cancel")}</Button>
    </div>}
    {collection.data.length === 0 ? <p className="text-sm text-muted">{t("recap.empty")}</p> : <ul className="m-0 flex list-none flex-col gap-2 p-0">
      {collection.data.map((recap) => <li key={recap.id} className="flex items-center justify-between gap-3 rounded-md border border-border bg-surface p-4">
        <Link className="font-medium text-accent-strong hover:underline" to={paths.recap(projectId, recap.id)}>{recap.name}</Link>
        <Button type="button" size="sm" variant="outline" onClick={() => setConfirmDelete(recap)} disabled={busy} aria-label={t("recap.deleteNamed", { name: recap.name })}>{t("recap.common.remove")}</Button>
      </li>)}
    </ul>}
  </section>;
}
