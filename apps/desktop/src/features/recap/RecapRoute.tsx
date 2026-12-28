import { useEffect, useState } from "react";
import { Navigate, useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { LoadingState } from "@/components/app/LoadingState";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { RecapPage } from "./RecapPage";
import { useRecapStore } from "./recap-store";

export function RecapRoute() {
  const { projectId = "", recapId = "" } = useParams(); const api = useApi(); const generation = useGeneration(); const t = useT(); const store = useRecapStore(projectId, recapId);
  const project = store((state) => state.project); const loading = store((state) => state.loading); const error = store((state) => state.error);
  const [capability, setCapability] = useState<boolean | null>(null); const [capabilityError, setCapabilityError] = useState<Error | null>(null); const [capabilityAttempt, setCapabilityAttempt] = useState(0);
  useEffect(() => { let alive = true; void api.get<{ ai_recap_studio?: boolean }>("/capabilities").then((value) => { if (alive) { setCapability(value.ai_recap_studio !== false); setCapabilityError(null); } }).catch((error) => { if (alive) { setCapability(null); setCapabilityError(error instanceof Error ? error : new Error(String(error))); } }); return () => { alive = false; }; }, [api, generation, capabilityAttempt]);
  useEffect(() => { void store.getState().load(api); }, [api, generation, store]);
  if (capabilityError) return <div role="alert" className="flex flex-col gap-3 text-danger"><p>{capabilityError.message}</p><Button type="button" variant="outline" onClick={() => { setCapabilityError(null); setCapabilityAttempt((value) => value + 1); }}>{t("recap.common.retry")}</Button></div>;
  if (capability === false) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}`} />;
  if (loading && !project) return <LoadingState label={t("recap.common.loading")} />;
  if (error) return <p role="alert" className="text-danger">{error.message}</p>;
  if (!project) return <LoadingState label={t("recap.common.loading")} />;
  return <RecapPage store={store} />;
}
