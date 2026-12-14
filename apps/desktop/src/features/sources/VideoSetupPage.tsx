import { useId, useState, type ReactNode } from "react";
import { RegionEditor, type EditableRect, type RegionEditorProps } from "@/lib/ui/RegionEditor";
import "./video-setup.css";

export type SetupBoxKind = "subtitle" | "logo" | "watermark";
export type SetupBox = EditableRect & { kind: SetupBoxKind };
/** Temporary UI draft: map this at the API boundary once the setup schema is generated. */
export interface VideoSetupDraft {
  boxes: SetupBox[];
  watermarkText: string;
  brightness: number;
}
export interface VideoSetupPageProps {
  title: string;
  frame: RegionEditorProps["frame"];
  value: VideoSetupDraft;
  onChange(value: VideoSetupDraft): void;
  onSave(): void;
  onStart(): void;
  busy?: boolean;
  dirty?: boolean;
  canStart?: boolean;
  conflict?: string | null;
  error?: ReactNode;
  backLink?: ReactNode;
  advancedExtraction?: ReactNode;
  /** Reuse the existing reference voice picker through this slot. */
  voicePanel?: ReactNode;
  presetPanel?: ReactNode;
  lookAndSoundPanel?: ReactNode;
  /** Place the ASS preview from the API-backed stage here. */
  subtitlePreview?: ReactNode;
}
const KIND = {
  subtitle: { label: "Subtitle box", tone: "region" as const },
  logo: { label: "Logo box", tone: "mask" as const },
  watermark: { label: "Watermark", tone: "watermark" as const },
};

/** Controlled setup UI; the route owns loading, revision conflicts, persistence and job start. */
export function VideoSetupPage({ title, frame, value, onChange, onSave, onStart, busy = false, dirty = false,
  canStart = true, conflict, error, backLink, advancedExtraction, voicePanel, presetPanel,
  lookAndSoundPanel, subtitlePreview }: VideoSetupPageProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const [kind, setKind] = useState<SetupBoxKind>("subtitle");
  const id = useId();
  const kindInfo = KIND[kind];
  const updateBoxes = (rects: EditableRect[]) => {
    if (busy) return;
    const existingIds = new Set(value.boxes.map((b) => b.id));
    const created = rects.filter((r) => !existingIds.has(r.id));
    // A newly drawn subtitle replaces its previous box, while other overlay kinds accumulate.
    const boxes = rects.filter((r) => !(kind === "subtitle" && created.length && existingIds.has(r.id) && value.boxes.find((b) => b.id === r.id)?.kind === "subtitle"))
      .map((r): SetupBox => ({ ...r, kind: value.boxes.find((b) => b.id === r.id)?.kind ?? kind }));
    onChange({ ...value, boxes });
  };
  return <div className="editor-page video-setup-page">
    {backLink}
    <div className="page-heading"><div><div className="eyebrow">VIDEO SETUP</div><h1>{title}</h1><p>Draw boxes on this video before starting.</p></div></div>
    {conflict && <div className="warn-banner" role="alert">{conflict}</div>}
    {error}
    <div className="setup-grid">
      <section className="editor-section setup-player" aria-label="Player and stage">
        <h2>Player &amp; stage</h2>
        <fieldset disabled={busy} className="setup-stage-fieldset">
          <RegionEditor label={kindInfo.label} defaultTone={kindInfo.tone} frame={frame} rects={value.boxes} selectedId={selected}
            onSelect={setSelected} maxRects={100} onChange={updateBoxes} />
        </fieldset>
        {subtitlePreview}
        <p className="field-help">Arrow keys move a selected box; Shift + arrow resizes it. Delete removes it.</p>
      </section>
      <aside className="setup-sidebar">
        <section className="editor-section" aria-label="Boxes"><h2>Boxes</h2>
          <div className="heading-actions">{(Object.keys(KIND) as SetupBoxKind[]).map((k) => <button key={k} type="button" className={`button ${kind === k ? "primary" : "secondary"}`} aria-pressed={kind === k} disabled={busy}
            onClick={() => setKind(k)}>Draw {KIND[k].label.toLowerCase()}</button>)}</div>
          <ul className="setup-box-list">{value.boxes.map((box) => <li key={box.id}><button type="button" className={`setup-box-row ${selected === box.id ? "is-selected" : ""}`} disabled={busy}
            aria-pressed={selected === box.id} onClick={() => setSelected(box.id)}>{box.label}</button>
            <button type="button" className="button secondary" disabled={busy} aria-label={`Remove ${box.label}`} onClick={() => updateBoxes(value.boxes.filter((b) => b.id !== box.id))}>Remove</button></li>)}</ul>
        </section>
        <section className="editor-section" aria-label="Watermarks"><h2>Watermarks</h2><label className="form-label" htmlFor={`${id}-watermark`}>Text watermark</label>
          <input id={`${id}-watermark`} className="form-input" disabled={busy} value={value.watermarkText} placeholder="Optional watermark" onChange={(e) => onChange({ ...value, watermarkText: e.target.value })} /></section>
        <section className="editor-section" aria-label="Look and sound"><h2>Look &amp; sound</h2>{lookAndSoundPanel ?? <><label className="form-label" htmlFor={`${id}-brightness`}>Brightness</label>
          <input id={`${id}-brightness`} disabled={busy} type="range" min="-1" max="1" step="0.05" value={value.brightness} onChange={(e) => onChange({ ...value, brightness: Number(e.target.value) })} /></>}</section>
        <section className="editor-section" aria-label="Voice"><h2>Voice</h2>{voicePanel}</section>
        <section className="editor-section" aria-label="Preset"><h2>Preset</h2>{presetPanel}</section>
        {advancedExtraction}
      </aside>
    </div>
    <footer className="setup-footer"><span className="field-help">{dirty ? "Save setup before starting" : "Ready to start when all required settings are saved"}</span><div className="heading-actions">
      <button type="button" className="button secondary" disabled={busy || !!conflict} onClick={onSave}>Save setup</button>
      <button type="button" className="button primary" disabled={busy || dirty || !!conflict || !canStart} onClick={onStart}>Start</button>
    </div></footer>
  </div>;
}
