import { useEffect, useState } from "react";
import { Navigate, useParams } from "react-router";
import { useApi } from "@/lib/api/context";
import { useT } from "@/i18n";
import { LoadingState } from "@/components/app/LoadingState";
import { createRecap } from "./api";

export function RecapLanding() {
  const { projectId = "" } = useParams(); const api = useApi(); const t = useT();
  const [state, setState] = useState<{ id: string | null; error: Error | null }>({ id: null, error: null });
  const [enabled, setEnabled] = useState<boolean | null>(null);
  useEffect(() => { let alive = true; void api.get<{ ai_recap_studio?: boolean }>("/capabilities").then((value) => { if (alive) setEnabled(value.ai_recap_studio !== false); }).catch(() => { if (alive) setEnabled(null); }); return () => { alive = false; }; }, [api]);
  useEffect(() => { if (enabled !== true) return; let alive = true; void createRecap(api, projectId, { rights_acknowledged: false }).then((project) => { if (alive) setState({ id: project.id, error: null }); }).catch((error) => { if (alive) setState({ id: null, error: error instanceof Error ? error : new Error(String(error)) }); }); return () => { alive = false; }; }, [api, projectId, enabled]);
  if (enabled === false) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}`} />;
  if (state.id) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}/recap/${encodeURIComponent(state.id)}`} />;
  if (state.error) return <p role="alert" className="text-danger">{state.error.message}</p>;
  return <LoadingState label={t("recap.common.loading")} />;
}
