import { Collapsible } from "radix-ui";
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
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { useT, type MessageKey, type T } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useApi, useGeneration } from "@/lib/api/context";
import { ApiError } from "@/lib/api/errors";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { cn } from "@/lib/utils";
import { notify } from "@/lib/ui/notifications";
import { toApiError, useResource } from "@/lib/use-resource";
import {
  deleteAIConnection, isConnectionEnabled, listAIConnections, listAIModels, listDraftAIModels, probeAIConnection, saveAIConnection,
  setAIConnectionEnabled, updateAICredential,
  type AICapability, type AIConnection, type AIConnectionInput, type AIModel, type AIProtocol,
} from "@/features/ai/ai-api";

const GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta";
const GEMINI_COMPAT_URL = `${GEMINI_URL}/openai`;
const ANTHROPIC_URL = "https://api.anthropic.com/v1";
const OPENAI_URL = "https://api.openai.com/v1";
const STANDARD_URLS = [GEMINI_URL, GEMINI_COMPAT_URL, ANTHROPIC_URL, OPENAI_URL];

/** The vendor's own address for a protocol. Gemini also speaks the OpenAI protocol, at an address of its own. */
function standardUrl(protocol: AIProtocol, provider: string): string {
  if (protocol === "gemini_native") return GEMINI_URL;
  if (protocol === "anthropic_messages") return ANTHROPIC_URL;
  return provider === "gemini" ? GEMINI_COMPAT_URL : OPENAI_URL;
}

/** What "Add connection" fills in. The names are brands, except for the last one (its label is translated). */
type Preset = "gemini" | "openai" | "anthropic" | "custom";
const PRESETS: { id: Preset; brand: string | null; protocol: AIProtocol; base_url: string }[] = [
  { id: "gemini", brand: "Gemini", protocol: "gemini_native", base_url: GEMINI_URL },
  { id: "openai", brand: "OpenAI", protocol: "openai_chat_completions", base_url: OPENAI_URL },
  { id: "anthropic", brand: "Anthropic", protocol: "anthropic_messages", base_url: ANTHROPIC_URL },
  { id: "custom", brand: null, protocol: "openai_chat_completions", base_url: "" },
];
function presetInput(id: Preset): AIConnectionInput {
  const { brand, protocol, base_url } = PRESETS.find((p) => p.id === id)!;
  return { label: brand ?? "", provider: id, protocol, base_url, model: "", timeout_s: 60 };
}

/** The select value that switches the model field to free text; not a possible model id because of the spaces. */
const OTHER_MODEL = " other ";
/** Stands for a stored key whose hint the engine cannot give. */
const MASK = "••••••••";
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

/** Saved connections start collapsed for an overview, except one that needs fixing (no key yet, or its last check failed). */
function startsExpanded(connection: AIConnection): boolean {
  return PROBE_TONE[connection.probe_status] === "danger" || (!connection.key_present && connection.probe_status !== "ok");
}

function inputFrom(connection: AIConnection): AIConnectionInput {
  const { label, provider, protocol, base_url, model, timeout_s } = connection;
  return { label, provider, protocol, base_url, model, timeout_s };
}

/**
 * The model as a dropdown with a refresh button beside it. The current model is always an option, loaded list or not;
 * "enter another ID" switches to a text input, because some gateways cannot list their models.
 */
