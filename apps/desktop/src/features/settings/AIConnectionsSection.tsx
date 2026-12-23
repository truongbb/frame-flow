import { useId, useRef, useState, type FormEvent } from "react";
import { ConfirmDialog } from "@/components/app/ConfirmDialog";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { LoadingState } from "@/components/app/LoadingState";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { StatusBadge } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useT, type MessageKey, type T } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { toApiError, useResource } from "@/lib/use-resource";
import {
  deleteAIConnection, listAIConnections, listAIModels, probeAIConnection, saveAIConnection, updateAICredential,
  type AICapability, type AIConnection, type AIConnectionInput, type AIModel, type AIProtocol,
} from "@/features/ai/ai-api";

const GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta";
const GEMINI_COMPAT_URL = `${GEMINI_URL}/openai`;
const ANTHROPIC_URL = "https://api.anthropic.com/v1";
const INITIAL: AIConnectionInput = {
  label: "Gemini", provider: "gemini", protocol: "gemini_native", base_url: GEMINI_URL, model: "", timeout_s: 60,
};
const PROBE_LABEL: Record<AIConnection["probe_status"], MessageKey> = {
  untested: "settings.aiConnections.probe.untested", ok: "settings.aiConnections.probe.ok", auth_failed: "settings.aiConnections.probe.auth_failed",
  rate_limited: "settings.aiConnections.probe.rate_limited", unreachable: "settings.aiConnections.probe.unreachable", failed: "settings.aiConnections.probe.failed",
};
/** An unknown engine probe status is shown as received. */
function probeLabel(t: T, status: AIConnection["probe_status"]): string {
  return Object.prototype.hasOwnProperty.call(PROBE_LABEL, status) ? t(PROBE_LABEL[status]) : status;
}
const PROBE_TONE: Record<AIConnection["probe_status"], "neutral" | "ok" | "warn" | "danger"> = {
  untested: "neutral", ok: "ok", auth_failed: "danger", rate_limited: "warn", unreachable: "danger", failed: "danger",
};
const CAPABILITY_LABEL: Record<AICapability, MessageKey> = {
  text: "settings.aiConnections.capabilities.text", tools: "settings.aiConnections.capabilities.tools", image: "settings.aiConnections.capabilities.image",
  audio: "settings.aiConnections.capabilities.audio", video: "settings.aiConnections.capabilities.video",
  continuation: "settings.aiConnections.capabilities.continuation", usage: "settings.aiConnections.capabilities.usage",
};
const PROTOCOL_LABEL: Record<AIProtocol, MessageKey> = {
  gemini_native: "settings.aiConnections.protocols.gemini_native",
  openai_chat_completions: "settings.aiConnections.protocols.openai_chat_completions",
  anthropic_messages: "settings.aiConnections.protocols.anthropic_messages",
};

function inputFrom(connection: AIConnection | null): AIConnectionInput {
  if (!connection) return { ...INITIAL };
  const { label, provider, protocol, base_url, model, timeout_s } = connection;
  return { label, provider, protocol, base_url, model, timeout_s };
}

