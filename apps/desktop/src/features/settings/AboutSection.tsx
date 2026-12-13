import { useApi, useGeneration } from "@/lib/api/context";
import type { BackendAvailability, CapabilitiesResponse } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { getHealth } from "./api";

const NA = "Not available";
const AVAILABILITY: Record<BackendAvailability["status"], string> = { available: "Available", unavailable: "Unavailable", unverified: "Not yet checked" };
function backend(b: BackendAvailability | undefined): string {
  return b ? `${AVAILABILITY[b.status] ?? b.status}${b.backend ? ` · ${b.backend}` : ""}` : NA;
}
function Row({ title, value }: { title: string; value: string | null | undefined }) {
  return <div className="setting-row"><div><h3>{title}</h3></div><span>{value ?? NA}</span></div>;
}

/** Engine versions and backends (GET /health), plus this computer (GET /capabilities, failure tolerated). */
export function AboutSection() {
  const api = useApi();
  const generation = useGeneration();
  const health = useResource(() => getHealth(api), [api, generation]);
  const caps = useResource(() => api.get<CapabilitiesResponse>("/capabilities").catch(() => null), [api, generation]);
  const h = health.data;
  const c = caps.data ?? null;
  return <section className="settings-section" id="settings-about" aria-labelledby="settings-about-title">
    <h2 id="settings-about-title">About</h2>
    <ErrorBanner error={health.error} onRetry={() => void health.reload()} />
    <Row title="FrameFlow" value={h?.app_version} />
    <Row title="Engine API" value={h ? String(h.api_version) : null} />
    <Row title="FFmpeg" value={h?.ffmpeg_version} />
    <Row title="yt-dlp" value={h?.ytdlp_version} />
    <Row title="Text recognition (OCR)" value={h ? backend(h.ocr) : null} />
    <Row title="Speech recognition (ASR)" value={h ? backend(h.asr) : null} />
    <Row title="Voice / music separation" value={h ? backend(h.separation) : null} />
    <Row title="Video encoder" value={h?.selected_encoder} />
    <Row title="Computer" value={c ? `${c.platform} · ${c.architecture} · ${c.cpu_count} cores · ${(c.ram_bytes / 1024 ** 3).toFixed(1)} GB` : null} />
  </section>;
}
