import { useEffect, useState, type ReactNode } from "react";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { Button } from "@/components/ui/button";
import { hasMessage, useT, type T } from "@/i18n";
import { errorMessage } from "@/i18n/engine";
import type { components } from "@/lib/api/schema";
import { useConnectionStore } from "@/lib/connection-store";
import { toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";

type GpuStatus = components["schemas"]["GpuStatus"];
type GpuDevice = components["schemas"]["GpuDevice"];
type GpuPackStatus = components["schemas"]["GpuPackStatus"];

/** An engine enum value through `<namespace>.<value>`; a value the catalogue does not know shows as received. */
function label(t: T, namespace: string, value: string): string {
  const key: string = `${namespace}.${value}`;
  return hasMessage(key) ? t(key) : value;
}

function Device({ t, device }: { t: T; device: GpuDevice }) {
  return (
    <>
      {label(t, "diagnostics.gpuDevice", device.device)}
      {/* The engine's reason (e.g. which DLL is missing) is shown as received, like other probe details. */}
      {device.detail && <span className="block text-sm text-muted">{device.detail}</span>}
    </>
  );
}

/** Which device OCR and speech recognition use, and the on-demand NVIDIA GPU pack (Windows). */
export function GpuAccelerationSection({ gpu, onPackSettled }: { gpu: GpuStatus; onPackSettled: () => void }) {
  const t = useT();
  const api = useConnectionStore((s) => s.api);
  const [pack, setPack] = useState<GpuPackStatus>(gpu.cuda_pack);
  const [busy, setBusy] = useState(false);
  useEffect(() => setPack(gpu.cuda_pack), [gpu.cuda_pack]);
  const installing = pack.status === "installing";
  useEffect(() => {
    if (!installing || !api) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const status = await api.get<GpuPackStatus>("/gpu-pack");
        if (!active) return;
        setPack(status);
        if (status.status !== "installing") {
          onPackSettled();
          return;
        }
      } catch {
        // A transient request failure leaves the installation running on the engine.
      }
      if (active) timer = setTimeout(() => void poll(), 3000);
    };
    timer = setTimeout(() => void poll(), 3000);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [installing, api, onPackSettled]);
  async function install() {
    if (busy || !api) return;
    setBusy(true);
    try {
      const status = await api.post<GpuPackStatus>("/gpu-pack/install");
      setPack(status);
      if (status.status !== "installing") onPackSettled();
    } catch (e) {
      const err = toApiError(e);
      notify(errorMessage(t, err.code, err.message), "error");
    } finally {
      setBusy(false);
    }
  }
  async function reenableDirectml() {
    if (busy || !api) return;
    setBusy(true);
    try {
      await api.post("/gpu/directml/reset");
      onPackSettled();
    } catch (e) {
      const err = toApiError(e);
      notify(errorMessage(t, err.code, err.message), "error");
    } finally {
      setBusy(false);
    }
  }
  const rows: [string, ReactNode][] = [
    [t("diagnostics.fields.nvidiaGpu"), gpu.nvidia_gpu ?? t("common.screens.none")],
    [
      t("diagnostics.fields.ocrDevice"),
      <>
        <Device t={t} device={gpu.ocr} />
        {/* The crash guard turned DirectML off; an environment switch cannot be undone here. */}
        {gpu.ocr_directml_disabled && !gpu.ocr_directml_disabled.startsWith("FRAMEFLOW_FORCE_CPU_OCR") && (
          <span className="mt-2 flex flex-col items-start gap-1">
            <Button type="button" variant="outline" disabled={busy} onClick={() => void reenableDirectml()}>
              {t("diagnostics.directml.reenable")}
            </Button>
            <span className="text-sm text-muted">{t("diagnostics.directml.hint")}</span>
          </span>
        )}
      </>,
    ],
    [t("diagnostics.fields.asrDevice"), <Device t={t} device={gpu.asr} />],
  ];
  if (pack.offered || pack.status === "ready" || installing) {
    const canInstall = pack.offered && (pack.status === "not_installed" || pack.status === "failed");
    rows.push([
      t("diagnostics.fields.gpuPack"),
      <>
        {label(t, "diagnostics.gpuPack", pack.status)}
        {pack.detail && <span className="block text-sm break-words text-muted">{pack.detail}</span>}
        {canInstall && (
          <span className="mt-2 flex flex-col items-start gap-1">
            <Button type="button" variant="outline" disabled={busy} onClick={() => void install()}>
              <Icons.download aria-hidden="true" />
              {t(pack.status === "failed" ? "diagnostics.gpuPack.retry" : "diagnostics.gpuPack.install")}
            </Button>
            <span className="text-sm text-muted">{t("diagnostics.gpuPack.hint")}</span>
          </span>
        )}
      </>,
    ]);
  }
  return (
    <Section icon={Icons.hardware} title={t("diagnostics.sections.gpu")}>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([name, value]) => (
          <div key={name} className="flex min-w-0 flex-col gap-1">
            <dt className="text-sm text-muted">{name}</dt>
            <dd className="m-0 text-base break-words text-text">{value}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}
