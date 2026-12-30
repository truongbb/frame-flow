import { useEffect, useRef, useState } from "react";
import type { ApiLike } from "@/lib/api/api-like";
import { followedCaptions, type EditorDraft } from "../model";
import type { PreviewAssResponse, PreviewGeometry } from "@/lib/api/types";
export const DRAFT_ASS_DEBOUNCE_MS = 300;
export function useDraftAss(
  api: ApiLike,
  projectId: string,
  sourceId: string,
  draft: EditorDraft | null,
  initial: { ass: string | null; geometry: PreviewGeometry | null },
) {
  const [state, setState] = useState({ ...initial, outdated: false });
  const seq = useRef(0);
  const payload = draft
    ? JSON.stringify({
        segments: draft.segments.map((s) => ({
          id: s.id,
          start_ms: s.start_ms,
          end_ms: s.end_ms,
          source_text: s.source_text,
          translated_text: s.translated_text,
          voice_enabled: s.voice_enabled && (!s.region_id || draft.render_spec.subtitle_regions.find((r) => r.id === s.region_id)?.voice !== false),
          region_id: s.region_id,
        })),
        subtitle_style: draft.render_spec.subtitle_style,
        transform: draft.render_spec.transform,
        subtitle_box: draft.render_spec.subtitle_box,
        captions: followedCaptions(draft.render_spec),
        subtitle_regions: draft.render_spec.subtitle_regions,
        // The covers of the original captions: a line's background box is grown to hold the one
        // it replaces, as in the export.
        masks: draft.render_spec.masks,
        subtitle_box_mask_id: draft.render_spec.subtitle_box_mask_id,
      })
    : null;
  useEffect(() => {
    if (!payload) return;
    const id = ++seq.current;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      void api
        .post<PreviewAssResponse>(
          `/sources/${encodeURIComponent(sourceId)}/preview/ass`,
          JSON.parse(payload),
          { projectId, signal: abort.signal },
        )
        .then((r) => {
          if (id === seq.current)
            setState({ ass: r.ass, geometry: r.geometry, outdated: false });
        })
        .catch(() => {
          if (id === seq.current && !abort.signal.aborted)
            setState((s) => ({ ...s, outdated: true }));
        });
    }, DRAFT_ASS_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      abort.abort();
      seq.current++;
    };
  }, [api, projectId, sourceId, payload]);
  return {
    ass: state.ass ?? initial.ass,
    geometry: state.geometry ?? initial.geometry,
    outdated: state.outdated,
  };
}
