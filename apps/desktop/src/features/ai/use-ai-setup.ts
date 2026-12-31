import type { ApiLike } from "@/lib/api/api-like";
import type { MessageKey } from "@/i18n";
import { getWorkflowSettings } from "@/features/settings/api";
import type { WorkflowSettings } from "@/lib/api/types";
import { useResource } from "@/lib/use-resource";
import { isConnectionEnabled, listAIConnections, type AIConnection } from "./ai-api";

interface AISetup { settings: WorkflowSettings; connection: AIConnection | null }

/** Why no AI run could work with this setup; null when one can. */
export function aiSetupBlocker({ connection }: AISetup): MessageKey | null {
  if (!connection) return "studio.ai.setup.missing";
  if (!isConnectionEnabled(connection)) return "studio.ai.setup.disabled";
  return connection.capabilities.tools === false ? "studio.ai.run.noTools" : null;
}

/** What an AI run would use, from Settings. `blocker` is null while that is unknown: `reload` reads it again. */
export function useAISetup(api: ApiLike, enabled = true) {
  const { data, error, reloadAndGet } = useResource(async (): Promise<AISetup | null> => {
    if (!enabled) return null;
    const [settings, { connections }] = await Promise.all([getWorkflowSettings(api), listAIConnections(api)]);
    return { settings, connection: connections.find((c) => c.id === settings.ai_connection_id) ?? null };
  }, [api, enabled]);
  const setup = enabled ? data ?? null : null;
  return { setup, blocker: setup && aiSetupBlocker(setup), error: enabled ? error : null, reload: reloadAndGet };
}