function ModelField({ id, value, models, disabled, canLoad, onChange, onLoad }: {
  id: string; value: string; models: AIModel[] | null; disabled: boolean; canLoad: boolean; onChange(model: string): void; onLoad(): Promise<boolean>;
}) {
  const t = useT();
  const [typing, setTyping] = useState(false);
  const known = models ?? [];
  return <Field label={t("settings.aiConnections.fields.model")} htmlFor={id} help={models?.length === 0 ? t("settings.aiConnections.noModels") : undefined}>
    <div className="flex items-center gap-2">
      {typing
        ? <>
          <Input id={id} className="font-mono" required maxLength={200} spellCheck={false} autoFocus value={value} disabled={disabled}
            placeholder={t("settings.aiConnections.fields.modelPlaceholder")} onChange={(e) => onChange(e.target.value)} />
          <IconButton icon={Icons.close} label="settings.aiConnections.fields.backToList" variant="outline" disabled={disabled} onClick={() => setTyping(false)} />
        </>
        : <NativeSelect id={id} className="font-mono" required value={value} disabled={disabled}
          onChange={(e) => { if (e.target.value === OTHER_MODEL) setTyping(true); else onChange(e.target.value); }}>
          <option value="" disabled>{t("settings.aiConnections.fields.chooseModel")}</option>
          {value !== "" && !known.some((m) => m.id === value) && <option value={value}>{value}</option>}
          {known.map((m) => <option key={m.id} value={m.id}>{m.label === m.id ? m.id : `${m.label} (${m.id})`}</option>)}
          <option value={OTHER_MODEL}>{t("settings.aiConnections.fields.otherModel")}</option>
        </NativeSelect>}
      <IconButton icon={Icons.refresh} label="settings.aiConnections.loadModels" variant="outline" disabled={disabled || !canLoad}
        onClick={() => void onLoad().then((found) => { if (found) setTyping(false); })} />
    </div>
  </Field>;
}

/** The connection's single key as a list row. Keys are write-only: only a masked hint is ever shown, so there is nothing to copy. */
function KeyRow({ connection, disabled, onSave, onDelete }: { connection: AIConnection; disabled: boolean; onSave(key: string): void; onDelete(): void }) {
  const t = useT();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  return <div className="flex flex-col gap-2 border-t border-border pt-3">
    <span className="text-sm font-medium text-text-strong">{t("settings.aiConnections.key.listTitle")}</span>
    <div role="group" aria-label={t("settings.aiConnections.key.listTitle")} className="flex flex-wrap items-center gap-3 rounded-md border border-border bg-surface-2 px-3 py-2">
      <Icons.credentials aria-hidden="true" className="size-4 shrink-0 text-muted" />
      {connection.key_present
        ? <>
          <span className="text-base font-medium text-text-strong">{t("settings.aiConnections.key.rowName", { label: connection.label })}</span>
          <span className="font-mono text-base text-muted">{connection.key_hint ?? MASK}</span>
        </>
        : <span className="text-base text-muted">{t("settings.aiConnections.key.none")}</span>}
      <div className="ml-auto flex items-center gap-2">
        {!editing && <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setEditing(true)}>
          {t(connection.key_present ? "settings.aiConnections.key.replace" : "settings.aiConnections.key.add")}
        </Button>}
        {connection.key_present && <IconButton icon={Icons.delete} label="settings.aiConnections.key.delete" variant="destructive" size="sm" disabled={disabled} onClick={onDelete} />}
      </div>
    </div>
    {editing && <form onSubmit={(e) => {
      e.preventDefault();
      const key = input.current?.value;
      if (!input.current || !key || disabled) return;
      input.current.value = "";
      onSave(key);
    }}>
      <Field label={t("settings.aiConnections.key.label")} htmlFor={`${id}-key`} help={t("settings.aiConnections.key.help")}>
        <div className="flex items-center gap-2">
          <Input ref={input} id={`${id}-key`} type="password" autoComplete="off" required autoFocus spellCheck={false} aria-describedby={`${id}-key-help`} disabled={disabled}
            placeholder={t(connection.key_present ? "settings.aiConnections.key.replacePlaceholder" : "settings.aiConnections.key.pastePlaceholder")} />
          <Button type="submit" size="sm" disabled={disabled}>{t("settings.aiConnections.key.save")}</Button>
          <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setEditing(false)}>{t("common.cancel")}</Button>
        </div>
      </Field>
    </form>}
  </div>;
}

