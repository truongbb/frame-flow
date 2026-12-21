import { Link } from "react-router";
import { paths } from "@/app/paths";
import { useApi, useGeneration } from "@/lib/api/context";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { Icon } from "@/lib/ui/Icon";
import { listPresets } from "./api";
import { AUTO_RUN_LABEL } from "./labels";

export function PresetsPage() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listPresets(api), [api, generation]);
  const presets = res.data ?? [];
  return <>
    <div className="page-heading">
      <div><div className="eyebrow">REUSABLE SETTINGS</div><h1>Presets</h1><p>Extraction, voice, translation and render defaults you can apply to a batch.</p></div>
      <Link className="button primary" to={paths.preset("new")}><Icon name="plus" size={16} />New preset</Link>
    </div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    {!res.loading && presets.length === 0 && !res.error && <div className="empty-state"><h3>No presets yet</h3><p>Create one to reuse your settings across batches.</p></div>}
    {presets.length > 0 && <div className="library"><ul className="preset-card-grid" aria-label="Presets">
      {presets.map((p) => <li key={p.id}>
        <Link className="preset-card" to={paths.preset(p.id)} aria-label={`Open preset ${p.name}`}>
          <span className="preset-card-heading"><span className="folder-tile"><Icon name="layers" /></span><strong>{p.name}</strong></span>
          <span className="preset-card-meta">Revision {p.revision}</span>
          <span className="preset-card-meta">Runs until: {AUTO_RUN_LABEL[p.auto_run_until]}</span>
          <span className="preset-card-open">Open preset <span aria-hidden="true">→</span></span>
        </Link>
      </li>)}
    </ul></div>}
  </>;
}
