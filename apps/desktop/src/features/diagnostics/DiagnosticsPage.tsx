import { useCallback, useEffect, useId, useState, type ReactNode } from "react";
import { Icons, type LucideIcon } from "@/components/app/icons";
import { PageHeader } from "@/components/app/PageHeader";
import { Section } from "@/components/app/Section";
import { StatusBadge, type StatusBadgeProps } from "@/components/app/StatusBadge";
import { Button } from "@/components/ui/button";
import { RestartEngineButton } from "@/app/SidecarGate";
import { hasMessage, useLocale, useT, type T } from "@/i18n";
import { diagnosticText } from "@/i18n/engine";
import { formatBytes } from "@/i18n/format";
import type { components } from "@/lib/api/schema";
import { useConnectionStore } from "@/lib/connection-store";
import type { SidecarState } from "@/lib/sidecar";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { notify } from "@/lib/ui/notifications";
import {
  loadDiagnostics,
  diagnosticsReportText,
  type DiagnosticsSnapshot,
} from "./loadDiagnostics";
import { GpuAccelerationSection } from "./GpuAccelerationSection";
import { ModelsDirSetting } from "./ModelsDirSetting";
import { issueAction, issueDetail, sortIssues } from "./issues";

type Issue = components["schemas"]["DiagnosticIssue"];
type Probe = components["schemas"]["ProbeResult"];
type Backend = components["schemas"]["BackendAvailability"];
type Tone = StatusBadgeProps["tone"];

const ENGINE_TONE: Record<SidecarState["state"], Tone> = {
  ready: "ok",
  starting: "info",
  unavailable: "danger",
  incompatible: "danger",
  shutting_down: "neutral",
};
const SEVERITY: Record<string, { tone: Tone; icon: LucideIcon }> = {
  error: { tone: "danger", icon: Icons.error },
  warning: { tone: "warn", icon: Icons.warning },
  info: { tone: "info", icon: Icons.info },
};
/** A severity the engine adds later still renders, as a neutral badge with its raw text. */
const UNKNOWN_SEVERITY = { tone: "neutral", icon: Icons.info } as const;

/** An engine enum value through `<namespace>.<value>`; a value the catalogue does not know shows as received. */
function enumLabel(t: T, namespace: string, value: string): string {
  const key = `${namespace}.${value}`;
  return hasMessage(key) ? t(key) : value;
}

