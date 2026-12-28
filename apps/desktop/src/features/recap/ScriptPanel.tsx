import { useEffect, useRef, useState } from "react";
import type { RecapStore } from "./recap-store";
import { useApi } from "@/lib/api/context";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useT } from "@/i18n";
import { createRecapScript, updateRecapScript } from "./api";

export function ScriptPanel({ store }: { store: RecapStore }) {
  const t = useT(); const api = useApi(); const state = store(); const item = state.items.find((candidate) => candidate.id === state.selectedItemId); const script = item ? state.scripts[item.id] : undefined; const [text, setText] = useState(script?.text ?? ""); const requestRef = useRef(0); const [busy, setBusy] = useState(false);
  useEffect(() => { setText(script?.text ?? ""); }, [item?.id, script?.id, script?.version, script?.text]);
  if (!item) return <p className="text-sm text-muted">{t("recap.common.selectItem")}</p>;
  const generate = async () => { const request = ++requestRef.current; setBusy(true); try { const value = await createRecapScript(api, state.projectId, state.recapId, item.id); if (request !== requestRef.current || store.getState().selectedItemId !== item.id) return; store.getState().setScript(item.id, value); setText(value.text); } catch (error) { store.getState().setError(error); } finally { setBusy(false); } };
  const save = async (approve: boolean) => { if (!script) return; const request = ++requestRef.current; setBusy(true); try { const value = await updateRecapScript(api, state.projectId, state.recapId, script.id, { text, approve }); if (request === requestRef.current && store.getState().selectedItemId === item.id) store.getState().setScript(item.id, value); } catch (error) { store.getState().setError(error); } finally { setBusy(false); } };
  const approved = script?.status === "approved";
  return <section className="flex flex-col gap-4" aria-labelledby="recap-script-title"><div><h2 id="recap-script-title" className="text-lg font-semibold text-text-strong">{t("recap.script.title")}</h2><p className="text-sm text-muted">{t("recap.script.help")}</p></div>{script ? <><div className="flex items-center justify-between text-sm"><span className="text-muted">{t("recap.script.version", { version: script.version })}</span><span className={approved ? "text-ok" : "text-warning"}>{approved ? t("recap.script.approved") : t("recap.script.needsApproval")}</span></div><Textarea value={text} onChange={(event) => setText(event.target.value)} rows={14} aria-label={t("recap.script.text")} /><div className="flex flex-wrap gap-2"><Button onClick={() => void save(true)} disabled={busy || !text.trim()}>{t("recap.script.approve")}</Button><Button variant="outline" onClick={() => void save(false)} disabled={busy || !text.trim()}>{t("recap.script.saveDraft")}</Button></div></> : <Button onClick={() => void generate()} disabled={busy}>{busy ? t("recap.common.working") : t("recap.script.generate")}</Button>}</section>;
}
