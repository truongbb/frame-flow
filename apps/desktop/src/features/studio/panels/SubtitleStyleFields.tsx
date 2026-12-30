import { useId, useState } from "react";
import { useT, type MessageKey } from "@/i18n";
import type { LibraryStyleValue } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { NativeSelect } from "@/components/app/NativeSelect";
import { opacityOf, rgbOf, withOpacity, withRgb } from "../colors";

const WEIGHTS = [100, 200, 300, 400, 500, 600, 700, 800, 900] as const;
const WEIGHT_NAMES: Record<(typeof WEIGHTS)[number], MessageKey> = {
  100: "studio.text.weight100", 200: "studio.text.weight200", 300: "studio.text.weight300", 400: "studio.text.weight400",
  500: "studio.text.weight500", 600: "studio.text.weight600", 700: "studio.text.weight700", 800: "studio.text.weight800",
  900: "studio.text.weight900",
};
const SHAPES: readonly { value: LibraryStyleValue["background_shape"]; label: MessageKey }[] = [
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
export function ClampedNumber({ id, value, min, max, step, whole = false, describedBy, onValue }: {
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

/** A style's presentation fields. A video's `SubtitleStyle` fits too: its two optional background colours may be missing. */
export type SubtitleStyleFieldsValue = Omit<LibraryStyleValue, "background_rgba" | "background_end_rgba"> & {
  background_rgba?: string | null;
  background_end_rgba?: string | null;
};

/**
 * The presentation fields of a subtitle style: size, weight, colours, outline and background. Shared by the studio's
 * text panel (a video's style) and the subtitle style library page. It has no position fields. Typing and colour
 * dragging coalesce per field (`key` of `onChange`); each background toggle is its own undo step.
 */
export function SubtitleStyleFields({ value, onChange, customFont = false }: {
  value: SubtitleStyleFieldsValue;
  onChange(patch: Partial<LibraryStyleValue>, key?: string): void;
  /** True when the style has its own font file: the weight cannot change that font, so a hint says so. */
  customFont?: boolean;
}) {
  const t = useT();
  const id = useId();
  const ids = { size: `${id}-size`, text: `${id}-text`, outlineColour: `${id}-outline-colour`, outline: `${id}-outline`,
    background: `${id}-background`, backgroundColour: `${id}-background-colour`,
    weight: `${id}-weight`, shape: `${id}-shape`, radius: `${id}-radius`,
    backgroundKind: `${id}-background-kind`, backgroundEnd: `${id}-background-end`, direction: `${id}-background-direction` };
  return <>
    <Field label={t("studio.text.size")} htmlFor={ids.size} help={t("studio.text.sizeHelp")}>
      <ClampedNumber id={ids.size} value={value.font_size_px} min={8} max={200} whole describedBy={`${ids.size}-help`}
        onValue={(n) => onChange({ font_size_px: n }, "style:font_size")} />
    </Field>
    <Field label={t("studio.text.weight")} htmlFor={ids.weight} help={customFont ? t("studio.text.weightCustomFontHint") : undefined}>
      <NativeSelect id={ids.weight} value={String(value.font_weight ?? 400)} aria-describedby={customFont ? `${ids.weight}-help` : undefined}
        onChange={(e) => onChange({ font_weight: Number(e.target.value) }, "style:font_weight")}>
        {WEIGHTS.map((w) => <option key={w} value={w}>{t("studio.text.weightOption", { name: t(WEIGHT_NAMES[w]), weight: w })}</option>)}
      </NativeSelect>
    </Field>
    <FieldPair>
      <Field label={t("studio.text.textColour")} htmlFor={ids.text}>
        <Input id={ids.text} type="color" className="h-7 p-0.5" value={rgbOf(value.primary_color, "#ffffff")}
          onChange={(e) => onChange({ primary_color: withRgb(e.target.value, value.primary_color) }, "style:primary_color")} />
      </Field>
      <Field label={t("studio.text.outlineColour")} htmlFor={ids.outlineColour}>
        <Input id={ids.outlineColour} type="color" className="h-7 p-0.5" value={rgbOf(value.outline_color)}
          onChange={(e) => onChange({ outline_color: withRgb(e.target.value, value.outline_color) }, "style:outline_color")} />
      </Field>
    </FieldPair>
    <Field label={t("studio.text.outline")} htmlFor={ids.outline}>
      <ClampedNumber id={ids.outline} value={value.outline_px} min={0} max={20} step={0.5}
        onValue={(n) => onChange({ outline_px: n }, "style:outline_px")} />
    </Field>
    <div className="flex items-center gap-2">
      <Switch id={ids.background} checked={!!value.background_rgba}
        onCheckedChange={(on) => onChange({ background_rgba: on ? DEFAULT_BACKGROUND : null, background_end_rgba: null })} />
      <label htmlFor={ids.background} className="text-sm font-medium text-text-strong">{t("studio.text.background")}</label>
    </div>
    {value.background_rgba && <>
      <Field label={t("studio.text.backgroundKind")} htmlFor={ids.backgroundKind}>
        <NativeSelect id={ids.backgroundKind} value={value.background_end_rgba ? "gradient" : "solid"}
          onChange={(e) => onChange({ background_end_rgba: e.target.value === "gradient" ? withOpacity(value.background_rgba!, 0) : null })}>
          <option value="solid">{t("studio.text.backgroundSolid")}</option>
          <option value="gradient">{t("studio.text.backgroundGradient")}</option>
        </NativeSelect>
      </Field>
      <ColourOpacity id={ids.backgroundColour} value={value.background_rgba}
        label={t(value.background_end_rgba ? "studio.text.backgroundStart" : "studio.text.backgroundColour")}
        opacityLabel={t(value.background_end_rgba ? "studio.text.backgroundStartOpacity" : "studio.text.backgroundOpacity")}
        onValue={(background_rgba) => onChange({ background_rgba }, "style:background_rgba")} />
      {value.background_end_rgba && <>
        <ColourOpacity id={ids.backgroundEnd} value={value.background_end_rgba}
          label={t("studio.text.backgroundEnd")} opacityLabel={t("studio.text.backgroundEndOpacity")}
          onValue={(background_end_rgba) => onChange({ background_end_rgba }, "style:background_end_rgba")} />
        <Field label={t("studio.text.backgroundDirection")} htmlFor={ids.direction}>
          <NativeSelect id={ids.direction} value={value.background_direction ?? "horizontal"}
            onChange={(e) => onChange({ background_direction: e.target.value as "horizontal" | "vertical" })}>
            <option value="horizontal">{t("studio.text.directionHorizontal")}</option>
            <option value="vertical">{t("studio.text.directionVertical")}</option>
          </NativeSelect>
        </Field>
      </>}
      <div className="flex flex-col gap-1.5">
        <span id={ids.shape} className="text-sm font-medium text-text-strong">{t("studio.text.cornerShape")}</span>
        <div role="radiogroup" aria-labelledby={ids.shape} className="grid grid-cols-3 gap-1.5">
          {SHAPES.map(({ value: shape, label }) => {
            const on = (value.background_shape ?? "square") === shape;
            return <Button key={shape} type="button" role="radio" aria-checked={on} size="sm" variant={on ? "default" : "outline"}
              onClick={() => onChange({ background_shape: shape }, "style:background_shape")}>{t(label)}</Button>;
          })}
        </div>
      </div>
      {value.background_shape === "rounded" && <Field label={t("studio.text.cornerRadius")} htmlFor={ids.radius} help={t("studio.text.cornerRadiusHelp")}>
        <ClampedNumber id={ids.radius} value={value.background_radius_px ?? 12} min={0} max={200} whole describedBy={`${ids.radius}-help`}
          onValue={(n) => onChange({ background_radius_px: n }, "style:background_radius")} />
      </Field>}
      <p className="text-sm text-muted">{t("studio.text.blurHint")}</p>
    </>}
  </>;
}