/** What the last check found, and what a check does; opened by running one. */
function CheckPanel({ connection, open, onOpenChange }: { connection: AIConnection; open: boolean; onOpenChange(open: boolean): void }) {
  const t = useT();
  return <Collapsible.Root open={open} onOpenChange={onOpenChange} className="border-t border-border pt-3">
    <Collapsible.Trigger asChild>
      <Button type="button" variant="ghost" size="sm" className="w-full justify-between">
        {t("settings.aiConnections.checkTitle")}
        {open ? <Icons.expand aria-hidden="true" /> : <Icons.forward aria-hidden="true" />}
      </Button>
    </Collapsible.Trigger>
    <Collapsible.Content className="flex flex-col gap-3 px-3 pt-2">
      <p className="text-sm text-muted">{t("settings.aiConnections.checkHelp")}</p>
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
    </Collapsible.Content>
  </Collapsible.Root>;
}

function ConnectionCard({ connection, preset = "gemini", initialError = null, open = true, onOpenChange, onSaved, onRemove }: {
  /** The saved connection, or null for a new one that starts from `preset`. */
  connection: AIConnection | null;
  preset?: Preset;
  /** Whether the form shows. Collapsing only hides it: the draft, a typed key and the model list are kept. */
  open?: boolean;
  /** Absent for a new connection, which is always open. */
  onOpenChange?(open: boolean): void;
  /** Shown from the start: why the key of a just-saved connection was not stored. */
  initialError?: ApiError | null;
  onSaved(connection: AIConnection, keyError?: ApiError): void;
  onRemove(): void;
}) {
  const api = useApi();
  const t = useT();
  const id = useId();
  const keyInput = useRef<HTMLInputElement>(null);
  const initial = connection ? inputFrom(connection) : presetInput(preset);
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<AIModel[] | null>(null);
  const [checkOpen, setCheckOpen] = useState(false);
  const [confirm, setConfirm] = useState<"key" | "connection" | null>(null);
  // The dialog fades out after `confirm` clears; keep the last kind so its copy doesn't switch while it closes.
  const [shownConfirm, setShownConfirm] = useState<"key" | "connection">("connection");
  if (confirm && confirm !== shownConfirm) setShownConfirm(confirm);
  const confirmKind = confirm ?? shownConfirm;
  const [error, setError] = useState<ApiError | null>(initialError);
  const dirty = JSON.stringify(draft) !== JSON.stringify(initial);
  // The engine drops a stored key when the address or protocol changes: this form then takes the key for the new one.
  const newEndpoint = !connection || draft.base_url.trim() !== connection.base_url || draft.protocol !== connection.protocol;

  const patch = (patch: Partial<AIConnectionInput>) => setDraft((current) => ({ ...current, ...patch }));
  const keyFailure = (e: unknown) => {
    const { status, code } = toApiError(e);
    return new ApiError(t("settings.aiConnections.key.failed"), { status, code });
  };
  const run = async (action: () => Promise<void>, credential = false): Promise<boolean> => {
    if (busy) return false;
    setBusy(true);
    setError(null);
    try {
      await action();
      return true;
    } catch (e) {
      setError(credential ? keyFailure(e) : toApiError(e));
      return false;
    } finally {
      setBusy(false);
      setConfirm(null);
    }
  };
  function submit(e: FormEvent) {
    e.preventDefault();
    if (connection && !dirty) return;
    const body = { ...draft, label: draft.label.trim(), model: draft.model.trim(), base_url: draft.base_url.trim() };
    if (!body.model || !body.label || !body.base_url) return;
    const key = newEndpoint ? keyInput.current?.value ?? "" : "";
    void run(async () => {
      const saved = await saveAIConnection(api, body, connection);
      if (keyInput.current) keyInput.current.value = "";
      if (!key) { onSaved(saved); notify(t("settings.toasts.connectionSaved", { name: saved.label })); return; }
      let withKey: AIConnection;
      try { withKey = await updateAICredential(api, saved, key); }
      catch (err) { onSaved(saved, keyFailure(err)); return; }
      onSaved(withKey);
      notify(t("settings.toasts.connectionSaved", { name: withKey.label }));
    });
  }
  const probe = () => run(async () => {
    if (!connection) return;
    const result = await probeAIConnection(api, connection.id);
    onSaved(result);
    if (result.probe_status === "ok") notify(t("settings.toasts.probeOk", { name: result.label }));
    else notify(t("settings.toasts.probeFailed", {
      name: result.label, reason: result.probe_detail ? engineText(t, result.probe_detail) : probeLabel(t, result.probe_status),
    }), "error");
  });
  async function loadModels(): Promise<boolean> {
    let found = false;
    await run(async () => {
      // Never the stored key for an address it was not saved for: the engine only gets the key typed here, if any.
      const list = newEndpoint
        ? await listDraftAIModels(api, { ...draft, base_url: draft.base_url.trim() }, keyInput.current?.value ?? "")
        : await listAIModels(api, connection.id);
      setModels(list.models);
      found = list.models.length > 0;
    });
    return found;
  }

  const toggleEnabled = (enabled: boolean) => void run(async () => {
    if (!connection) return;
    const result = await setAIConnectionEnabled(api, connection.id, enabled);
    onSaved(result);
    notify(t(isConnectionEnabled(result) ? "settings.toasts.connectionEnabled" : "settings.toasts.connectionDisabled", { name: result.label }));
  });

  const name = connection?.label ?? t("settings.aiConnections.newConnection");
  const enabled = connection ? isConnectionEnabled(connection) : true;
  const bodyId = `${id}-body`;
  return <div className={cn("flex flex-col gap-3 rounded-lg border border-border bg-surface p-4", !enabled && "bg-surface-2")} role="group" aria-label={name}>
    <div className="flex flex-wrap items-center gap-2">
      {connection && onOpenChange && <IconButton icon={open ? Icons.expand : Icons.forward} size="sm" aria-expanded={open} aria-controls={bodyId}
        label={t(open ? "settings.aiConnections.collapse" : "settings.aiConnections.expand", { label: connection.label })} onClick={() => onOpenChange(!open)} />}
      <strong className={cn("text-md font-semibold text-text-strong", !enabled && "text-muted")}>{name}</strong>
      {connection && <>
        <StatusBadge tone={PROBE_TONE[connection.probe_status] ?? "neutral"}>{probeLabel(t, connection.probe_status)}</StatusBadge>
        <StatusBadge tone={connection.key_present ? "ok" : "warn"}>{t(connection.key_present ? "settings.aiConnections.keySaved" : "settings.aiConnections.noKey")}</StatusBadge>
        {dirty && <StatusBadge tone="warn">{t("settings.aiConnections.unsaved")}</StatusBadge>}
      </>}
      {busy && <span role="status" className="text-sm text-muted">{t("settings.aiConnections.working")}</span>}
      <div className="ml-auto flex items-center gap-2">
        {connection
          ? <>
            <label className="flex items-center gap-2 text-sm text-text">
              <Switch size="sm" checked={enabled} disabled={busy} aria-label={t("settings.aiConnections.enabledLabel", { label: connection.label })}
                onCheckedChange={toggleEnabled} />
              <span aria-hidden="true">{t(enabled ? "settings.aiConnections.enabled" : "settings.aiConnections.disabled")}</span>
            </label>
            <IconButton icon={Icons.testConnection} label="settings.aiConnections.check" variant="outline" size="sm" disabled={dirty || busy}
              disabledReason={dirty ? t("settings.aiConnections.saveFirst") : null}
              onClick={() => { setCheckOpen(true); onOpenChange?.(true); void probe(); }} />
            <IconButton icon={Icons.delete} label="settings.aiConnections.remove" variant="destructive" size="sm" disabled={busy} onClick={() => setConfirm("connection")} />
          </>
          : <IconButton icon={Icons.close} label="common.discard" size="sm" disabled={busy} onClick={onRemove} />}
      </div>
    </div>
    {connection && <p className="-mt-1 text-sm text-muted">
      {t(PROTOCOL_LABEL[connection.protocol])} · <span className="font-mono">{connection.model}</span>
      {!enabled && <> · {t("settings.aiConnections.offHint")}</>}
      {!open && connection.probe_detail && <span className="block text-danger">{engineText(t, connection.probe_detail)}</span>}
    </p>}
    <div id={bodyId} hidden={!open} className={cn("flex flex-col gap-3", !open && "hidden")}>
    <form className="flex flex-col gap-3" onSubmit={submit}>
      <FieldPair>
        <Field label={t("settings.aiConnections.fields.name")} htmlFor={`${id}-name`}>
          <Input id={`${id}-name`} required maxLength={120} value={draft.label} disabled={busy} onChange={(e) => patch({ label: e.target.value })} />
        </Field>
        <Field label={t("settings.aiConnections.fields.protocol")} htmlFor={`${id}-protocol`}>
          <NativeSelect id={`${id}-protocol`} value={draft.protocol} disabled={busy} onChange={(e) => {
            const protocol = e.target.value as AIProtocol;
            patch({ protocol, ...(STANDARD_URLS.includes(draft.base_url.trim()) ? { base_url: standardUrl(protocol, draft.provider) } : {}) });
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
      {newEndpoint && <Field label={t("settings.aiConnections.key.label")} htmlFor={`${id}-new-key`} help={t(connection ? "settings.aiConnections.reenterKey" : "settings.aiConnections.key.help")}>
        <Input ref={keyInput} id={`${id}-new-key`} type="password" autoComplete="off" spellCheck={false} aria-describedby={`${id}-new-key-help`} disabled={busy}
          placeholder={t("settings.aiConnections.key.pastePlaceholder")} />
      </Field>}
      <FieldPair>
        <ModelField id={`${id}-model`} value={draft.model} models={models} disabled={busy} canLoad={draft.base_url.trim() !== ""} onChange={(model) => patch({ model })} onLoad={loadModels} />
        <Field label={t("settings.aiConnections.fields.timeout")} htmlFor={`${id}-timeout`}>
          <Input id={`${id}-timeout`} type="number" min={1} max={300} step="any" required value={draft.timeout_s || ""} disabled={busy}
            onChange={(e) => patch({ timeout_s: Number(e.target.value) })} />
        </Field>
      </FieldPair>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" disabled={busy || (!!connection && !dirty)}>{t(connection ? "settings.aiConnections.save" : "settings.aiConnections.create")}</Button>
        {dirty && connection && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => {
          setDraft(initial); setModels(null); setError(null);
        }}>{t("settings.aiConnections.discardChanges")}</Button>}
      </div>
      {connection?.probe_detail && <p className="text-sm text-danger" role="alert">{engineText(t, connection.probe_detail)}</p>}
    </form>
    {connection && !newEndpoint && <KeyRow connection={connection} disabled={dirty || busy} onDelete={() => setConfirm("key")}
      onSave={(key) => void run(async () => {
        onSaved(await updateAICredential(api, connection, key)); notify(t("settings.toasts.keySaved"));
      }, true)} />}
    {connection && <CheckPanel connection={connection} open={checkOpen} onOpenChange={setCheckOpen} />}
    </div>
    <ErrorBanner error={error} onDismiss={() => setError(null)} />
    {connection && <>
      <ConfirmDialog open={confirm !== null}
        title={t(confirmKind === "key" ? "settings.aiConnections.key.deleteTitle" : "settings.aiConnections.removeTitle")}
        message={confirmKind === "key" ? t("settings.aiConnections.key.deleteMessage", { label: connection.label }) : t("settings.aiConnections.removeMessage", { label: connection.label })}
        confirmLabel={t(confirmKind === "key" ? "settings.aiConnections.key.delete" : "settings.aiConnections.remove")} pending={busy}
        onCancel={() => setConfirm(null)} onConfirm={() => {
          if (confirm === "key") void run(async () => {
            onSaved(await updateAICredential(api, connection, null)); notify(t("settings.toasts.keyRemoved"));
          }, true);
          else void run(async () => { await deleteAIConnection(api, connection); onRemove();
            notify(t("settings.toasts.connectionDeleted", { name: connection.label })); });
        }}
      />
    </>}
  </div>;
}

export function AIConnectionsSection() {
  const api = useApi();
  const t = useT();
  const generation = useGeneration();
  const connections = useResource(() => listAIConnections(api), [api, generation]);
  const [adding, setAdding] = useState<Preset | null>(null);
  // Saving remounts the card (its key holds the revision), so a failed key save is handed to the new card from here.
  const [keyError, setKeyError] = useState<{ id: string; error: ApiError } | null>(null);
  // Per-connection open/closed, kept here so a save (which remounts the card) does not fold it. Unset: startsExpanded.
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const list = connections.data?.connections ?? [];
  const isOpen = (connection: AIConnection) => expanded[connection.id] ?? startsExpanded(connection);
  const setAll = (open: boolean) => setExpanded(Object.fromEntries(list.map((c) => [c.id, open])));
  const adopt = (saved: AIConnection, error?: ApiError) => {
    setKeyError(error ? { id: saved.id, error } : null);
    // Pin how the card looks now: a saved key or a passing check must not fold the card being worked on.
    const before = list.find((c) => c.id === saved.id);
    setExpanded((current) => saved.id in current ? current : { ...current, [saved.id]: before ? startsExpanded(before) : true });
    connections.setData((previous) => {
      const current = previous?.connections ?? [];
      if (current.some((c) => c.id === saved.id)) return { connections: current.map((c) => c.id === saved.id ? saved : c) };
      return { connections: [...current, saved] };
    });
  };
  return <Section icon={Icons.ai} title={t("settings.aiConnections.title")}>
    <p className="text-base text-muted">{t("settings.aiConnections.description")}</p>
    <ErrorBanner error={connections.error} onRetry={() => void connections.reload()} />
    {connections.loading && <LoadingState label={t("settings.aiConnections.loading")} />}
    {connections.data && <>
      {list.length > 1 && <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" disabled={list.every(isOpen)} onClick={() => setAll(true)}>{t("settings.aiConnections.expandAll")}</Button>
        <Button type="button" variant="ghost" size="sm" disabled={!list.some(isOpen)} onClick={() => setAll(false)}>{t("settings.aiConnections.collapseAll")}</Button>
      </div>}
      {connections.data.connections.map((connection) => <ConnectionCard key={`${generation}:${connection.id}:${connection.revision}`}
        open={isOpen(connection)} onOpenChange={(open) => setExpanded((current) => ({ ...current, [connection.id]: open }))}
        connection={connection} initialError={keyError?.id === connection.id ? keyError.error : null} onSaved={adopt} onRemove={() => connections.setData((previous) => ({
          connections: (previous?.connections ?? []).filter((c) => c.id !== connection.id),
        }))} />)}
      {adding && <ConnectionCard key={`${generation}:${adding}`} connection={null} preset={adding} onSaved={(saved, error) => {
        // A connection just added stays open, so its key and check are at hand.
        setExpanded((current) => ({ ...current, [saved.id]: true })); adopt(saved, error); setAdding(null);
      }} onRemove={() => setAdding(null)} />}
      {!adding && <div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button type="button" variant="outline"><Icons.add aria-hidden="true" />{t("settings.aiConnections.add")}<Icons.expand aria-hidden="true" /></Button></DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            {PRESETS.map(({ id, brand }) => <DropdownMenuItem key={id} onSelect={() => setAdding(id)}>{brand ?? t("settings.aiConnections.customPreset")}</DropdownMenuItem>)}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>}
    </>}
  </Section>;
}
