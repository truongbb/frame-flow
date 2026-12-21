import { useStore } from "zustand";
import { useState } from "react";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { setLocalization, updateAudio } from "./model";
import type { LocalizationSettings } from "@/lib/api/types";
import { useMediaUrl } from "./preview/useMediaUrl";
import {
  GlossaryEditor,
  glossaryFromRows,
  glossaryRowErrors,
  rowsFromGlossary,
} from "@/features/presets/GlossaryEditor";

function VoiceTrackPlayer({ projectId, artifactId }: { projectId: string; artifactId: string }) {
  const media = useMediaUrl(projectId, artifactId);
  return <div className="inspector-group">
    <h3>Generated voice</h3>
    {media.url ? <audio src={media.url} controls preload="metadata" aria-label="Full voice track" />
      : <p className="field-help">{media.error ? "Voice audio could not be loaded." : "Loading voice audio…"}</p>}
    {media.error && <button type="button" className="button secondary small" onClick={() => void media.renew()}>Retry audio</button>}
  </div>;
}

export function AudioInspector({
  store,
}: {
  store: StoreApi<EditorStoreState>;
}) {
  const draft = useStore(store, (s) => s.history?.present);
  const derived = useStore(store, (s) => s.derivedResources);
  const [error, setError] = useState<string | null>(null);
  if (!draft) return null;
  const audio = draft.render_spec.audio,
    settings = draft.localization_settings;
  const missing = derived?.editor.dependencies.separation === "missing";
  const track = derived?.editor.dependencies.voice_track;
  const edit = (patch: Partial<LocalizationSettings>) => {
    if (settings)
      store
        .getState()
        .apply((d) => setLocalization(d, { ...settings, ...patch }));
  };
  return (
    <section aria-label="Audio" className="editor-inspector">
      {track?.state === "current" && track.artifact_id && <VoiceTrackPlayer key={track.artifact_id} projectId={draft.base.project_id} artifactId={track.artifact_id} />}
      <p className="field-help">Generated voice is available per subtitle in the Subtitles panel. Select a line to listen to it.</p>
      <h3>Audio mix</h3>
      <div className="inspector-group">
      <label className="editor-field">
        Music mode
        <select
          value={audio.music_mode}
          onChange={(e) =>
            store.getState().apply((d) =>
              updateAudio(d, {
                music_mode: e.target.value as typeof audio.music_mode,
              }),
            )
          }
        >
          <option value="original">Original</option>
          <option value="background_only" disabled={missing}>
            Background only
          </option>
          <option value="background_plus_vocals" disabled={missing}>
            Background + vocals
          </option>
        </select>
      </label>
      <p className="field-help">Balance the source soundtrack and generated voice independently.</p>
      {missing && <p className="field-help">Background modes require separated audio.</p>}
      {(
        [
          "original_volume",
          "voice_volume",
          ...(audio.music_mode === "background_plus_vocals"
            ? ["vocals_volume"]
            : []),
        ] as const
      ).map((key) => (
        <label key={key} className="editor-range-field">
          <span>{key === "original_volume"
            ? "Original volume"
            : key === "voice_volume"
              ? "Voice volume"
              : "Vocals volume"}</span>
          <output>
            {Math.round((audio[key as keyof typeof audio] as number) * 100)}%
          </output>
          <input
            aria-label={
              key === "original_volume"
                ? "Original volume"
                : key === "voice_volume"
                  ? "Voice volume"
                  : "Vocals volume"
            }
            type="range"
            min="0"
            max={key === "vocals_volume" ? 1 : 2}
            step="0.05"
            value={audio[key as keyof typeof audio] as number}
            onChange={(e) =>
              store
                .getState()
                .apply(
                  (d) => updateAudio(d, { [key]: Number(e.target.value) }),
                  `audio:${key}`,
                )
            }
          />
        </label>
      ))}
      </div>
      {settings && (
        <>
        <fieldset className="inspector-group">
          <legend>Voice</legend>
          <p className="field-help">Changing these settings rebuilds every generated voice.</p>
          <div className="editor-field-grid">
          {(["provider", "model", "voice_id"] as const).map((key) => (
            <label key={key} className="editor-field">
              {key === "voice_id" ? "Voice ID" : key === "provider" ? "Voice provider" : "Voice model"}
              <input
                value={settings.voice[key]}
                onChange={(e) =>
                  edit({ voice: { ...settings.voice, [key]: e.target.value } })
                }
              />
            </label>
          ))}
          </div>
        </fieldset>
        <fieldset className="inspector-group">
          <legend>Translation glossary</legend>
          <p className="field-help">Keep names and terms consistent. Changes mark existing translations for regeneration.</p>
          <GlossaryEditor
            rows={rowsFromGlossary(settings.translation_profile.glossary ?? {})}
            onChange={(rows) => {
              const errors = glossaryRowErrors(rows);
              if (Object.keys(errors).length) {
                setError("Glossary terms must be unique and non-empty");
                return;
              }
              setError(null);
              edit({
                translation_profile: {
                  ...settings.translation_profile,
                  glossary: glossaryFromRows(rows),
                },
              });
            }}
          />
        </fieldset>
        <fieldset className="inspector-group">
          <legend>Voice timing</legend>
          <p className="field-help">Fit the generated voice into each subtitle’s time slot.</p>
          <label className="editor-field">
            Max voice speed
            <input
              type="number"
              min="1"
              max="1.5"
              step="0.05"
              value={settings.fitting.max_speed}
              onChange={(e) => {
                const n = Number(e.target.value);
                if (n >= 1 && n <= 1.5) {
                  setError(null);
                  edit({ fitting: { ...settings.fitting, max_speed: n } });
                }
                else setError("Max voice speed must be between 1.0 and 1.5");
              }}
            />
          </label>
          <label className="editor-toggle" title="Use nearby silence when a spoken sentence needs more time">
            <input
              type="checkbox"
              checked={settings.fitting.allow_gap_borrow}
              onChange={(e) =>
                edit({
                  fitting: {
                    ...settings.fitting,
                    allow_gap_borrow: e.target.checked,
                  },
                })
              }
            />
            Borrow gaps between sentences
          </label>
          <label className="editor-toggle" title="Shorten a translation when it is too long for its time slot">
            <input
              type="checkbox"
              checked={settings.fitting.auto_shorten}
              onChange={(e) =>
                edit({
                  fitting: {
                    ...settings.fitting,
                    auto_shorten: e.target.checked,
                  },
                })
              }
            />
            Automatically shorten long translations
          </label>
        </fieldset>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
