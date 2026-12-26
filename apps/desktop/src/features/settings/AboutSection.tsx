import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { useLocale, useT, type MessageKey, type T } from "@/i18n";
import { formatBytes } from "@/i18n/format";
import { useApi, useGeneration } from "@/lib/api/context";
import type { BackendAvailability, CapabilitiesResponse } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { getHealth } from "./api";
import { UpdateSection } from "./UpdateSection";

const AVAILABILITY: Record<BackendAvailability["status"], MessageKey> = {
  available: "settings.about.availability.available",
  unavailable: "settings.about.availability.unavailable",
  unverified: "settings.about.availability.unverified",
};
function backend(t: T, b: BackendAvailability | undefined): string | null {
  if (!b) return null;
  // An unknown engine status is shown as received.
  const status = Object.prototype.hasOwnProperty.call(AVAILABILITY, b.status) ? t(AVAILABILITY[b.status]) : b.status;
  return b.backend ? t("settings.about.backend", { status, backend: b.backend }) : status;
}

/** Engine versions and backends (GET /health), plus this computer (GET /capabilities, failure tolerated). */
export function AboutSection() {
  const t = useT();
  const { locale } = useLocale();
  const api = useApi();
  const generation = useGeneration();
  const health = useResource(() => getHealth(api), [api, generation]);
  const caps = useResource(() => api.get<CapabilitiesResponse>("/capabilities").catch(() => null), [api, generation]);
  const h = health.data;
  const c = caps.data ?? null;
  // Product names (FrameFlow, FFmpeg, yt-dlp) are data, not copy.
  const rows: [string, string | null | undefined][] = [
    ["FrameFlow", h?.app_version],
    [t("settings.about.rows.engineApi"), h ? String(h.api_version) : null],
    ["FFmpeg", h?.ffmpeg_version],
    ["yt-dlp", h?.ytdlp_version],
    [t("settings.about.rows.ocr"), h ? backend(t, h.ocr) : null],
    [t("settings.about.rows.asr"), h ? backend(t, h.asr) : null],
    [t("settings.about.rows.separation"), h ? backend(t, h.separation) : null],
    [t("settings.about.rows.encoder"), h?.selected_encoder],
    [t("settings.about.rows.computer"), c ? t("settings.about.computer", { platform: c.platform, arch: c.architecture, cores: c.cpu_count, ram: formatBytes(c.ram_bytes, locale) }) : null],
  ];
  return <div className="flex flex-col gap-4"><Section icon={Icons.info} title={t("settings.about.title")}>
    <ErrorBanner error={health.error} onRetry={() => void health.reload()} />
    <dl className="flex flex-col divide-y divide-border">
      {rows.map(([term, value]) => <div key={term} className="grid grid-cols-3 gap-4 py-2">
        <dt className="text-sm text-muted">{term}</dt>
        <dd className="col-span-2 text-base text-text">{value ?? t("settings.about.notAvailable")}</dd>
      </div>)}
    </dl>
  </Section><UpdateSection /></div>;
}
