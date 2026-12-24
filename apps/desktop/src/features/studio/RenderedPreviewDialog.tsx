import { useState } from "react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { useMediaUrl } from "@/features/editor/preview/useMediaUrl";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** Plays the rendered preview: the exact FFmpeg result, unlike the approximate stage. */
export function RenderedPreviewDialog({ projectId, artifactId, stale, onClose }: {
  projectId: string; artifactId: string;
  /** The video was edited after this preview was rendered. */
  stale: boolean;
  onClose(): void;
}) {
  const t = useT();
  const media = useMediaUrl(projectId, artifactId);
  /** The address the player could not open (the file is gone, or its access expired). */
  const [brokenUrl, setBrokenUrl] = useState<string | null>(null);
  const failed = !!media.error || (media.url !== null && media.url === brokenUrl);
  const retry = () => { setBrokenUrl(null); void media.renew(); };
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("studio.stage.renderedPreviewTitle")}</DialogTitle>
          <DialogDescription>{t(stale ? "studio.stage.renderedPreviewStale" : "studio.stage.renderedPreviewHelp")}</DialogDescription>
        </DialogHeader>
        {failed
          ? <div className="flex flex-col items-start gap-2">
              <p role="alert" className="text-sm text-danger">{t("studio.stage.renderedPreviewFailed")}</p>
              <Button type="button" variant="outline" size="sm" onClick={retry}>{t("common.retry")}</Button>
            </div>
          : media.url
          ? <video data-testid="rendered-preview" className="h-120 w-full rounded-md bg-black object-contain" src={media.url} controls playsInline
              onError={() => setBrokenUrl(media.url)}
              aria-label={t("studio.stage.renderedPreviewTitle")} />
          : <p role="status" className="text-sm text-muted">{t("common.loading")}</p>}
      </DialogContent>
    </Dialog>
  );
}
