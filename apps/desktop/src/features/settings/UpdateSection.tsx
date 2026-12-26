import { useEffect, useState } from "react";
import { Icons } from "@/components/app/icons";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Section } from "@/components/app/Section";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { isDesktop } from "@/lib/sidecar";
import { useAppUpdate } from "@/lib/updates";

const RELEASES_URL = "https://github.com/truongbb/frame-flow/releases/latest";

export function UpdateSection() {
  const t = useT(); const update = useAppUpdate(); const initializeUpdates = useAppUpdate((state) => state.initialize); const [confirm, setConfirm] = useState(false);
  useEffect(() => { void initializeUpdates(); }, [initializeUpdates]);
  const { info, phase, progress } = update; const busy = phase !== "idle"; const available = Boolean(info?.version); const configured = Boolean(info?.configured);
  const percent = progress?.total ? Math.min(100, Math.round((progress.downloaded / progress.total) * 100)) : null;
  return <Section icon={Icons.download} title={t("settings.updates.title")}>
    <p className="text-base text-muted">{t("settings.updates.description")}</p>
    {!isDesktop() ? <p className="text-sm text-muted">{t("settings.updates.browser")}</p> : info && !configured ? <p className="text-sm text-muted">{t("settings.updates.notConfigured")}</p> : <p role="status" className="text-sm text-text">{phase === "checking" ? t("settings.updates.checking") : phase === "downloading" ? t("settings.updates.downloading", { progress: percent === null ? "…" : `${percent}%` }) : phase === "installing" ? t("settings.updates.installing") : info?.downloaded ? t("settings.updates.ready", { version: info.version ?? "" }) : available ? t("settings.updates.available", { version: info?.version ?? "" }) : update.checked ? t("settings.updates.upToDate", { version: info?.current_version ?? "" }) : t("settings.updates.notChecked")}</p>}
    {info?.notes && <details className="text-sm text-muted"><summary className="cursor-pointer">{t("settings.updates.notes")}</summary><p className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap">{info.notes}</p></details>}
    {update.error && <p role="alert" className="select-text text-sm text-danger">{update.error === "UPDATE_SIGNATURE_INVALID" ? t("settings.updates.signatureInvalid", { url: RELEASES_URL }) : t("settings.updates.failed")}</p>}
    <div className="flex flex-wrap gap-2"><Button type="button" variant="outline" disabled={!configured || busy} onClick={() => void update.check()}><Icons.refresh aria-hidden="true" />{t("settings.updates.check")}</Button>{available && !info?.downloaded && <Button type="button" disabled={busy} onClick={() => void update.download()}><Icons.download aria-hidden="true" />{t("settings.updates.download")}</Button>}{info?.downloaded && <Button type="button" disabled={busy} onClick={() => setConfirm(true)}>{t("settings.updates.install")}</Button>}</div>
    <label className="flex items-center gap-2 text-sm text-text"><input className="size-4 accent-accent" type="checkbox" checked={update.autoCheck} onChange={(e) => update.setAutoCheck(e.target.checked)} />{t("settings.updates.autoCheck")}</label>
    <label className="flex items-center gap-2 text-sm text-text"><input className="size-4 accent-accent" type="checkbox" checked={update.autoDownload} onChange={(e) => update.setAutoDownload(e.target.checked)} />{t("settings.updates.autoDownload")}</label>
    <ConfirmDialog open={confirm} title={t("settings.updates.installTitle")} message={t("settings.updates.installMessage")} confirmLabel={t("settings.updates.install")} destructive={false} pending={phase === "installing"} onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); void update.install(); }} />
  </Section>;
}
