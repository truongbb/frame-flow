import { useEffect, useState } from "react";
import { Navigate, useParams } from "react-router";
import { useApi } from "@/lib/api/context";
import { useT } from "@/i18n";
import { LoadingState } from "@/components/app/LoadingState";
import { createRecap } from "./api";
import { Button } from "@/components/ui/button";

export function RecapLanding() {
  const { projectId = "" } = useParams(); const api = useApi(); const t = useT();
  const [state, setState] = useState<{ id: string | null; error: Error | null }>({ id: null, error: null });
  const [enabled, setEnabled] = useState<boolean | null>(null); const [capabilityError, setCapabilityError] = useState<Error | null>(null); const [attempt, setAttempt] = useState(0);
  useEffect(() => { let alive = true; void api.get<{ ai_recap_studio?: boolean }>("/capabilities").then((value) => { if (alive) setEnabled(value.ai_recap_studio !== false); }).catch((error) => { if (alive) { setEnabled(null); setCapabilityError(error instanceof Error ? error : new Error(String(error))); } }); return () => { alive = false; }; }, [api, attempt]);
  useEffect(() => { if (enabled !== true) return; let alive = true; void createRecap(api, projectId, { rights_acknowledged: false }).then((project) => { if (alive) setState({ id: project.id, error: null }); }).catch((error) => { if (alive) setState({ id: null, error: error instanceof Error ? error : new Error(String(error)) }); }); return () => { alive = false; }; }, [api, projectId, enabled]);
  if (enabled === false) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}`} />;
  if (capabilityError) return <div role="alert" className="flex flex-col gap-3 text-danger"><p>{capabilityError.message}</p><Button variant="outline" onClick={() => { setCapabilityError(null); setAttempt((value) => value + 1); }}>{t("recap.common.retry")}</Button></div>;
  if (state.id) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}/recap/${encodeURIComponent(state.id)}`} />;
  if (state.error) return <p role="alert" className="text-danger">{state.error.message}</p>;
  return <LoadingState label={t("recap.common.loading")} />;
}
