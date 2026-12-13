import { useId, useState, type ChangeEvent } from "react";
import { useApi, useGeneration } from "@/lib/api/context";
import { isApiError, type ApiError } from "@/lib/api/errors";
import type { CredentialStatus, SourceCredentialView } from "@/lib/api/types";
import { formatUtc } from "@/lib/format";
import { ConfirmDialog } from "@/lib/ui/ConfirmDialog";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import { deleteSourceCookies, importSourceCookies, listSourceCredentials, type CookiePlatform } from "./api";

const PLATFORM_LABEL: Record<CookiePlatform, string> = { bilibili: "Bilibili", douyin: "Douyin", rednote: "RedNote" };
const STATUS_LABEL: Record<CredentialStatus, string> = { unverified: "Not yet used", working: "Working", failing: "Failing" };
const ORDER: CookiePlatform[] = ["bilibili", "douyin", "rednote"];

function emptyView(platform: CookiePlatform): SourceCredentialView {
  return { platform, present: false, kind: null, status: null, imported_at: null, last_success_at: null, last_failure_at: null, last_failure_code: null };
}

/** One platform's cookies. The file goes straight to the engine; its contents are never read or shown here. */
function CookieBlock({ view, onChange }: { view: SourceCredentialView; onChange(v: SourceCredentialView): void }) {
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
    try { onChange(await importSourceCookies(api, view.platform, file)); }
    catch (err) {
      const apiErr = toApiError(err);
      const messages = apiErr.fieldErrors.file ?? [];
      if (isApiError(apiErr, "CREDENTIAL_INVALID") && messages.length > 0) setFileErrors(messages); else setError(apiErr);
    } finally { setBusy(false); input.value = ""; }
  }
  async function remove() {
    setBusy(true); setError(null);
    try { await deleteSourceCookies(api, view.platform); onChange(emptyView(view.platform)); setConfirm(false); }
    catch (err) { setConfirm(false); setError(toApiError(err)); }
    finally { setBusy(false); }
  }
  const tone = view.status === "working" ? "chip-ok" : view.status === "failing" ? "chip-bad" : "";
  return <div role="group" aria-label={`Cookies ${label}`} className="cookie-block">
    <div className="cookie-head">
      <strong>{label}</strong>
      {view.present && view.status ? <span className={`chip ${tone}`}>{STATUS_LABEL[view.status]}</span> : <span className="muted">No cookies imported</span>}
    </div>
    {view.present && <dl className="meta-grid">
      <div><dt>Imported</dt><dd>{formatUtc(view.imported_at)}</dd></div>
      <div><dt>Last success</dt><dd>{formatUtc(view.last_success_at)}</dd></div>
      <div><dt>Last failure</dt><dd>{formatUtc(view.last_failure_at)}</dd></div>
      {view.last_failure_code && <div><dt>Failure code</dt><dd><code className="reason-code">{view.last_failure_code}</code></dd></div>}
    </dl>}
    {view.present && view.last_failure_code === "SOURCE_AUTH_REQUIRED" && <p className="warn-text">Fresh cookies needed — re-import cookies or update yt-dlp</p>}
    <div className="inline-controls">
      <label className="button secondary small file-button" htmlFor={id}>{view.present ? "Replace cookies.txt" : "Import cookies.txt"}</label>
      <input id={id} className="visually-hidden" type="file" accept=".txt,text/plain" aria-label={`Import cookies.txt for ${label}`} disabled={busy} onChange={(e) => void upload(e)} />
      {view.present && <button type="button" className="button secondary small" disabled={busy} onClick={() => setConfirm(true)}>Remove cookies</button>}
    </div>
    {fileErrors.map((m) => <p key={m} className="field-error">{m}</p>)}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {confirm && <ConfirmDialog title="Remove cookies" message={`Remove the imported ${label} cookies? Downloads that need a login will fail until you import new ones.`} confirmLabel="Remove cookies"
      pending={busy} onCancel={() => setConfirm(false)} onConfirm={() => void remove()} />}
  </div>;
}

export function SourceCredentialsSection() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(() => listSourceCredentials(api), [api, generation]);
  const views = [...(res.data ?? [])].sort((a, b) => ORDER.indexOf(a.platform) - ORDER.indexOf(b.platform));
  const replace = (v: SourceCredentialView) => res.setData((current) => (current ?? []).map((x) => (x.platform === v.platform ? v : x)));
  return <section className="settings-section" id="settings-cookies" aria-labelledby="settings-cookies-title">
    <h2 id="settings-cookies-title">Source cookies</h2>
    <p className="muted">Some videos need a signed-in session. Export cookies.txt from your browser and import it here; the file is stored locally and its contents are never shown.</p>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <div className="cookie-list">{views.map((v) => <CookieBlock key={v.platform} view={v} onChange={replace} />)}</div>
  </section>;
}