function ConnectionCard({ connection, onSaved, onRemove }: {
  connection: AIConnection | null;
  onSaved(connection: AIConnection): void;
  onRemove(): void;
}) {
  const api = useApi();
  const t = useT();
  const id = useId();
  const keyInput = useRef<HTMLInputElement>(null);
  const initial = inputFrom(connection);
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<AIModel[] | null>(null);
  const [confirm, setConfirm] = useState<"key" | "connection" | null>(null);
  // The dialog fades out after `confirm` clears; keep the last kind so its copy doesn't switch while it closes.
  const [shownConfirm, setShownConfirm] = useState<"key" | "connection">("connection");
  if (confirm && confirm !== shownConfirm) setShownConfirm(confirm);
  const confirmKind = confirm ?? shownConfirm;
  const [error, setError] = useState<ApiError | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);

  const patch = (patch: Partial<AIConnectionInput>) => setDraft((current) => ({ ...current, ...patch }));
  const run = async (action: () => Promise<void>, credential = false) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      if (credential) {
        const { status, code } = toApiError(e);
        setError(new ApiError(t("settings.aiConnections.key.failed"), { status, code }));
      } else {
        setError(toApiError(e));
      }
    } finally {
      setBusy(false);
      setConfirm(null);
    }
  };
  const adopt = (saved: AIConnection) => {
    setDraft(inputFrom(saved));
    setModels(null);
    onSaved(saved);
  };
  function submit(e: FormEvent) {
    e.preventDefault();
    if (connection && !dirty) return;
    const body = { ...draft, label: draft.label.trim(), model: draft.model.trim(), base_url: draft.base_url.trim() };
    if (!body.model || !body.label || !body.base_url) return;
    void run(async () => adopt(await saveAIConnection(api, body, connection)));
  }


  const name = connection?.label ?? t("settings.aiConnections.newConnection");
  return <div className="flex flex-col gap-4 rounded-lg border border-border bg-surface p-4" role="group" aria-label={name}>
    <div className="flex flex-wrap items-center gap-2">
      <strong className="text-md font-semibold text-text-strong">{name}</strong>
      {connection && <>
        <StatusBadge tone={PROBE_TONE[connection.probe_status] ?? "neutral"}>{probeLabel(t, connection.probe_status)}</StatusBadge>
        <StatusBadge tone={connection.key_present ? "ok" : "warn"}>{t(connection.key_present ? "settings.aiConnections.keySaved" : "settings.aiConnections.noKey")}</StatusBadge>
      </>}
      <div className="ml-auto">
        {connection
          ? <IconButton icon={Icons.delete} label="settings.aiConnections.remove" size="sm" disabled={busy} onClick={() => setConfirm("connection")} />
          : <IconButton icon={Icons.close} label="common.discard" size="sm" disabled={busy} onClick={onRemove} />}
      </div>
    </div>
    <form className="flex flex-col gap-4" onSubmit={submit}>
      <FieldPair>
        <Field label={t("settings.aiConnections.fields.name")} htmlFor={`${id}-name`}>
          <Input id={`${id}-name`} required maxLength={120} value={draft.label} disabled={busy} onChange={(e) => patch({ label: e.target.value })} />
        </Field>
        <Field label={t("settings.aiConnections.fields.protocol")} htmlFor={`${id}-protocol`}>
          <NativeSelect id={`${id}-protocol`} value={draft.protocol} disabled={busy} onChange={(e) => {
            const protocol = e.target.value as AIProtocol;
            const standardUrl = [GEMINI_URL, GEMINI_COMPAT_URL].includes(draft.base_url);
            patch({ protocol, base_url: standardUrl ? (protocol === "gemini_native" ? GEMINI_URL : protocol === "openai_chat_completions" ? GEMINI_COMPAT_URL : ANTHROPIC_URL) : draft.base_url });
            setModels(null);
          }}>
            {(Object.keys(PROTOCOL_LABEL) as AIProtocol[]).map((protocol) => <option key={protocol} value={protocol}>{t(PROTOCOL_LABEL[protocol])}</option>)}
          </NativeSelect>
        </Field>
      </FieldPair>
      <Field label={t("settings.aiConnections.fields.baseUrl")} htmlFor={`${id}-url`} help={t("settings.aiConnections.fields.baseUrlHelp")}>
        <Input id={`${id}-url`} className="font-mono" type="url" required maxLength={2048} spellCheck={false} value={draft.base_url} disabled={busy}
          aria-describedby={`${id}-url-help`} onChange={(e) => { patch({ base_url: e.target.value }); setModels(null); }} />
      </Field>
      <FieldPair>
        <Field label={t("settings.aiConnections.fields.model")} htmlFor={`${id}-model`}>
          <Input id={`${id}-model`} className="font-mono" required maxLength={200} spellCheck={false} value={draft.model} disabled={busy} onChange={(e) => patch({ model: e.target.value })} />
        </Field>
        <Field label={t("settings.aiConnections.fields.timeout")} htmlFor={`${id}-timeout`}>
          <Input id={`${id}-timeout`} type="number" min={1} max={300} step="any" required value={draft.timeout_s || ""} disabled={busy}
            onChange={(e) => patch({ timeout_s: Number(e.target.value) })} />
        </Field>
      </FieldPair>
      {models && models.length > 0 && <Field label={t("settings.aiConnections.fields.discovered")} htmlFor={`${id}-discovered`}>
        <NativeSelect id={`${id}-discovered`} value="" disabled={busy} onChange={(e) => patch({ model: e.target.value })}>
          <option value="" disabled>{t("settings.aiConnections.fields.chooseModel")}</option>
          {models.map((model) => <option key={model.id} value={model.id}>{model.label} ({model.id})</option>)}
        </NativeSelect>
      </Field>}
      {connection?.key_present && (draft.base_url !== initial.base_url || draft.protocol !== initial.protocol) &&
        <p className="text-sm text-muted">{t("settings.aiConnections.reenterKey")}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" disabled={busy || (!!connection && !dirty)}>{t(connection ? "settings.aiConnections.save" : "settings.aiConnections.create")}</Button>
        {dirty && connection && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => {
          setDraft(initial); setModels(null); setError(null);
        }}>{t("settings.aiConnections.discardChanges")}</Button>}
      </div>
      {connection?.probe_detail && <p className="text-sm text-danger" role="alert">{connection.probe_detail}</p>}
    </form>
    {connection && <>
      <form className="flex flex-col gap-3 border-t border-border pt-4" onSubmit={(e) => {
        e.preventDefault();
        const input = keyInput.current;
        if (!input || !input.value || dirty || busy) return;
        const key = input.value;
        input.value = "";
        void run(async () => adopt(await updateAICredential(api, connection, key)), true);
      }}>
        <Field label={t("settings.aiConnections.key.label")} htmlFor={`${id}-key`} help={t("settings.aiConnections.key.help")}>
          <div className="flex items-center gap-2">
            <Input ref={keyInput} id={`${id}-key`} type="password" autoComplete="off" required spellCheck={false} aria-describedby={`${id}-key-help`}
              disabled={dirty || busy} placeholder={t(connection.key_present ? "settings.aiConnections.key.replacePlaceholder" : "settings.aiConnections.key.pastePlaceholder")} />
            <Button type="submit" size="sm" disabled={dirty || busy}>{t("settings.aiConnections.key.save")}</Button>
            {connection.key_present && <Button type="button" variant="outline" size="sm" disabled={dirty || busy} onClick={() => setConfirm("key")}>{t("settings.aiConnections.key.delete")}</Button>}
          </div>
        </Field>
      </form>
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" size="sm" disabled={dirty || busy} onClick={() =>
            void run(async () => adopt(await probeAIConnection(api, connection.id)))
          }>{t("settings.aiConnections.check")}</Button>
          <Button type="button" variant="outline" size="sm" disabled={dirty || busy} onClick={() =>
            void run(async () => setModels((await listAIModels(api, connection.id)).models))
          }>{t("settings.aiConnections.listModels")}</Button>
          {busy && <span role="status" className="text-sm text-muted">{t("settings.aiConnections.working")}</span>}
        </div>
        <p className="text-sm text-muted">{t("settings.aiConnections.checkHelp")}</p>
        {models?.length === 0 && <p role="status" className="text-base text-text">{t("settings.aiConnections.noModels")}</p>}
      </div>
      <dl aria-label={t("settings.aiConnections.capabilitiesLabel")} className="grid grid-cols-2 gap-x-4 gap-y-2 text-base">
        {(Object.entries(CAPABILITY_LABEL) as [AICapability, MessageKey][]).map(([capability, label]) => {
          const supported = connection.capabilities[capability];
          return <div key={capability} className="flex items-center justify-between gap-2">
            <dt className="text-text">{t(label)}</dt>
            <dd>{supported === true
              ? <StatusBadge tone="ok">{t("settings.aiConnections.capabilityState.supported")}</StatusBadge>
              : supported === false
                ? <StatusBadge tone="neutral">{t("settings.aiConnections.capabilityState.unavailable")}</StatusBadge>
                : <StatusBadge tone="warn">{t("settings.aiConnections.capabilityState.unverified")}</StatusBadge>}</dd>
          </div>;
        })}
      </dl>
    </>}
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {connection && <ConfirmDialog open={confirm !== null}
      title={t(confirmKind === "key" ? "settings.aiConnections.key.deleteTitle" : "settings.aiConnections.removeTitle")}
      message={confirmKind === "key" ? t("settings.aiConnections.key.deleteMessage", { label: connection.label }) : t("settings.aiConnections.removeMessage", { label: connection.label })}
      confirmLabel={t(confirmKind === "key" ? "settings.aiConnections.key.delete" : "settings.aiConnections.remove")} pending={busy}
      onCancel={() => setConfirm(null)} onConfirm={() => {
        if (confirm === "key") void run(async () => adopt(await updateAICredential(api, connection, null)), true);
        else void run(async () => { await deleteAIConnection(api, connection); onRemove(); });
      }}
    />}
  </div>;
}

