import { useT } from "@/i18n";
import { useMediaUrl } from "@/lib/media-url";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** Plays the rendered preview: the exact FFmpeg result, unlike the approximate stage. */
export function RenderedPreviewDialog({ projectId, artifactId, stale, onClose }: {
  projectId: string; artifactId: string;
  /** The video was edited after this preview was rendered. */
  stale: boolean;
  onClose(): void;
}) {
  const t = useT();
  const url = useMediaUrl(projectId, artifactId);
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("studio.stage.renderedPreviewTitle")}</DialogTitle>
          <DialogDescription>{t(stale ? "studio.stage.renderedPreviewStale" : "studio.stage.renderedPreviewHelp")}</DialogDescription>
        </DialogHeader>
        {url
          ? <video data-testid="rendered-preview" className="h-120 w-full rounded-md bg-black object-contain" src={url} controls playsInline
              aria-label={t("studio.stage.renderedPreviewTitle")} />
          : <p role="status" className="text-sm text-muted">{t("common.loading")}</p>}
      </DialogContent>
    </Dialog>
  );
}
