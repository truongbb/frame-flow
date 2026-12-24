import type { ApiLike } from "@/lib/api/api-like";
import type { MessageKey } from "@/i18n";
import { getWorkflowSettings } from "@/features/settings/api";
import { useResource } from "@/lib/use-resource";
import { listAIConnections } from "./ai-api";

/** What an AI run would use, from Settings. `blocker` says why no run could work; null while that is unknown. */
export function useAISetup(api: ApiLike, enabled = true) {
  const { data, error, reload } = useResource(async () => {
    if (!enabled) return null;
    const [settings, { connections }] = await Promise.all([getWorkflowSettings(api), listAIConnections(api)]);
    return { settings, connection: connections.find((c) => c.id === settings.ai_connection_id) ?? null };
  }, [api, enabled]);
  const setup = enabled ? data ?? null : null;
  const blocker: MessageKey | null = !setup ? null
    : !setup.connection ? "studio.ai.setup.missing"
      : setup.connection.capabilities.tools === false ? "studio.ai.run.noTools" : null;
  return { setup, blocker, error: enabled ? error : null, reload };
}
