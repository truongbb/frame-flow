import { useId, useState, type ChangeEvent } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { useLocale, useT, type MessageKey } from "@/i18n";
import { formatUtc } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { CredentialStatus, SourceCredentialView } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import { cn } from "@/lib/utils";
import { deleteSourceCookies, importSourceCookies, listSourceCredentials, type CookiePlatform } from "./api";

const PLATFORM_LABEL: Record<CookiePlatform, string> = { bilibili: "Bilibili", douyin: "Douyin", rednote: "RedNote",
  tiktok: "TikTok", facebook: "Facebook", youtube: "YouTube" };
const STATUS: Record<CredentialStatus, { key: MessageKey; tone: "neutral" | "ok" | "danger" }> = {
  unverified: { key: "settings.cookies.status.unverified", tone: "neutral" },
  working: { key: "settings.cookies.status.working", tone: "ok" },
  failing: { key: "settings.cookies.status.failing", tone: "danger" },
};
/** A status outside the API union is shown as received, in a neutral badge. */
function statusOf(status: string): { key: MessageKey | null; tone: "neutral" | "ok" | "danger"; raw: string } {
  return Object.prototype.hasOwnProperty.call(STATUS, status) ? { ...STATUS[status as CredentialStatus], raw: status } : { key: null, tone: "neutral", raw: status };
}
const ORDER: CookiePlatform[] = ["bilibili", "douyin", "rednote", "tiktok", "facebook", "youtube"];

function emptyView(platform: CookiePlatform): SourceCredentialView {
  return { platform, present: false, kind: null, status: null, imported_at: null, last_success_at: null, last_failure_at: null, last_failure_code: null };
}

/** One platform's cookies. The file goes straight to the engine; its contents are never read or shown here. */
function CookieBlock({ view, onChange }: { view: SourceCredentialView; onChange(v: SourceCredentialView): void }) {
  const t = useT();
  const { locale } = useLocale();
  const api = useApi();
  const id = useId();
  const label = PLATFORM_LABEL[view.platform];
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [fileErrors, setFileErrors] = useState<string[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  async function upload(e: ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const file = input.files?.[0];
    if (!file) return;
    setBusy(true); setError(null); setFileErrors([]);
    try { onChange(await importSourceCookies(api, view.platform, file)); notify(t("settings.toasts.cookiesSaved", { name: label })); }
    catch (err) {
      const apiErr = toApiError(err);
      const messages = apiErr.fieldErrors.file ?? [];
      if (isApiError(apiErr, "CREDENTIAL_INVALID") && messages.length > 0) setFileErrors(messages); else setError(apiErr);
    } finally { setBusy(false); input.value = ""; }
  }
  async function remove() {
    setBusy(true); setError(null);
    try { await deleteSourceCookies(api, view.platform); onChange(emptyView(view.platform)); setConfirm(false); notify(t("settings.toasts.cookiesRemoved", { name: label })); }
    catch (err) { setConfirm(false); setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  const status = view.present && view.status ? statusOf(view.status) : null;
  const meta: [MessageKey, string | null][] = [
    ["settings.cookies.imported", view.imported_at],
    ["settings.cookies.lastSuccess", view.last_success_at],
    ["settings.cookies.lastFailure", view.last_failure_at],
  ];
  return <div role="group" aria-label={t("settings.cookies.group", { platform: label })} className="flex flex-col gap-3 rounded-lg border border-border p-4">
    <div className="flex items-center gap-2">
      <strong className="text-md font-semibold text-text-strong">{label}</strong>
      {status ? <StatusBadge tone={status.tone}>{status.key ? t(status.key) : status.raw}</StatusBadge> : <span className="text-sm text-muted">{t("settings.cookies.none")}</span>}
    </div>
    {view.present && <dl className="grid grid-cols-2 gap-x-6 gap-y-2 md:grid-cols-4">
      {meta.map(([key, value]) => <div key={key} className="flex flex-col gap-0.5">
        <dt className="text-sm text-muted">{t(key)}</dt><dd className="text-base text-text">{formatUtc(value, locale)}</dd>
      </div>)}
      {view.last_failure_code && <div className="flex flex-col gap-0.5">
        <dt className="text-sm text-muted">{t("settings.cookies.failureCode")}</dt><dd><code className="font-mono text-sm text-text">{view.last_failure_code}</code></dd>
      </div>}
    </dl>}
    {view.present && view.last_failure_code === "SOURCE_AUTH_REQUIRED" && <p className="text-base text-warn">{t("settings.cookies.authRequired")}</p>}
    <div className="flex flex-wrap items-center gap-2">
      {/* The input stays first so its keyboard focus can ring the visible label (`peer`). */}
      <input id={id} className="peer sr-only" type="file" accept=".txt,text/plain" aria-label={t("settings.cookies.importFor", { platform: label })} disabled={busy} onChange={(e) => void upload(e)} />
      <Button asChild variant="outline" size="sm" className={cn("cursor-pointer peer-focus-visible:ring-2 peer-focus-visible:ring-accent/40", busy && "pointer-events-none opacity-50")}>
        <label htmlFor={id}><Icons.upload aria-hidden="true" />{view.present ? t("settings.cookies.replace") : t("settings.cookies.import")}</label>
      </Button>
      {view.present && <Button type="button" variant="destructive" size="sm" disabled={busy} onClick={() => setConfirm(true)}><Icons.delete aria-hidden="true" />{t("settings.cookies.remove")}</Button>}
    </div>
    {fileErrors.length > 0 && <ul role="alert" className="flex flex-col gap-1 text-sm text-danger">{fileErrors.map((m) => <li key={m}>{m}</li>)}</ul>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    <ConfirmDialog open={confirm} title={t("settings.cookies.remove")} message={t("settings.cookies.removeMessage", { platform: label })} confirmLabel={t("settings.cookies.remove")}
      pending={busy} onCancel={() => setConfirm(false)} onConfirm={() => void remove()} />
  </div>;
}

export function SourceCredentialsSection() {
  const t = useT();
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listSourceCredentials(api), [api, generation]);
  const views = [...(res.data ?? [])].sort((a, b) => ORDER.indexOf(a.platform) - ORDER.indexOf(b.platform));
  const replace = (v: SourceCredentialView) => res.setData((current) => (current ?? []).map((x) => (x.platform === v.platform ? v : x)));
  return <Section icon={Icons.cookies} title={t("settings.cookies.title")}>
    <p className="text-base text-muted">{t("settings.cookies.description")}</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <div className="flex flex-col gap-3">{views.map((v) => <CookieBlock key={v.platform} view={v} onChange={replace} />)}</div>
  </Section>;
}
