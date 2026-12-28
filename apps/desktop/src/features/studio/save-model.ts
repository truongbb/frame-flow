// Pure helpers behind the studio's single Save: who owns render_spec, and how a
// draft is carried onto a newer server value.
import type { EditorState, PreviewManifest } from "@/lib/api/types";
import {
  draftFromState,
  type DraftRenderSpec,
  type EditorDraft,
} from "@/features/editor/model";
import { stableJson } from "@/features/sources/video-setup-model";

/** True when the manifest has both a playback artifact and a geometry to draw on. */
export function hasPlayablePreview(
  p: PreviewManifest | null | undefined,
): boolean {
  return !!p && p.playback !== null && p.geometry !== null;
}

/** Which save path writes render_spec and localization_settings. */
export type SpecOwner = "setup" | "editor";

/** The editor owns the spec once it is loaded and the preview can play; setup owns it otherwise. */
export function specOwner(
  editorReady: boolean,
  preview: PreviewManifest | null | undefined,
): SpecOwner {
  return editorReady && hasPlayablePreview(preview) ? "editor" : "setup";
}

/** 3-way merge per top-level key: keys where `draft` differs from `oldBase` keep the draft value; the rest take `newBase`. */
export function rebaseValue<T extends object>(
  draft: T,
  oldBase: T,
  newBase: T,
): T {
  const out: T = { ...newBase };
  for (const key of Object.keys(draft) as (keyof T)[]) {
    if (stableJson(draft[key]) !== stableJson(oldBase[key]))
      out[key] = draft[key];
  }
  return out;
}

const NO_OUTPUT = {
  state: "none",
  job_id: null,
  job_state: null,
  snapshot_id: null,
  editor_revision: null,
  artifact_id: null,
} as const;

/** A segment-free editor state; only its render_spec slot is ever replaced. */
const EMPTY_STATE: EditorState = {
  source_id: "",
  project_id: "",
  editor_revision: 0,
  active_extraction_id: null,
  extraction: null,
  duration_ms: null,
  width: null,
  height: null,
  frame_rate: null,
  segments: [],
  render_spec: { subtitle_cover: "main", subtitle_box_user_set: false },
  render_spec_revision: null,
  localization_settings: null,
  dependencies: {
    media: "ready",
    translation_pending: [],
    translation_stale: [],
    translation_context_stale: [],
    translation_failed: [],
    voice_missing: [],
    voice_stale: [],
    voice_failed: [],
    needs_review: [],
    voice_track: { engine_changed: false, artifact_id: null, state: "missing" },
    separation: "not_needed",
    render: { ...NO_OUTPUT },
    preview_render: { ...NO_OUTPUT },
  },
  assets: [],
};

/** Runs an editor model operation (they touch only render_spec, model.ts:456-528) on a bare spec. */
export function specOf(
  fn: (d: EditorDraft) => EditorDraft,
): (s: DraftRenderSpec) => DraftRenderSpec {
  return (s) => fn({ ...draftFromState(EMPTY_STATE), render_spec: s }).render_spec;
}

/** One step of the studio's Save sequence; a failure names the step that failed. */
export type SavePart = "setup" | "library" | "reference" | "extraction" | "editor" | "preset";

/** A Save that succeeded in part: every change was saved, but this is worth telling. Not a failure, so not a SavePart. */
export type SaveNotice = "presetDeleted";

/** A failure carries only the part; its message is in the studio's `saveFailure`. `busy`: nothing was saved because
 *  another studio action (Start, a mode or engine change, a video action) was writing; there is no `saveFailure` then. */
export type SaveAllResult =
  | { ok: true; referenceWaiting: boolean; notice?: SaveNotice }
  | { ok: false; part: SavePart }
  | { ok: false; busy: true };
