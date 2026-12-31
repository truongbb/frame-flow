import { useState, type ReactNode } from "react";
import { useNative } from "@/app/providers";
import { Icons } from "@/components/app/icons";
import { IconButton } from "@/components/app/IconButton";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { platformLabel } from "@/features/sources/labels";
import { useT, useLocale } from "@/i18n";
import { formatBytes, formatDurationMs, formatUtc } from "@/i18n/format";
import { useMediaUrl } from "@/lib/media-url";
import { notify } from "@/lib/ui/notifications";
import { useStudio, useStudioContext } from "./StudioContext";

const WEB_LINK = /^https?:\/\//i;

/** The folder that holds the downloaded video, relative to the project; null before the download. */
function videoFolder(sourcePath: string | null | undefined): string | null {
  if (!sourcePath) return null;
  const cut = sourcePath.lastIndexOf("/");
  return cut > 0 ? sourcePath.slice(0, cut) : null;
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-3 gap-x-3 text-sm">
      <dt className="text-muted">{label}</dt>
      <dd className="col-span-2 m-0 min-w-0 break-words text-text">{children}</dd>
    </div>
  );
}

/** The "i" at the end of the studio breadcrumb: what the video is, where it came from and where its files are. */
export function VideoInfoButton() {
  const t = useT();
  const { locale } = useLocale();
  const native = useNative();
  const { projectId } = useStudioContext();
  const detail = useStudio((s) => s.detail);
  const [open, setOpen] = useState(false);
  const thumbnail = useMediaUrl(projectId, open ? detail?.thumbnail_artifact_id ?? null : null);
  if (!detail) return null;
  const { source } = detail;
  const folder = videoFolder(source.source_path);
  const isLink = WEB_LINK.test(source.source_ref);
  const fileName = source.source_path?.split("/").pop() ?? null;
  const dash = "—";
  const title = source.title || t("shell.video");

  const copyLink = () => {
    void (async () => {
      try { await navigator.clipboard.writeText(source.source_ref); notify(t("studio.banners.copied")); }
      catch { notify(t("studio.banners.copyFailed"), "error"); }
    })();
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton icon={Icons.info} size="sm" label={t("studio.videoInfo.label")} className="shrink-0 text-muted-strong" />
      </PopoverTrigger>
      <PopoverContent align="start" role="dialog" aria-label={t("studio.videoInfo.label")} className="flex w-96 max-w-screen flex-col gap-3">
        <div className="flex aspect-video w-full items-center justify-center overflow-hidden rounded-md border border-border bg-surface-2">
          {thumbnail
            ? <img src={thumbnail} alt={t("studio.videoInfo.thumbnail")} className="size-full object-cover" />
            : <Icons.video aria-hidden="true" className="size-8 text-faint" />}
        </div>
        <strong className="m-0 break-words text-base text-text-strong">{title}</strong>
        <dl className="m-0 flex flex-col gap-1.5">
          <Row label={t("studio.videoInfo.platform")}>{platformLabel(source.platform)}</Row>
          <Row label={t("studio.videoInfo.link")}><span className="break-all font-mono text-xs">{source.source_ref}</span></Row>
          {source.platform_source_id && <Row label={t("studio.videoInfo.platformId")}><span className="break-all font-mono text-xs">{source.platform_source_id}</span></Row>}
          <Row label={t("studio.videoInfo.fileSize")}>{detail.source_size_bytes == null ? dash : formatBytes(detail.source_size_bytes, locale)}</Row>
          <Row label={t("studio.videoInfo.duration")}>{formatDurationMs(source.duration_ms, locale)}</Row>
          <Row label={t("studio.videoInfo.resolution")}>{source.width && source.height ? `${source.width}×${source.height}` : dash}</Row>
          <Row label={t("studio.videoInfo.frameRate")}>{source.frame_rate ? t("studio.videoInfo.fps", { value: Number(source.frame_rate.toFixed(2)) }) : dash}</Row>
          <Row label={t("studio.videoInfo.file")}><span className="break-all">{fileName ?? dash}</span></Row>
          <Row label={t("studio.videoInfo.added")}>{formatUtc(source.created_at, locale)}</Row>
        </dl>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" disabled={!folder}
            onClick={() => void native.revealInFolder(projectId, folder!).catch(() => notify(t("studio.videoInfo.openFolderFailed"), "error"))}>
            <Icons.folder aria-hidden="true" />{t("studio.videoInfo.openFolder")}
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={copyLink}>
            <Icons.copy aria-hidden="true" />{t("studio.videoInfo.copyLink")}
          </Button>
          {isLink && (
            <Button type="button" variant="outline" size="sm"
              onClick={() => void native.openExternalUrl(source.source_ref).catch(() => notify(t("studio.videoInfo.openLinkFailed"), "error"))}>
              <Icons.external aria-hidden="true" />{t("studio.videoInfo.openLink")}
            </Button>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
