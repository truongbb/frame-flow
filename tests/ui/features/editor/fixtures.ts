import type {
  EditorSegment,
  EditorState,
  PreviewManifest,
} from "@/lib/api/types";
import { DEFAULT_RENDER_SPEC } from "@/features/presets/preset-form";

export function fixtureSegment(
  id: string,
  ordinal: number,
  start_ms: number,
  end_ms: number,
  source_text: string,
  translated_text: string | null,
): EditorSegment {
  return {
    id,
    ordinal,
    start_ms,
    end_ms,
    source_text,
    translated_text,
    source_confidence: null,
    translation_status: translated_text === null ? "pending" : "complete",
    review_status: "untouched",
    voice_enabled: true,
    content_hash: "0".repeat(64),
    voice: {
      state: "missing",
      voice_artifact_id: null,
      artifact_id: null,
      duration_ms: null,
    },
  };
}

export function fixturePreview(
  state = fixtureEditorState(),
  overrides: Partial<PreviewManifest> = {},
): PreviewManifest {
  return {
    source_id: state.source_id,
    editor_revision: state.editor_revision,
    active_extraction_id: state.active_extraction_id,
    duration_ms: state.duration_ms,
    width: state.width,
    height: state.height,
    frame_rate: state.frame_rate,
    render_spec: state.render_spec,
    render_spec_revision: state.render_spec_revision,
    dependencies: state.dependencies,
    source_media: null,
    proxy_media: null,
    playback: null,
    voice_track: state.dependencies.voice_track,
    separation: null,
    geometry: null,
    subtitle_ass: null,
    fonts: [],
    ...overrides,
  };
}

const none = {
  state: "none",
  job_id: null,
  job_state: null,
  snapshot_id: null,
  editor_revision: null,
  artifact_id: null,
} as const;

/** Three segments a(0-1000) b(1000-2000) c(2500-3500), editor_revision 4. */
export function fixtureEditorState(
  overrides: Partial<EditorState> = {},
): EditorState {
  return {
    source_id: "src-1",
    project_id: "proj-1",
    editor_revision: 4,
    active_extraction_id: "ext-1",
    extraction: { id: "ext-1", mode: "embedded", status: "complete" },
    duration_ms: 10000,
    width: 1920,
    height: 1080,
    frame_rate: 30,
    segments: [
      fixtureSegment("a", 0, 0, 1000, "甲", "một"),
      fixtureSegment("b", 1, 1000, 2000, "乙", "hai"),
      fixtureSegment("c", 2, 2500, 3500, "丙", "ba"),
    ],
    render_spec: structuredClone(DEFAULT_RENDER_SPEC),
    render_spec_revision: 3,
    localization_settings: {
      voice: { provider: "tts", model: "default", voice_id: "vi-1" },
      translation_profile: {
        provider: "llm",
        model: "m1",
        prompt_revision: 1,
        glossary: {},
        speaking_rate_sps: 4.5,
      },
      fitting: { max_speed: 1.2, allow_gap_borrow: true, auto_shorten: true },
    },
    dependencies: {
      media: "ready",
      translation_pending: [],
      translation_stale: [],
      translation_context_stale: [],
      translation_failed: [],
      voice_missing: ["a", "b", "c"],
      voice_stale: [],
      voice_failed: [],
      needs_review: [],
      voice_track: { engine_changed: false, artifact_id: null, state: "missing" },
      separation: "not_needed",
      render: { ...none },
      preview_render: { ...none },
    },
    assets: [],
    ...overrides,
  };
}

/** A preview the studio can play: source playback plus a 1920×1080 identity geometry. */
export function fixturePlayablePreview(
  state = fixtureEditorState(),
): PreviewManifest {
  return fixturePreview(state, {
    playback: { artifact_id: "playback", kind: "source", sha256: "a" },
    geometry: {
      source_width: 1920,
      source_height: 1080,
      crop_x: 0,
      crop_y: 0,
      crop_width: 1920,
      crop_height: 1080,
      output_width: 1920,
      output_height: 1080,
      content_x: 0,
      content_y: 0,
      content_width: 1920,
      content_height: 1080,
    },
  });
}
