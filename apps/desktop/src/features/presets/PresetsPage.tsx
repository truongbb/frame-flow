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
    {presets.length > 0 && <div className="library"><ul className="project-list" aria-label="Presets">
      {presets.map((p) => <li key={p.id} className="project-row">
        <span className="project-name"><span className="folder-tile"><Icon name="layers" /></span><strong>{p.name}</strong></span>
        <span className="project-path">Revision {p.revision} · Runs until: {AUTO_RUN_LABEL[p.auto_run_until]}</span>
        <Link className="button secondary" to={paths.preset(p.id)} aria-label={`Edit ${p.name}`}>Edit</Link>
      </li>)}
    </ul></div>}
  </>;
}
