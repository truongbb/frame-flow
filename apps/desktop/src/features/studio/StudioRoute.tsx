import { useParams } from "react-router";
import { useApi, useGeneration } from "@/lib/api/context";
import { useEditorEvents } from "@/features/jobs/sync-context";
import { Studio } from "./Studio";

/**
 * The studio route. React reuses a route element when only a parameter changes, so the studio is keyed by the
 * connection generation and the source (EditorPage.tsx:44-48): a draft can never cross videos or engine restarts.
 */
export function StudioRoute() {
  const { projectId = "", sourceId = "" } = useParams();
  const api = useApi();
  const generation = useGeneration();
  const events = useEditorEvents();
  return <Studio key={`${generation}:${projectId}:${sourceId}`} api={api} projectId={projectId} sourceId={sourceId} events={events} />;
}
