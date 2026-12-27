import { useEffect, useState } from "react";
import { Navigate, useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { LoadingState } from "@/components/app/LoadingState";
import { useT } from "@/i18n";
import { RecapPage } from "./RecapPage";
import { useRecapStore } from "./recap-store";

export function RecapRoute() {
  const { projectId = "", recapId = "" } = useParams(); const api = useApi(); const generation = useGeneration(); const t = useT(); const store = useRecapStore(projectId, recapId);
  const project = store((state) => state.project); const loading = store((state) => state.loading); const error = store((state) => state.error);
  const [capability, setCapability] = useState<boolean | null>(null);
  useEffect(() => { let alive = true; void api.get<{ ai_recap_studio?: boolean }>("/capabilities").then((value) => { if (alive) setCapability(value.ai_recap_studio !== false); }).catch(() => { if (alive) setCapability(null); }); return () => { alive = false; }; }, [api, generation]);
  useEffect(() => { void store.getState().load(api); }, [api, generation, store]);
  if (capability === false) return <Navigate replace to={`/projects/${encodeURIComponent(projectId)}`} />;
  if (loading && !project) return <LoadingState label={t("recap.common.loading")} />;
  if (error) return <p role="alert" className="text-danger">{error.message}</p>;
  if (!project) return <LoadingState label={t("recap.common.loading")} />;
  return <RecapPage store={store} />;
}
