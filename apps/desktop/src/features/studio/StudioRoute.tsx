import { Navigate, useParams, useSearchParams } from "react-router";
import { paths, type StudioPanel } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import { useEditorEvents } from "@/features/jobs/sync-context";
import { Studio } from "./Studio";

/**
 * The studio route. React reuses a route element when only a parameter changes, so the studio is keyed by the
 * connection generation and the source: a draft can never cross videos or engine restarts.
 */
export function StudioRoute() {
  const { projectId = "", sourceId = "" } = useParams();
  const api = useApi();
  const generation = useGeneration();
  const events = useEditorEvents();
  return <Studio key={`${generation}:${projectId}:${sourceId}`} api={api} projectId={projectId} sourceId={sourceId} events={events} />;
}

/** An old page's address: opens the studio on the panel that replaced it, or on Review video for the old approval view. */
export function LegacySourceRedirect({ panel }: { panel: StudioPanel }) {
  const { projectId = "", sourceId = "" } = useParams();
  const [search] = useSearchParams();
  return <Navigate replace to={paths.source(projectId, sourceId, search.get("view") === "approve" ? "review" : panel)} />;
}
