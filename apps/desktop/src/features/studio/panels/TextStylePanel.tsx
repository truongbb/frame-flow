import { useId, useState } from "react";
import { useT } from "@/i18n";
import type { SubtitleStyle } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { updateSubtitleStyle } from "@/features/editor/model";
import { rgbOf, withRgb } from "../colors";
import { specOf } from "../save-model";
import { useStudioContext } from "../StudioContext";
import { useStudioSpec } from "../use-studio-spec";

/** The background colour a newly enabled subtitle background starts with (VideoSetupPage.tsx:250-251). */
const DEFAULT_BACKGROUND = "#000000B3";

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

/** Subtitle size, colours, outline and background, plus the sample line on the stage (VideoSetupPage.tsx:240-255). */
export function TextStylePanel() {
  const t = useT();
  const { studio } = useStudioContext();
  const spec = useStudioSpec();
  const style = spec.subtitle_style;
  const id = useId();
  const ids = { size: `${id}-size`, text: `${id}-text`, outlineColour: `${id}-outline-colour`, outline: `${id}-outline`,
    background: `${id}-background`, backgroundColour: `${id}-background-colour` };
  // Typing and colour dragging coalesce per field (`key`); each background toggle is its own undo step.
  const setStyle = (patch: Partial<SubtitleStyle>, key?: string) =>
    studio.getState().editSpec(specOf((d) => updateSubtitleStyle(d, patch)), key);

  return (
    <div className="flex flex-col gap-3">
      <Section icon={Icons.textStyle} title={t("studio.text.title")}>
        <Field label={t("studio.text.size")} htmlFor={ids.size} help={t("studio.text.sizeHelp")}>
          <ClampedNumber id={ids.size} value={style.font_size_px} min={8} max={200} whole describedBy={`${ids.size}-help`}
            onValue={(n) => setStyle({ font_size_px: n }, "style:font_size")} />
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
            onCheckedChange={(on) => setStyle({ background_rgba: on ? DEFAULT_BACKGROUND : null })} />
          <label htmlFor={ids.background} className="text-sm font-medium text-text-strong">{t("studio.text.background")}</label>
        </div>
        {style.background_rgba && <Field label={t("studio.text.backgroundColour")} htmlFor={ids.backgroundColour}>
          <Input id={ids.backgroundColour} type="color" className="h-7 p-0.5" value={rgbOf(style.background_rgba)}
            onChange={(e) => setStyle({ background_rgba: withRgb(e.target.value, style.background_rgba, "B3") }, "style:background_rgba")} />
        </Field>}
        <div className="flex flex-col items-start gap-1.5">
          <Button type="button" variant="outline" size="sm" onClick={() => studio.getState().setUi({ draw: "boxes" })}>
            <Icons.video aria-hidden="true" />{t("studio.text.showSample")}
          </Button>
          {!spec.subtitle_box && <p className="text-sm text-muted">{t("studio.text.sampleHint")}</p>}
        </div>
      </Section>
    </div>
  );
}
