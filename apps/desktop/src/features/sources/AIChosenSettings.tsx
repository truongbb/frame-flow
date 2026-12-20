import type { MusicMode, SourceDetail } from "@/lib/api/types";
import type { SetupDraft } from "./video-setup-model";

const MUSIC_LABEL: Record<MusicMode, string> = {
  original: "Giữ âm thanh gốc",
  background_only: "Bỏ giọng, giữ nhạc",
  background_plus_vocals: "Giữ nhạc + giọng gốc nhỏ",
};

/** Read-only view of what the AI has set for this video; `onSwitch` hands the settings back to the user (AI review). */
export function AIChosenSettings({ draft, detail, busy = false, onSwitch }: { draft: SetupDraft; detail: SourceDetail; busy?: boolean; onSwitch(): void }) {
  const spec = draft.render_spec;
  const voice = draft.localization_settings?.voice;
  const ranByAI = detail.ai_run != null;
  const masks = (spec.masks ?? []).filter((m) => m.enabled);
  const rows: [string, string][] = [];
  if (detail.extraction_config) rows.push(["Chế độ trích", detail.extraction_config.mode]);
  if (spec.subtitle_box || masks.length > 0) {
    rows.push(["Vùng sub / che", [spec.subtitle_box ? "1 vùng sub" : null, masks.length > 0 ? `${masks.length} vùng che` : null].filter(Boolean).join(", ")]);
  }
  if (ranByAI) rows.push(["Kiểu chữ", `${spec.subtitle_style.font_size_px}px`]);
  if (voice && (ranByAI || voice.reference_artifact_id)) {
    rows.push(["Giọng", `${voice.voice_id}${voice.reference_artifact_id ? " · giọng mẫu" : ""}`]);
  }
  // The AI sets the music mode only through run_separation (AI auto), and only to a separated
  // mix; the default "original" means it has not chosen one.
  if (ranByAI && spec.audio.music_mode !== "original") rows.push(["Tách nhạc", MUSIC_LABEL[spec.audio.music_mode] ?? spec.audio.music_mode]);
  return <section className="editor-section setup-ai-chosen" aria-label="Thông số AI đã chọn">
    <h2>Thông số AI đã chọn</h2>
    {rows.length === 0 ? <p className="field-help">AI chưa chọn</p>
      : <dl className="setup-ai-list">{rows.map(([term, value]) => <div key={term}><dt>{term}</dt><dd>{value}</dd></div>)}</dl>}
    <button type="button" className="button secondary" disabled={busy} onClick={onSwitch}>Chuyển sang tự chỉnh</button>
  </section>;
}
