import { useEffect, useId, useState } from "react";
import { useT, type MessageKey } from "@/i18n";
import type { SubtitleStyle } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { updateSubtitleStyle } from "@/features/editor/model";
import { opacityOf, rgbOf, withOpacity, withRgb } from "../colors";
import { hasPlayablePreview, specOf } from "../save-model";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSpec } from "../use-studio-spec";
import { REGION_BOX_PREFIX } from "@/features/sources/video-setup-model";

const WEIGHTS = [100, 200, 300, 400, 500, 600, 700, 800, 900] as const;
const WEIGHT_NAMES: Record<(typeof WEIGHTS)[number], MessageKey> = {
  100: "studio.text.weight100", 200: "studio.text.weight200", 300: "studio.text.weight300", 400: "studio.text.weight400",
  500: "studio.text.weight500", 600: "studio.text.weight600", 700: "studio.text.weight700", 800: "studio.text.weight800",
  900: "studio.text.weight900",
};
const SHAPES: readonly { value: SubtitleStyle["background_shape"]; label: MessageKey }[] = [
  { value: "square", label: "studio.text.cornerSquare" },
  { value: "rounded", label: "studio.text.cornerRounded" },
  { value: "pill", label: "studio.text.cornerPill" },
];

/** The background colour a newly enabled subtitle background starts with. */
const DEFAULT_BACKGROUND = "#000000B3";

/** A colour with its opacity: one colour well and one slider. */
function ColourOpacity({ id, label, opacityLabel, value, onValue }: {
  id: string; label: string; opacityLabel: string; value: string; onValue(value: string): void;
}) {
  const opacity = opacityOf(value);
  return <FieldPair>
    <Field label={label} htmlFor={id}>
      <Input id={id} type="color" className="h-7 p-0.5" value={rgbOf(value)} onChange={(e) => onValue(withRgb(e.target.value, value))} />
    </Field>
    <Field label={opacityLabel}>
      <div className="flex h-7 items-center gap-2">
        <Slider min={0} max={100} step={5} value={[opacity]} aria-label={opacityLabel} onValueChange={([v]) => onValue(withOpacity(value, v))} />
        <output className="w-10 shrink-0 text-right text-sm text-muted tabular-nums">{opacity}%</output>
      </div>
    </Field>
  </FieldPair>;
}

/**
 * A number field that clamps every value it writes to `min..max`. While focused it shows what is typed, so a
 * value can be typed through an out-of-range prefix ("6" on the way to "64"); on blur it shows the value written.
 */
function ClampedNumber({ id, value, min, max, step, whole = false, describedBy, onValue }: {
  id: string; value: number; min: number; max: number; step?: number; whole?: boolean; describedBy?: string;
  onValue(n: number): void;
}) {
  const [text, setText] = useState<string | null>(null);
  return <Input id={id} type="number" className="h-7" min={min} max={max} step={step} aria-describedby={describedBy}
    value={text ?? String(value)}
    onChange={(e) => {
      const raw = e.target.value;
      setText(raw);
      const n = Number(raw);
      if (raw.trim() === "" || !Number.isFinite(n)) return;
      onValue(Math.min(max, Math.max(min, whole ? Math.round(n) : n)));
    }}
    onBlur={() => setText(null)} />;
}