/** A key/value list of engine facts. */
function Facts({ rows }: { rows: [label: string, value: ReactNode][] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
      {rows.map(([label, value]) => (
        <div key={label} className="flex min-w-0 flex-col gap-1">
          <dt className="text-sm text-muted">{label}</dt>
          <dd className="m-0 text-base break-words text-text">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A probe or backend status, with the backend's name and the engine's detail as received. */
function Availability({ t, probe }: { t: T; probe: Probe | Backend }) {
  const backend = "backend" in probe ? probe.backend : null;
  return (
    <>
      {[enumLabel(t, "diagnostics.probe", probe.status), backend].filter(Boolean).join(" · ")}
      {probe.detail && <span className="block text-sm text-muted">{probe.detail}</span>}
    </>
  );
}

function IssueRow({ t, issue }: { t: T; issue: Issue }) {
  const severity = Object.hasOwn(SEVERITY, issue.severity) ? SEVERITY[issue.severity] : UNKNOWN_SEVERITY;
  const detail = issueDetail(issue);
  return (
    <li data-code={issue.code} className="flex flex-col gap-1 rounded-md border border-border bg-surface-2 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge tone={severity.tone} icon={severity.icon}>{enumLabel(t, "diagnostics.severity", issue.severity)}</StatusBadge>
        <span className="font-medium text-text-strong">{diagnosticText(t, issue.code, issue.summary)}</span>
      </div>
      <p className="text-sm text-muted">{issueAction(t, issue.code, issue.action)}</p>
      {detail !== null && (
        <p data-slot="issue-detail" className="text-sm break-words text-muted">
          <span className="sr-only">{t("diagnostics.issueDetail")}: </span>
          {detail}
        </p>
      )}
    </li>
  );
}

export function DiagnosticsPage() {
  const t = useT();
  const { locale } = useLocale();
  const api = useConnectionStore((s) => s.api);
  const sidecar = useConnectionStore((s) => s.sidecar);
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null);
  const [refresh, setRefresh] = useState(0);
  const refreshDiagnostics = useCallback(() => setRefresh((current) => current + 1), []);
  const stderrLabelId = useId();
  useEffect(() => {
    let current = true;
    void loadDiagnostics(api, sidecar).then((v) => {
      if (current) setSnapshot(v);
    });
    return () => {
      current = false;
    };
  }, [api, sidecar, refresh]);
  const health = snapshot?.health?.ok ? snapshot.health.value : null;
  const caps = snapshot?.capabilities?.ok ? snapshot.capabilities.value : null;
  const none = t("common.screens.none");
  const copyReport = async () => {
    if (!snapshot) return;
    try {
      await navigator.clipboard.writeText(diagnosticsReportText(snapshot));
      notify(t("diagnostics.page.copied"), "success");
    } catch (error) {
      notify(String(error), "error");
    }
  };
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={t("diagnostics.page.title")}
        description={t("diagnostics.page.eyebrow")}
        actions={
          <Button type="button" variant="outline" disabled={!snapshot} onClick={() => void copyReport()}>
            <Icons.copy aria-hidden="true" />
            {t("diagnostics.page.copyReport")}
          </Button>
        }
      />
      {snapshot?.health && !snapshot.health.ok && <ErrorBanner error={snapshot.health.error} />}
      {snapshot?.capabilities && !snapshot.capabilities.ok && <ErrorBanner error={snapshot.capabilities.error} />}
      <Section icon={Icons.engine} title={t("diagnostics.sections.engine")} actions={<RestartEngineButton />}>
        <div>
          <StatusBadge tone={ENGINE_TONE[sidecar.state]}>{enumLabel(t, "diagnostics.engineState", sidecar.state)}</StatusBadge>
        </div>
        {sidecar.state === "unavailable" && (
          <>
            <p className="text-base break-words text-text">{sidecar.reason}</p>
            {sidecar.exit_code !== null && (
              <p className="text-sm text-muted">{t("diagnostics.engine.exitCode", { code: sidecar.exit_code })}</p>
            )}
            {sidecar.stderr_tail.length > 0 && (
              <div className="flex flex-col gap-1">
                <p id={stderrLabelId} className="text-sm text-muted">{t("diagnostics.engine.stderr")}</p>
                {/* Focusable so keyboard users can scroll long output. */}
                <pre role="region" aria-labelledby={stderrLabelId} tabIndex={0} className="max-h-60 overflow-auto rounded-md border border-border bg-surface-2 p-3 font-mono text-xs whitespace-pre-wrap text-text">
                  {sidecar.stderr_tail.slice(-50).join("\n")}
                </pre>
              </div>
            )}
          </>
        )}
      </Section>
      {caps && (
        <Section icon={Icons.warning} title={t("diagnostics.sections.issues")}>
          <ul aria-label={t("diagnostics.sections.issues")} className="flex flex-col gap-2">
            {/* A code can repeat (one LOCAL_PROVIDER_UNAVAILABLE per local provider); the summary names the provider. */}
            {sortIssues(caps.issues).map((issue) => <IssueRow key={`${issue.code}:${issue.summary}`} t={t} issue={issue} />)}
          </ul>
        </Section>
      )}
      {health && (
        <>
          <Section icon={Icons.runtime} title={t("diagnostics.sections.runtime")}>
            <Facts
              rows={[
                [t("diagnostics.fields.mechanism"), health.runtime.mechanism],
                [t("diagnostics.fields.pythonVersion"), health.runtime.python_version],
                [t("diagnostics.fields.executable"), <code className="font-mono text-sm break-all">{health.runtime.executable}</code>],
                [t("diagnostics.fields.utf8Mode"), t(health.runtime.utf8_mode ? "diagnostics.fields.yes" : "diagnostics.fields.no")],
              ]}
            />
          </Section>
          <Section icon={Icons.tools} title={t("diagnostics.sections.tools")}>
            <Facts
              rows={[
                [t("diagnostics.fields.ffmpeg"), health.ffmpeg_version ?? none],
                [t("diagnostics.fields.ffmpegSource"), enumLabel(t, "diagnostics.ffmpegSource", health.ffmpeg_source)],
                [t("diagnostics.fields.ffmpegIntegrity"), enumLabel(t, "diagnostics.ffmpegIntegrity", health.ffmpeg_integrity)],
                [t("diagnostics.fields.ytdlp"), health.ytdlp_version ?? none],
              ]}
            />
          </Section>
          <Section icon={Icons.models} title={t("diagnostics.sections.backends")}>
            <Facts
              rows={[
                [t("diagnostics.fields.ocr"), <Availability t={t} probe={health.ocr} />],
                [t("diagnostics.fields.asr"), <Availability t={t} probe={health.asr} />],
                [t("diagnostics.fields.separation"), <Availability t={t} probe={health.separation} />],
                [t("diagnostics.fields.encoder"), health.selected_encoder ?? none],
              ]}
            />
          </Section>
        </>
      )}
      {caps && (
        <Section icon={Icons.hardware} title={t("diagnostics.sections.hardware")}>
          <Facts
            rows={[
              [t("diagnostics.fields.platform"), caps.platform],
              [t("diagnostics.fields.architecture"), caps.architecture],
              [t("diagnostics.fields.cpuCount"), new Intl.NumberFormat(locale).format(caps.cpu_count)],
              [t("diagnostics.fields.ram"), formatBytes(caps.ram_bytes, locale)],
              // The DISK_SPACE_LOW summary carries this number, which its translated text does not.
              [t("diagnostics.fields.freeDisk"), formatBytes(caps.free_disk_bytes, locale)],
              [t("diagnostics.fields.cuda"), <Availability t={t} probe={caps.cuda} />],
              [t("diagnostics.fields.metal"), <Availability t={t} probe={caps.metal} />],
              [t("diagnostics.fields.videotoolbox"), <Availability t={t} probe={caps.videotoolbox} />],
            ]}
          />
        </Section>
      )}
      {caps?.gpu && <GpuAccelerationSection gpu={caps.gpu} onPackSettled={refreshDiagnostics} />}
      <ModelsDirSetting />
      <Section icon={Icons.logs} title={t("diagnostics.sections.logs")}>
        <ul className="flex flex-col gap-1">
          <li><code className="font-mono text-sm break-all">{t("diagnostics.logs.sidecar")}</code></li>
          <li><code className="font-mono text-sm break-all">{t("diagnostics.logs.sidecarStderr")}</code></li>
        </ul>
      </Section>
    </div>
  );
}
