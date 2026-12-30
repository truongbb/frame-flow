import { useId } from "react";
import { Link } from "react-router";
import { paths } from "@/app/paths";
import { Field } from "@/components/app/Field";
import { FieldPair } from "@/components/app/FieldPair";
import { Icons } from "@/components/app/icons";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import type { SubtitleStyle } from "@/lib/api/types";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { useResource } from "@/lib/use-resource";
import { listStyleItems } from "@/features/subtitle-style-library/api";

/** The position fields of a subtitle style: the only ones a preset keeps once it points at a library style (design 7.6). */
export type PositionField = "alignment" | "margin_left_px" | "margin_right_px" | "margin_vertical_px";
const ALIGNMENTS = ["1", "2", "3", "4", "5", "6", "7", "8", "9"] as const;

/**
 * The preset's subtitle style, picked from the library ("Kiểu phụ đề" page): one style or none. The preset stores the style's id in
 * `subtitle_style_id`. While one is chosen it sets the font and how the text looks, so only the position fields are edited here.
 */
export function PresetSubtitleStyleField({ value, onChange, style, onPosition }: {
  value: string | null | undefined;
  onChange(styleId: string | null): void;
  /** The preset's own style value, whose position fields are shown. */
  style: SubtitleStyle | undefined;
  onPosition(field: PositionField, value: number): void;
}) {
  const api = useApi();
  const generation = useGeneration();
  const t = useT();
  const id = useId();
  const styles = useResource(() => listStyleItems(api), [api, generation]);
  const list = styles.data ?? [];
  const selected = value ? list.find((s) => s.id === value) ?? null : null;
  // A style the library no longer holds (or one still loading) keeps its own option, so the select never shows another style.
  const unlisted = !!value && !selected && (styles.data !== undefined || styles.loading);
  const num = (field: PositionField, fallback: number) => style?.[field] ?? fallback;
  return <div data-slot="preset-subtitle-style-field" className="flex flex-col gap-3">
    <p className="text-sm text-muted">{t("presetLibrary.style.help")}</p>
    <ErrorBanner error={styles.error} onRetry={() => void styles.reload()} />
    <Field label={t("presetLibrary.style.label")} htmlFor={`${id}-select`}>
      <NativeSelect id={`${id}-select`} value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">{t("presetLibrary.style.none")}</option>
        {unlisted && <option value={value ?? ""}>{t(styles.data === undefined ? "presetLibrary.style.loading" : "presetLibrary.style.missing")}</option>}
        {list.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
      </NativeSelect>
      {selected && <p className="text-sm text-muted">{t("presetLibrary.style.selected", { font: selected.style.font_family, size: selected.style.font_size_px })}</p>}
      {unlisted && styles.data !== undefined && <p className="text-sm text-danger" role="alert">{t("presetLibrary.style.missingHelp")}</p>}
    </Field>
    {value && style && <fieldset className="m-0 flex min-w-0 flex-col gap-3 border-0 p-0">
      <legend className="mb-2 p-0 text-base font-medium text-text-strong">{t("presetLibrary.style.positionTitle")}</legend>
      <Field label={t("presetLibrary.style.alignment")} htmlFor={`${id}-alignment`}>
        <NativeSelect id={`${id}-alignment`} value={String(num("alignment", 2))} onChange={(e) => onPosition("alignment", Number(e.target.value))}>
          {ALIGNMENTS.map((a) => <option key={a} value={a}>{t(`presetLibrary.style.alignments.${a}`)}</option>)}
        </NativeSelect>
      </Field>
      <FieldPair>
        <Field label={t("presetLibrary.style.marginLeft")} htmlFor={`${id}-ml`}>
          <Input id={`${id}-ml`} type="number" min={0} value={num("margin_left_px", 40)} onChange={(e) => onPosition("margin_left_px", Number(e.target.value))} />
        </Field>
        <Field label={t("presetLibrary.style.marginRight")} htmlFor={`${id}-mr`}>
          <Input id={`${id}-mr`} type="number" min={0} value={num("margin_right_px", 40)} onChange={(e) => onPosition("margin_right_px", Number(e.target.value))} />
        </Field>
      </FieldPair>
      <Field label={t("presetLibrary.style.marginVertical")} htmlFor={`${id}-mv`}>
        <Input id={`${id}-mv`} type="number" min={0} value={num("margin_vertical_px", 60)} onChange={(e) => onPosition("margin_vertical_px", Number(e.target.value))} />
      </Field>
    </fieldset>}
    <div>
      <Button asChild variant="outline" size="sm">
        <Link to={paths.subtitleStyles}><Icons.textStyle aria-hidden="true" />{t("presetLibrary.style.openLibrary")}</Link>
      </Button>
    </div>
  </div>;
}
