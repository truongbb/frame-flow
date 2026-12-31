import { useRef, useState } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import { EmptyState } from "@/components/app/EmptyState";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { PageHeader } from "@/components/app/PageHeader";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { ApiError } from "@/lib/api/errors";
import type { Preset } from "@/lib/api/types";
import { toApiError, useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { listPresets, setDefaultPreset } from "./api";
import { autoRunLabel } from "./labels";

export function PresetsPage() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listPresets(api), [api, generation]);
  const presets = res.data ?? [];
  const [pending, setPending] = useState<string | null>(null);
  const inFlight = useRef(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [feedback, setFeedback] = useState<{ name: string; isDefault: boolean } | null>(null);
  async function changeDefault(preset: Preset) {
    if (inFlight.current) return;
    inFlight.current = true; setPending(preset.id); setError(null); setFeedback(null);
    try {
      const updated = await setDefaultPreset(api, preset.id, !preset.is_default);
      res.setData((current) => (current ?? []).map((p) => p.id === updated.id ? updated : updated.is_default ? { ...p, is_default: false } : p));
      setFeedback({ name: updated.name, isDefault: updated.is_default });
    } catch (e) { setError(toApiError(e)); }
    finally { inFlight.current = false; setPending(null); }
  }
  const newPreset = <Button asChild size="lg">
    <Link to={paths.preset("new")}><Icons.add aria-hidden="true" />{t("presets.list.new")}</Link>
  </Button>;
  return <div className="flex flex-col gap-6">
    <PageHeader title={t("presets.list.title")} description={t("presets.list.description")} actions={newPreset} />
    {res.loading && presets.length === 0 && !res.error && <LoadingState label={t("presets.list.loading")} />}
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {feedback && <p role="status" className="text-sm text-ok">{t(feedback.isDefault ? "presets.list.defaultSet" : "presets.list.defaultUnset", { name: feedback.name })}</p>}
    {!res.loading && presets.length === 0 && !res.error && <EmptyState icon={Icons.preset} title={t("presets.list.emptyTitle")} description={t("presets.list.emptyDescription")} action={newPreset} />}
    {presets.length > 0 && <ul aria-label={t("presets.list.title")} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {presets.map((p) => <li key={p.id} className="flex h-full flex-col rounded-lg border border-border bg-surface">
        <Link to={paths.preset(p.id)} aria-label={t("presets.list.openPreset", { name: p.name })}
          className="group flex flex-1 flex-col gap-2 rounded-lg p-4 transition-colors outline-none hover:bg-surface-2 focus-visible:ring-2 focus-visible:ring-accent/40">
          <span className="flex min-w-0 items-center gap-3">
            <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-accent-tint text-accent-strong"><Icons.preset aria-hidden="true" className="size-4" /></span>
            <strong className="truncate text-md font-semibold text-text-strong">{p.name}</strong>
          </span>
          {p.is_default && <span><StatusBadge tone="accent">{t("presets.list.default")}</StatusBadge></span>}
          <span className="text-sm text-muted">{t("presets.list.revision", { revision: p.revision })}</span>
          <span className="text-sm text-muted">{t("presets.list.runsUntil", { label: autoRunLabel(p.auto_run_until) })}</span>
          <span className="mt-auto inline-flex items-center gap-1 pt-1 text-sm font-medium text-accent-strong">
            {t("presets.list.open")}<Icons.open aria-hidden="true" className="size-3.5 transition-transform group-hover:translate-x-0.5" />
          </span>
        </Link>
        <div className="border-t border-border px-4 py-3">
          <Button type="button" variant="outline" size="sm" disabled={pending !== null} aria-busy={pending === p.id}
            aria-label={t(p.is_default ? "presets.list.unsetDefaultFor" : "presets.list.setDefaultFor", { name: p.name })}
            onClick={() => void changeDefault(p)}>
            {pending === p.id ? t("presets.list.changingDefault") : t(p.is_default ? "presets.list.unsetDefault" : "presets.list.setDefault")}
          </Button>
        </div>
      </li>)}
    </ul>}
  </div>;
}
