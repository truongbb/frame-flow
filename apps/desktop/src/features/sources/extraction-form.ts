import { isValidNormRect, type NormRect } from "@/lib/geometry";
import type { ExtractionConfig, ExtractionMode, ModelState } from "@/lib/api/types";

export interface ExtractionFormValue {
  mode: ExtractionMode; region: NormRect | null; sample_fps: number;
  ocr_merge_gap_ms: number; asr_model_id: string | null; ocr_model_id: string | null;
}
export function formFromConfig(c: ExtractionConfig | null): ExtractionFormValue {
  if (!c) return { mode: "ocr", region: null, sample_fps: 2.0, ocr_merge_gap_ms: 750, asr_model_id: null, ocr_model_id: null };
  return { mode: c.mode, region: c.region ?? null, sample_fps: c.sample_fps, ocr_merge_gap_ms: c.ocr_merge_gap_ms, asr_model_id: c.asr_model_id ?? null, ocr_model_id: c.ocr_model_id ?? null };
}
export const needsOcr = (m: ExtractionMode) => m === "ocr" || m === "hybrid";
export const needsAsr = (m: ExtractionMode) => m === "asr" || m === "hybrid";
/** Preselects each area's default model when the field is null and the mode uses it. */
export function withDefaultModels(v: ExtractionFormValue, models: ModelState[]): ExtractionFormValue {
  const def = (area: "ocr" | "asr") => models.find((m) => m.area === area && m.default)?.model_id ?? null;
  return {
    ...v,
    ocr_model_id: v.ocr_model_id ?? (needsOcr(v.mode) ? def("ocr") : null),
    asr_model_id: v.asr_model_id ?? (needsAsr(v.mode) ? def("asr") : null),
  };
}
/** Keys match M3 field_errors without "body.". */
export function validateExtractionForm(v: ExtractionFormValue, models: ModelState[]): Record<string, string[]> {
  const e: Record<string, string[]> = {};
  if (needsOcr(v.mode)) {
    if (!v.region) e.region = ["Draw the subtitle region"];
    else if (!isValidNormRect(v.region)) e.region = ["The subtitle region must lie inside the frame"];
  }
  if (!(v.sample_fps >= 0.5 && v.sample_fps <= 5)) e.sample_fps = ["Sample FPS must be between 0.5 and 5.0"];
  if (!Number.isInteger(v.ocr_merge_gap_ms) || v.ocr_merge_gap_ms < 0 || v.ocr_merge_gap_ms > 10_000) e.ocr_merge_gap_ms = ["Enter a whole number from 0 to 10000"];
  const check = (area: "ocr" | "asr", id: string | null, key: "ocr_model_id" | "asr_model_id") => {
    if (!id) { e[key] = [`Choose an ${area.toUpperCase()} model`]; return; }
    const m = models.find((x) => x.model_id === id);
    if (!m || m.area !== area) e[key] = [`Choose an ${area.toUpperCase()} model`];
    else if (m.status !== "installed") e[key] = ["Install the model in Settings first"];
  };
  if (needsOcr(v.mode)) check("ocr", v.ocr_model_id, "ocr_model_id");
  if (needsAsr(v.mode)) check("asr", v.asr_model_id, "asr_model_id");
  return e;
}
export function sameForm(a: ExtractionFormValue, b: ExtractionFormValue): boolean { return JSON.stringify(a) === JSON.stringify(b); }
