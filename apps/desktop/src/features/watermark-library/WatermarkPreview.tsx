import { WatermarkContent } from "@/features/editor/preview/WatermarkContent";
import { usePlacementInputs } from "@/features/editor/preview/watermark-measure";
import { resolveWatermarkRect } from "@/features/editor/preview/watermark-placement";
import type { Watermark } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import { FRAME_COLOUR, FRAMES, type FrameKind } from "./watermark-form";

/**
 * A watermark on a fixed frame (1080×1920 or 1920×1080): the same content and the same rect resolver as the
 * video preview, so the corner it shows is the corner the export uses. The frame scales to its container's width.
 * `watermark.id` must be unique on the page: the content reports its image size and text metrics under it.
 */
export function WatermarkPreview({ watermark, frame, imageSrc, fontSrc, label, className }: {
  watermark: Watermark; frame: FrameKind; imageSrc?: string; fontSrc?: string; label: string; className?: string;
}) {
  const { width, height } = FRAMES[frame];
  const inputs = usePlacementInputs(watermark.id);
  const rect = resolveWatermarkRect(watermark, width, height, inputs);
  return <div role="img" aria-label={label} data-frame={frame} className={cn("relative overflow-hidden rounded-md border border-border", className)}
    style={{ aspectRatio: `${width} / ${height}`, backgroundColor: FRAME_COLOUR }}>
    <div data-watermark-box="" className="absolute" style={{
      left: `${rect.x * 100}%`, top: `${rect.y * 100}%`, width: `${rect.width * 100}%`, height: `${rect.height * 100}%`,
    }}>
      <WatermarkContent projectId="" watermark={{ ...watermark, rect }} outputHeight={height} imageSrc={imageSrc} fontSrc={fontSrc} />
    </div>
  </div>;
}
