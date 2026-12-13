import { useStore } from "zustand";
import { useState } from "react";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { setLocalization, updateAudio } from "./model";
import type { LocalizationSettings } from "@/lib/api/types";
import {
  GlossaryEditor,
  glossaryFromRows,
  glossaryRowErrors,
  rowsFromGlossary,
} from "@/features/presets/GlossaryEditor";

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
  const edit = (patch: Partial<LocalizationSettings>) => {
    if (settings)
      store
        .getState()
        .apply((d) => setLocalization(d, { ...settings, ...patch }));
  };
  return (
    <section aria-label="Audio" className="editor-inspector">
      <h3>Audio mix</h3>
      <label>
        Music mode
        <select
          value={audio.music_mode}
          onChange={(e) =>
            store
              .getState()
              .apply((d) =>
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
      {missing && <p className="muted">Requires separated audio</p>}
      {(
        [
          "original_volume",
          "voice_volume",
          ...(audio.music_mode === "background_plus_vocals"
            ? ["vocals_volume"]
            : []),
        ] as const
      ).map((key) => (
        <label key={key}>
          {key === "original_volume"
            ? "Original volume"
            : key === "voice_volume"
              ? "Voice volume"
              : "Vocals volume"}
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
          <output>
            {Math.round((audio[key as keyof typeof audio] as number) * 100)}%
          </output>
        </label>
      ))}
      {settings && (
        <fieldset>
          <legend>Voice & translation</legend>
          <p className="muted">
            Changing voice rebuilds all voices. Translation or glossary changes
            mark translations stale. Fitting changes rebuild voice assembly.
          </p>
          {(["provider", "model", "voice_id"] as const).map((key) => (
            <label key={key}>
              Voice {key.replace("_", " ")}
              <input
                value={settings.voice[key]}
                onChange={(e) =>
                  edit({ voice: { ...settings.voice, [key]: e.target.value } })
                }
              />
            </label>
          ))}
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
          <label>
            Max voice speed
            <input
              type="number"
              min="1"
              max="1.5"
              step="0.05"
              value={settings.fitting.max_speed}
              onChange={(e) => {
                const n = Number(e.target.value);
                if (n >= 1 && n <= 1.5)
                  edit({ fitting: { ...settings.fitting, max_speed: n } });
                else setError("Max voice speed must be between 1.0 and 1.5");
              }}
            />
          </label>
          <label>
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
          <label>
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
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
