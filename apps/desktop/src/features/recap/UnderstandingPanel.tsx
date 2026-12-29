import { useEffect, useState } from "react";
import type { RecapStore } from "./recap-store";
import { useApi } from "@/lib/api/context";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useT } from "@/i18n";
import { getRecapScenes, getRecapTranscript } from "./api";

export function UnderstandingPanel({ store }: { store: RecapStore }) {
  const t = useT(); const api = useApi(); const state = store(); const item = state.items.find((candidate) => candidate.id === state.selectedItemId);
  const [transcript, setTranscript] = useState(""); const [scenes, setScenes] = useState("");
  useEffect(() => { setTranscript(""); setScenes(""); }, [state.selectedItemId]); const [busy, setBusy] = useState(false);
  const load = async () => { if (!item) return; const requestedId = item.id; setBusy(true); try { const [transcriptResult, scenesResult] = await Promise.all([getRecapTranscript(api, state.projectId, state.recapId, item.id), getRecapScenes(api, state.projectId, state.recapId, item.id)]); if (store.getState().selectedItemId !== requestedId) return; const raw = transcriptResult as unknown as { cues?: Array<{ start_ms?: number; end_ms?: number; start?: number; end?: number; text?: string }>; transcript?: Array<{ start_ms?: number; end_ms?: number; start?: number; end?: number; text?: string }> } | Array<{ start_ms?: number; end_ms?: number; start?: number; end?: number; text?: string }>; const cues = Array.isArray(raw) ? raw : (raw.cues ?? raw.transcript ?? []); setTranscript(cues.map((cue) => `[${cue.start_ms ?? cue.start ?? 0}-${cue.end_ms ?? cue.end ?? 0}] ${cue.text ?? ""}`).join("\n")); setScenes(JSON.stringify(scenesResult.scenes ?? scenesResult, null, 2)); } catch (error) { store.getState().setError(error); } finally { setBusy(false); } };
  if (!item) return <p className="text-sm text-muted">{t("recap.common.selectItem")}</p>;
  return <section className="flex flex-col gap-4" aria-labelledby="recap-understanding-title"><div><h2 id="recap-understanding-title" className="text-lg font-semibold text-text-strong">{t("recap.understanding.title")}</h2><p className="text-sm text-muted">{t("recap.understanding.help")}</p></div><Button variant="outline" onClick={() => void load()} disabled={busy}>{busy ? t("recap.common.working") : t("recap.understanding.refresh")}</Button><label className="flex flex-col gap-1 text-sm font-medium text-text-strong">{t("recap.understanding.transcript")}<Textarea value={transcript} onChange={(event) => setTranscript(event.target.value)} rows={8} /></label><label className="flex flex-col gap-1 text-sm font-medium text-text-strong">{t("recap.understanding.scenes")}<Textarea value={scenes} readOnly rows={8} className="font-mono text-xs" /></label></section>;
}
