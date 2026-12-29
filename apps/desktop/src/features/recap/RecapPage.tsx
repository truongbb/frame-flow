import { useEffect } from "react";
import { useNative } from "@/app/providers";
import { Link } from "react-router";
import { useT } from "@/i18n";
import { paths } from "@/app/paths";
import { Button } from "@/components/ui/button";
import type { RecapStore } from "./recap-store";
import type { RecapStep } from "./types";
import { ImportPanel } from "./ImportPanel";
import { UnderstandingPanel } from "./UnderstandingPanel";
import { ScriptPanel } from "./ScriptPanel";
import { VoiceMixPanel } from "./VoiceMixPanel";
import { RenderPanel } from "./RenderPanel";

const STEPS: RecapStep[] = ["import", "understanding", "script", "voice", "render"];
export function RecapPage({ store }: { store: RecapStore }) {
  const native = useNative();
  const t = useT(); const state = store(); const item = state.items.find((candidate) => candidate.id === state.selectedItemId);
  useEffect(() => { if (state.projectId && state.recapId) document.title = `${state.project?.name ?? t("recap.title")} · FrameFlow`; }, [state.projectId, state.recapId, state.project?.name, t]);
  const panel = { import: <ImportPanel store={store} native={native} />, understanding: <UnderstandingPanel store={store} />, script: <ScriptPanel store={store} />, voice: <VoiceMixPanel store={store} />, render: <RenderPanel store={store} /> }[state.activeStep];
  return <div className="flex flex-col gap-6" data-testid="recap-studio"><div className="flex flex-wrap items-start justify-between gap-4"><div><Link to={paths.project(state.projectId)} className="text-sm text-muted hover:text-accent-strong">{t("recap.backToProject")}</Link><h1 className="mt-1 text-2xl font-semibold text-text-strong">{state.project?.name ?? t("recap.title")}</h1><p className="text-sm text-muted">{t("recap.subtitle")}</p></div><span className="rounded-full bg-accent-tint px-3 py-1 text-sm font-medium text-accent-strong">{t("recap.badge")}</span></div><nav aria-label={t("recap.steps.label")} className="flex flex-wrap gap-2">{STEPS.map((step) => <Button key={step} size="sm" variant={state.activeStep === step ? "default" : "outline"} onClick={() => store.getState().setStep(step)}>{t(`recap.steps.${step}` as never)}</Button>)}</nav><div className="grid min-w-0 gap-6 lg:grid-cols-3"><main className="min-w-0">{panel}</main><aside className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4"><h2 className="text-sm font-semibold text-text-strong">{t("recap.activeItem")}</h2>{item ? <><strong className="truncate text-sm">{item.source_url || item.id}</strong><span className="text-xs text-muted">{item.status}</span></> : <span className="text-sm text-muted">{t("recap.common.selectItem")}</span>}<span className="mt-2 text-xs text-muted">{t("recap.itemCount", { count: state.items.length })}</span></aside></div></div>;
}
