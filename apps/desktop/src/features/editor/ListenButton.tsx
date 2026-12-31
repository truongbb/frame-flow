import { Button } from "@/components/ui/button";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import { VOLUME_PREVIEW_SCOPE, type VolumePreview } from "./use-volume-preview";

/** The "Listen" toggle of a volume mix: plays the sounds at the slider levels, or stops them. A press on it keeps the sound going. */
export function ListenButton({ preview, disabled = false, help }: { preview: VolumePreview; disabled?: boolean; help: string }) {
  const t = useT();
  return <div {...VOLUME_PREVIEW_SCOPE} className="flex flex-col items-start gap-1.5">
    <Button type="button" variant="outline" size="sm" aria-pressed={preview.playing}
      aria-label={t(preview.playing ? "studio.audio.listenStopLabel" : "studio.audio.listenLabel")}
      disabled={disabled || !preview.available} onClick={preview.toggle}>
      {preview.playing ? <Icons.pause aria-hidden="true" /> : <Icons.start aria-hidden="true" />}
      {t(preview.playing ? "studio.audio.listenStop" : "studio.audio.listen")}
    </Button>
    <p className="text-sm text-muted">{help}</p>
    {preview.failed && <p role="alert" className="text-sm text-danger">{t("studio.audio.listenFailed")}</p>}
  </div>;
}
