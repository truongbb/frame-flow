import { useApi, useGeneration } from "@/lib/api/context";
import type { CapabilitiesResponse, HealthResponse } from "@/lib/api/types";
import { useResource } from "@/lib/use-resource";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";

function SettingRow({ title, detail, value }: { title: string; detail: string; value: string }) {
  return <div className="setting-row"><div><h3>{title}</h3>{detail && <p>{detail}</p>}</div><span>{value}</span></div>;
}
/** Engine and computer status carried over from the M1 shell. Provider, cookie, tool and model settings (M6 Task 12) are deferred. */
export function SettingsPlaceholder() {
  const api = useApi();
  const generation = useGeneration();
  const res = useResource(async () => {
    const [health, capabilities] = await Promise.all([api.get<HealthResponse>("/health"), api.get<CapabilitiesResponse>("/capabilities")]);
    return { health, capabilities };
  }, [api, generation]);
  const health = res.data?.health ?? null;
  const caps = res.data?.capabilities ?? null;
  const na = "Not available";
  return <>
    <div className="page-heading"><div><div className="eyebrow">MAKE IT YOURS</div><h1>Settings</h1><p>Engine status for this computer. Provider, cookie, download tool and model settings are coming soon.</p></div></div>
    <ErrorBanner error={res.error} onRetry={() => void res.reload()} />
    <section className="settings-section"><h2>About</h2>
      <SettingRow title="Versions" detail="Application · API" value={health ? `${health.app_version} · API ${health.api_version}` : na} />
      <SettingRow title="FFmpeg" detail="" value={health?.ffmpeg_version ?? na} />
      <SettingRow title="yt-dlp" detail="" value={health?.ytdlp_version ?? na} />
      <SettingRow title="Text recognition (OCR)" detail="" value={health ? `${health.ocr.status}${health.ocr.backend ? ` · ${health.ocr.backend}` : ""}` : na} />
      <SettingRow title="Speech recognition (ASR)" detail="" value={health ? `${health.asr.status}${health.asr.backend ? ` · ${health.asr.backend}` : ""}` : na} />
      <SettingRow title="Audio separation" detail="" value={health ? `${health.separation.status}${health.separation.backend ? ` · ${health.separation.backend}` : ""}` : na} />
      <SettingRow title="Video encoder" detail="" value={health?.selected_encoder ?? na} />
    </section>
    <section className="settings-section"><h2>Computer</h2>
      <SettingRow title="Platform" detail="Reported by the local engine." value={caps ? `${caps.platform} · ${caps.architecture}` : na} />
      <SettingRow title="Resources" detail="Logical processors · installed memory" value={caps ? `${caps.cpu_count} cores · ${(caps.ram_bytes / 1024 ** 3).toFixed(1)} GB` : na} />
    </section>
  </>;
}
