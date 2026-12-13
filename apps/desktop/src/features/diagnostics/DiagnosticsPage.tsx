import { useEffect, useState } from "react";
import { useConnectionStore } from "@/lib/connection-store";
import { useBridges } from "@/app/providers";
import {
  loadDiagnostics,
  diagnosticsReportText,
  type DiagnosticsSnapshot,
} from "./loadDiagnostics";
import { ModelsDirSetting } from "./ModelsDirSetting";
import { sortIssues } from "./issues";
export function DiagnosticsPage() {
  const api = useConnectionStore((s) => s.api);
  const sidecar = useConnectionStore((s) => s.sidecar);
  const { sidecar: bridge } = useBridges();
  const [snapshot, setSnapshot] = useState<DiagnosticsSnapshot | null>(null);
  useEffect(() => {
    let current = true;
    void loadDiagnostics(api, sidecar).then((v) => {
      if (current) setSnapshot(v);
    });
    return () => {
      current = false;
    };
  }, [api, sidecar]);
  const health = snapshot?.health?.ok ? snapshot.health.value : null;
  const caps = snapshot?.capabilities?.ok ? snapshot.capabilities.value : null;
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">TROUBLESHOOTING</div>
          <h1>Diagnostics</h1>
        </div>
      </div>
      <section className="settings-section">
        <h2>Local engine</h2>
        <p>{sidecar.state}</p>
        {sidecar.state === "unavailable" && (
          <>
            <p>{sidecar.reason}</p>
            {sidecar.exit_code !== null && <p>Exit code {sidecar.exit_code}</p>}
            <pre>{sidecar.stderr_tail.slice(-50).join("\n")}</pre>
          </>
        )}
        <button
          type="button"
          className="button secondary"
          onClick={() => void bridge.restart()}
        >
          Restart engine
        </button>
      </section>
      {caps && (
        <section className="settings-section">
          <h2>Issues</h2>
          <ul>
            {sortIssues(caps.issues).map((i) => (
              <li
                key={i.code}
                data-code={i.code}
                aria-label={`Issue ${i.code}`}
              >
                <span className="chip">{i.severity}</span>
                <strong>{i.summary}</strong>
                <p>{i.action}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
      {health && (
        <>
          <section className="settings-section">
            <h2>Runtime</h2>
            <pre>{JSON.stringify(health.runtime, null, 2)}</pre>
          </section>
          <section className="settings-section">
            <h2>Tools</h2>
            <p>
              FFmpeg {health.ffmpeg_version} · {health.ffmpeg_source} ·{" "}
              {health.ffmpeg_integrity}
            </p>
            <p>yt-dlp {health.ytdlp_version}</p>
          </section>
          <section className="settings-section">
            <h2>Backends</h2>
            <pre>
              {JSON.stringify(
                {
                  ocr: health.ocr,
                  asr: health.asr,
                  separation: health.separation,
                },
                null,
                2,
              )}
            </pre>
            <p>{health.selected_encoder}</p>
          </section>
        </>
      )}
      {caps && (
        <section className="settings-section">
          <h2>Hardware</h2>
          <pre>
            {JSON.stringify(
              {
                platform: caps.platform,
                architecture: caps.architecture,
                cpu_count: caps.cpu_count,
                ram_bytes: caps.ram_bytes,
                cuda: caps.cuda,
                metal: caps.metal,
                videotoolbox: caps.videotoolbox,
              },
              null,
              2,
            )}
          </pre>
        </section>
      )}
      {snapshot?.health && !snapshot.health.ok && (
        <p role="alert">
          {snapshot.health.error.message} {snapshot.health.error.diagnosticId}
        </p>
      )}
      {snapshot?.capabilities && !snapshot.capabilities.ok && (
        <p role="alert">
          {snapshot.capabilities.error.message}{" "}
          {snapshot.capabilities.error.diagnosticId}
        </p>
      )}
      <ModelsDirSetting />
      <section className="settings-section">
        <h2>Logs</h2>
        <p>Application data / logs / sidecar.log</p>
        <p>Application data / logs / sidecar-stderr.log</p>
      </section>
      <button
        type="button"
        className="button secondary"
        disabled={!snapshot}
        onClick={() => {
          if (snapshot)
            void navigator.clipboard.writeText(diagnosticsReportText(snapshot));
        }}
      >
        Copy report
      </button>
    </>
  );
}
