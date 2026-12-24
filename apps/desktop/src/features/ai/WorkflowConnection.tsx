import { Link } from "react-router";
import type { ApiLike } from "@/lib/api/api-like";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useT } from "@/i18n";
import { useAISetup } from "./use-ai-setup";

const SETTINGS_LINK = "/settings?section=workflow&show=ai";

/** The AI connection and limits every Start uses. They are set in Settings, so this only shows them. */
export function WorkflowConnection({ api }: { api: ApiLike }) {
  const t = useT();
  const { setup, blocker, error, reload } = useAISetup(api);
  if (!setup) return error && <ErrorBanner error={error} onRetry={() => void reload()} />;
  const { settings, connection } = setup;
  const rows = [
    ...(connection ? [[t("studio.ai.run.connection"), `${connection.label} · ${connection.model}`]] : []),
    [t("studio.ai.setup.limits"), t("studio.ai.setup.limitsValue", { turns: settings.max_turns, repairs: settings.max_repairs })],
  ];
  return <div className="flex flex-col gap-2">
    <dl className="m-0 flex flex-col gap-1 text-sm">
      {rows.map(([term, value]) => <div key={term} className="flex gap-3">
        <dt className="w-28 shrink-0 text-muted">{term}</dt><dd className="m-0 min-w-0 break-words text-text">{value}</dd>
      </div>)}
    </dl>
    {blocker && <p role="note" className="m-0 text-sm text-danger">{t(blocker)}</p>}
    {/* Not a blocker: a local endpoint may need no key. */}
    {connection && !connection.key_present && <p role="note" className="m-0 text-sm text-warn">{t("studio.ai.run.noKey")}</p>}
    <Link className="self-start text-sm text-accent-strong underline-offset-4 hover:underline" to={SETTINGS_LINK}>{t("studio.ai.setup.change")}</Link>
    <p className="m-0 text-xs text-muted">{t("studio.ai.run.disclosure")}</p>
  </div>;
}