/** Subtitle size, colours, outline and background, plus the sample line on the stage. */
export function TextStylePanel() {
  const t = useT();
  const { studio } = useStudioContext();
  const spec = useStudioSpec();
  const selectedBoxId = useStudio((s) => s.ui.selectedBoxId);
  const selectedRegion = spec.subtitle_regions.find((r) => `${REGION_BOX_PREFIX}${r.id}` === selectedBoxId);
  const style = selectedRegion?.style ?? spec.subtitle_style;
  const id = useId();
  const ids = { size: `${id}-size`, text: `${id}-text`, outlineColour: `${id}-outline-colour`, outline: `${id}-outline`,
    background: `${id}-background`, backgroundColour: `${id}-background-colour`,
    weight: `${id}-weight`, shape: `${id}-shape`, radius: `${id}-radius`,
    backgroundKind: `${id}-background-kind`, backgroundEnd: `${id}-background-end`, direction: `${id}-background-direction` };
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
      <Section icon={Icons.textStyle} title={t("studio.text.title")}>
        {selectedRegion && <div className="flex items-center gap-2">
          <Switch id={`${id}-inherit`} checked={!selectedRegion.style}
            onCheckedChange={(inherit) => studio.getState().editSpec(specOf((d) => ({
              ...d,
              render_spec: { ...d.render_spec, subtitle_regions: d.render_spec.subtitle_regions.map((r) => r.id === selectedRegion.id
                ? { ...r, style: inherit ? null : { ...d.render_spec.subtitle_style } } : r) },
            })))} />
          <label htmlFor={`${id}-inherit`} className="text-sm font-medium text-text-strong">{t("studio.regions.inheritMainStyle")}</label>
        </div>}
        <Field label={t("studio.text.size")} htmlFor={ids.size} help={t("studio.text.sizeHelp")}>
          <ClampedNumber id={ids.size} value={style.font_size_px} min={8} max={200} whole describedBy={`${ids.size}-help`}
            onValue={(n) => setStyle({ font_size_px: n }, "style:font_size")} />
        </Field>
        <Field label={t("studio.text.weight")} htmlFor={ids.weight} help={style.font_artifact_id ? t("studio.text.weightCustomFontHint") : undefined}>
          <NativeSelect id={ids.weight} value={String(style.font_weight ?? 400)} aria-describedby={style.font_artifact_id ? `${ids.weight}-help` : undefined}
            onChange={(e) => setStyle({ font_weight: Number(e.target.value) }, "style:font_weight")}>
            {WEIGHTS.map((w) => <option key={w} value={w}>{t("studio.text.weightOption", { name: t(WEIGHT_NAMES[w]), weight: w })}</option>)}
          </NativeSelect>
        </Field>
        <FieldPair>
          <Field label={t("studio.text.textColour")} htmlFor={ids.text}>
            <Input id={ids.text} type="color" className="h-7 p-0.5" value={rgbOf(style.primary_color, "#ffffff")}
              onChange={(e) => setStyle({ primary_color: withRgb(e.target.value, style.primary_color) }, "style:primary_color")} />
          </Field>
          <Field label={t("studio.text.outlineColour")} htmlFor={ids.outlineColour}>
            <Input id={ids.outlineColour} type="color" className="h-7 p-0.5" value={rgbOf(style.outline_color)}
              onChange={(e) => setStyle({ outline_color: withRgb(e.target.value, style.outline_color) }, "style:outline_color")} />
          </Field>
        </FieldPair>
        <Field label={t("studio.text.outline")} htmlFor={ids.outline}>
          <ClampedNumber id={ids.outline} value={style.outline_px} min={0} max={20} step={0.5}
            onValue={(n) => setStyle({ outline_px: n }, "style:outline_px")} />
        </Field>
        <div className="flex items-center gap-2">
          <Switch id={ids.background} checked={!!style.background_rgba}
            onCheckedChange={(on) => setStyle({ background_rgba: on ? DEFAULT_BACKGROUND : null, background_end_rgba: null })} />
          <label htmlFor={ids.background} className="text-sm font-medium text-text-strong">{t("studio.text.background")}</label>
        </div>
        {style.background_rgba && <>
          <Field label={t("studio.text.backgroundKind")} htmlFor={ids.backgroundKind}>
            <NativeSelect id={ids.backgroundKind} value={style.background_end_rgba ? "gradient" : "solid"}
              onChange={(e) => setStyle({ background_end_rgba: e.target.value === "gradient" ? withOpacity(style.background_rgba!, 0) : null })}>
              <option value="solid">{t("studio.text.backgroundSolid")}</option>
              <option value="gradient">{t("studio.text.backgroundGradient")}</option>
            </NativeSelect>
          </Field>
          <ColourOpacity id={ids.backgroundColour} value={style.background_rgba}
            label={t(style.background_end_rgba ? "studio.text.backgroundStart" : "studio.text.backgroundColour")}
            opacityLabel={t(style.background_end_rgba ? "studio.text.backgroundStartOpacity" : "studio.text.backgroundOpacity")}
            onValue={(background_rgba) => setStyle({ background_rgba }, "style:background_rgba")} />
          {style.background_end_rgba && <>
            <ColourOpacity id={ids.backgroundEnd} value={style.background_end_rgba}
              label={t("studio.text.backgroundEnd")} opacityLabel={t("studio.text.backgroundEndOpacity")}
              onValue={(background_end_rgba) => setStyle({ background_end_rgba }, "style:background_end_rgba")} />
            <Field label={t("studio.text.backgroundDirection")} htmlFor={ids.direction}>
              <NativeSelect id={ids.direction} value={style.background_direction ?? "horizontal"}
                onChange={(e) => setStyle({ background_direction: e.target.value as "horizontal" | "vertical" })}>
                <option value="horizontal">{t("studio.text.directionHorizontal")}</option>
                <option value="vertical">{t("studio.text.directionVertical")}</option>
              </NativeSelect>
            </Field>
          </>}
          <div className="flex flex-col gap-1.5">
            <span id={ids.shape} className="text-sm font-medium text-text-strong">{t("studio.text.cornerShape")}</span>
            <div role="radiogroup" aria-labelledby={ids.shape} className="grid grid-cols-3 gap-1.5">
              {SHAPES.map(({ value, label }) => {
                const on = (style.background_shape ?? "square") === value;
                return <Button key={value} type="button" role="radio" aria-checked={on} size="sm" variant={on ? "default" : "outline"}
                  onClick={() => setStyle({ background_shape: value }, "style:background_shape")}>{t(label)}</Button>;
              })}
            </div>
          </div>
          {style.background_shape === "rounded" && <Field label={t("studio.text.cornerRadius")} htmlFor={ids.radius} help={t("studio.text.cornerRadiusHelp")}>
            <ClampedNumber id={ids.radius} value={style.background_radius_px ?? 12} min={0} max={200} whole describedBy={`${ids.radius}-help`}
              onValue={(n) => setStyle({ background_radius_px: n }, "style:background_radius")} />
          </Field>}
          <p className="text-sm text-muted">{t("studio.text.blurHint")}</p>
        </>}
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
