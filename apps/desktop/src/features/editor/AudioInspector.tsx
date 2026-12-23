import { useStore } from "zustand";
import type { StoreApi } from "zustand/vanilla";
import { useT } from "@/i18n";
import type { EditorStoreState } from "./store";
import { setLocalization, updateAudio } from "./model";
import { AudioMixFields, VoiceSettingsFields, VoiceTrackPlayer } from "./AudioFields";

/** The editor's Audio tab: the shared audio fields over the editor draft. */
export function AudioInspector({ store }: { store: StoreApi<EditorStoreState> }) {
  const t = useT();
  const draft = useStore(store, (s) => s.history?.present);
  const dependencies = useStore(store, (s) => s.derivedResources?.editor.dependencies);
  if (!draft) return null;
  const track = dependencies?.voice_track;
  const settings = draft.localization_settings;
  return (
    <section aria-label={t("studio.audio.mix")} className="flex flex-col gap-4">
      {track?.state === "current" && track.artifact_id && <VoiceTrackPlayer key={track.artifact_id} projectId={draft.base.project_id} artifactId={track.artifact_id} />}
      <p className="text-sm text-muted">{t("studio.audio.trackHelp")}</p>
      <AudioMixFields audio={draft.render_spec.audio} separation={dependencies?.separation ?? "not_needed"}
        onChange={(patch, key) => store.getState().apply((d) => updateAudio(d, patch), key)} />
      {settings && <VoiceSettingsFields settings={settings} onChange={(next) => store.getState().apply((d) => setLocalization(d, next))} />}
    </section>
  );
}