export function AIConnectionsSection() {
  const api = useApi();
  const t = useT();
  const generation = useGeneration();
  const connections = useResource(() => listAIConnections(api), [api, generation]);
  const [adding, setAdding] = useState(false);
  const adopt = (saved: AIConnection) => connections.setData((previous) => {
    const current = previous?.connections ?? [];
    if (current.some((c) => c.id === saved.id)) return { connections: current.map((c) => c.id === saved.id ? saved : c) };
    return { connections: [...current, saved] };
  });
  return <Section icon={Icons.ai} title={t("settings.aiConnections.title")}>
    <p className="text-base text-muted">{t("settings.aiConnections.description")}</p>
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    {connections.loading && <LoadingState label={t("settings.aiConnections.loading")} />}
    {connections.data && <>
      {connections.data.connections.map((connection) => <ConnectionCard key={`${generation}:${connection.id}:${connection.revision}`}
        connection={connection} onSaved={adopt} onRemove={() => connections.setData((previous) => ({
          connections: (previous?.connections ?? []).filter((c) => c.id !== connection.id),
        }))} />)}
      {adding && <ConnectionCard key={generation} connection={null} onSaved={(saved) => { adopt(saved); setAdding(false); }} onRemove={() => setAdding(false)} />}
      {!adding && <div><Button type="button" variant="outline" onClick={() => setAdding(true)}><Icons.add aria-hidden="true" />{t("settings.aiConnections.add")}</Button></div>}
    </>}
  </Section>;
}
