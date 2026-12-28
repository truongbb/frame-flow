import { useEffect, useState } from "react";
import { Link, Navigate, useParams } from "react-router";
import { useApi } from "@/lib/api/context";
import { useT } from "@/i18n";
import { LoadingState } from "@/components/app/LoadingState";
import { createRecap, listRecaps } from "./api";
import { Button } from "@/components/ui/button";
import type { RecapProject } from "./types";
import { listAIConnections, type AIConnection } from "@/features/ai/ai-api";

export function RecapLanding() {
  const { projectId = "" } = useParams(); const api = useApi(); const t = useT();
  const [projects, setProjects] = useState<RecapProject[] | null>(null); const [connections, setConnections] = useState<AIConnection[]>([]); const [connectionId, setConnectionId] = useState<string | undefined>(); const [enabled, setEnabled] = useState<boolean | null>(null); const [error, setError] = useState<Error | null>(null); const [creating, setCreating] = useState(false); const [attempt, setAttempt] = useState(0);
  useEffect(() => { let alive = true; void api.get<{ ai_recap_studio?: boolean }>("/capabilities").then((value) => { if (alive) setEnabled(value.ai_recap_studio !== false); }).catch((cause) => { if (alive) setError(cause instanceof Error ? cause : new Error(String(cause))); }); return () => { alive = false; }; }, [api, attempt]);
  useEffect(() => { if (enabled !== true) return; let alive = true; void listAIConnections(api).then((value) => { if (alive) { setConnections(value.connections); setConnectionId(value.connections[0]?.id); } }).catch(() => undefined); void listRecaps(api, projectId).then((value) => { if (alive) { setProjects(value); setError(null); } }).catch((cause) => { if (alive) setError(cause instanceof Error ? cause : new Error(String(cause))); }); return () => { alive = false; }; }, [api, projectId, enabled]);
  const create = async () => { setCreating(true); try { const project = await createRecap(api, projectId, { rights_acknowledged: false, ai_connection_id: connectionId }); setProjects((current) => [project, ...(current ?? [])]); } catch (cause) { setError(cause instanceof Error ? cause : new Error(String(cause))); } finally { setCreating(false); } };
  if (enabled === false) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}`} />;
  if (error) return <div role="alert" className="flex flex-col gap-3 text-danger"><p>{error.message}</p><Button variant="outline" onClick={() => { setError(null); setProjects(null); setAttempt((value) => value + 1); }}>{t("recap.common.retry")}</Button></div>;
  if (enabled !== true || projects === null) return <LoadingState label={t("recap.common.loading")} />;
  return <section className="flex flex-col gap-4" aria-labelledby="recap-landing-title"><div className="flex items-center justify-between gap-3"><div><h1 id="recap-landing-title" className="text-2xl font-semibold text-text-strong">{t("recap.title")}</h1><p className="text-sm text-muted">{t("recap.subtitle")}</p></div>{connections.length > 0 && <select aria-label={t("recap.connection")} className="h-9 rounded-md border border-border bg-surface px-2 text-sm" value={connectionId ?? ""} onChange={(event) => setConnectionId(event.target.value || undefined)}>{connections.map((connection) => <option key={connection.id} value={connection.id}>{connection.label}</option>)}</select>}<Button onClick={() => void create()} disabled={creating || !connectionId}>{creating ? t("recap.common.working") : t("recap.create")}</Button></div>{projects.length === 0 ? <p className="text-sm text-muted">{t("recap.empty")}</p> : <ul className="m-0 flex list-none flex-col gap-2 p-0">{projects.map((recap) => <li key={recap.id}><Link className="block rounded-md border border-border bg-surface p-4 hover:border-accent" to={`/projects/${encodeURIComponent(projectId)}/recap/${encodeURIComponent(recap.id)}`}><strong>{recap.name}</strong><span className="ml-3 text-sm text-muted">{recap.status}</span></Link></li>)}</ul>}</section>;
}
