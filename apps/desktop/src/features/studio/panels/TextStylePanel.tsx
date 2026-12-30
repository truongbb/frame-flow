import { useEffect, useId } from "react";
import { useT } from "@/i18n";
import type { SubtitleStyle } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { updateSubtitleStyle } from "@/features/editor/model";
import { hasPlayablePreview, specOf } from "../save-model";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSpec } from "../use-studio-spec";
import { REGION_BOX_PREFIX } from "@/features/sources/video-setup-model";
import { StyleLibraryActions } from "./StyleLibraryActions";
import { SubtitleStyleFields } from "./SubtitleStyleFields";

/** Subtitle size, colours, outline and background, plus the sample line on the stage. */
export function TextStylePanel() {
  const t = useT();
  const { studio } = useStudioContext();
  const spec = useStudioSpec();
  const selectedBoxId = useStudio((s) => s.ui.selectedBoxId);
  const selectedRegion = spec.subtitle_regions.find((r) => `${REGION_BOX_PREFIX}${r.id}` === selectedBoxId);
  const style = selectedRegion?.style ?? spec.subtitle_style;
  const id = useId();
  const playable = useEditorState((e) => hasPlayablePreview(e.derivedResources?.preview ?? null));
  const sample = useStudio((s) => s.ui.sample);
  // The sample belongs to this panel: leaving it brings the real subtitles back.
  useEffect(() => () => studio.getState().setUi({ sample: false }), [studio]);
  // Typing and colour dragging coalesce per field (`key`); each background toggle is its own undo step.
  const setStyle = (patch: Partial<SubtitleStyle>, key?: string) =>
    studio.getState().editSpec(specOf((d) => selectedRegion
      ? { ...d, render_spec: { ...d.render_spec, subtitle_regions: d.render_spec.subtitle_regions.map((r) => r.id === selectedRegion.id ? { ...r, style: { ...(r.style ?? d.render_spec.subtitle_style), ...patch } } : r) } }
      : updateSubtitleStyle(d, patch)), key);

  return (
    <div className="flex flex-col gap-3">
      <Section icon={Icons.textStyle} title={t("studio.text.title")} actions={<StyleLibraryActions />}>
        {selectedRegion && <div className="flex items-center gap-2">
          <Switch id={`${id}-inherit`} checked={!selectedRegion.style}
            onCheckedChange={(inherit) => studio.getState().editSpec(specOf((d) => ({
              ...d,
              render_spec: { ...d.render_spec, subtitle_regions: d.render_spec.subtitle_regions.map((r) => r.id === selectedRegion.id
                ? { ...r, style: inherit ? null : { ...d.render_spec.subtitle_style } } : r) },
            })))} />
          <label htmlFor={`${id}-inherit`} className="text-sm font-medium text-text-strong">{t("studio.regions.inheritMainStyle")}</label>
        </div>}
        <SubtitleStyleFields value={style} customFont={!!style.font_artifact_id} onChange={setStyle} />
        <div className="flex flex-col items-start gap-1.5">
          {playable && <Button type="button" variant="outline" size="sm" aria-pressed={sample}
            onClick={() => studio.getState().setUi(sample ? { sample: false } : { sample: true, draw: null, stageMode: "output" })}>
            {sample ? <Icons.mask aria-hidden="true" /> : <Icons.review aria-hidden="true" />}{t(sample ? "studio.text.hideSample" : "studio.text.showSample")}
          </Button>}
          {playable && <p className="text-sm text-muted">{t("studio.text.showSampleHint")}</p>}
          {!playable && !spec.subtitle_box && <p className="text-sm text-muted">{t("studio.text.sampleHint")}</p>}
        </div>
      </Section>
    </div>
  );
}
