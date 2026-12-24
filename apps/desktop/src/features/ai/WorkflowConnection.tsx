import { Link } from "react-router";
import type { ApiLike } from "@/lib/api/api-like";
import type { WorkflowSettings } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { useT } from "@/i18n";
import { listAIConnections } from "./ai-api";

const SETTINGS_LINK = "/settings?section=workflow&show=ai";

/** The AI connection and limits every Start uses. They are set in Settings, so this only shows them. */
export function WorkflowConnection({ api, settings }: { api: ApiLike; settings: WorkflowSettings }) {
  const t = useT();
  const connections = useResource(() => listAIConnections(api), [api]);
  const connection = connections.data?.connections.find((c) => c.id === settings.ai_connection_id);
  const problem = !connections.data ? null
    : !connection ? t("studio.ai.setup.missing")
      : !connection.key_present ? t("studio.ai.run.noKey")
        : connection.capabilities.tools === false ? t("studio.ai.run.noTools") : null;
  const rows = [
    ...(connection ? [[t("studio.ai.run.connection"), `${connection.label} · ${connection.model}`]] : []),
    [t("studio.ai.setup.limits"), t("studio.ai.setup.limitsValue", { turns: settings.max_turns, repairs: settings.max_repairs })],
  ];
  return <div className="flex flex-col gap-2">
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    <dl className="m-0 flex flex-col gap-1 text-sm">
      {rows.map(([term, value]) => <div key={term} className="flex gap-3">
        <dt className="w-28 shrink-0 text-muted">{term}</dt><dd className="m-0 min-w-0 break-words text-text">{value}</dd>
      </div>)}
    </dl>
    {problem && <p role="note" className="m-0 text-sm text-danger">{problem}</p>}
    <Link className="self-start text-sm text-accent-strong underline-offset-4 hover:underline" to={SETTINGS_LINK}>{t("studio.ai.setup.change")}</Link>
    <p className="m-0 text-xs text-muted">{t("studio.ai.run.disclosure")}</p>
  </div>;
}
