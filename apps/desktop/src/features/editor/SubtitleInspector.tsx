import { useEffect, useRef, useState, type RefObject } from "react";
import type { StoreApi } from "zustand/vanilla";
import type { ApiLike } from "@/lib/api/api-like";
import type { VideoCanvasHandle } from "./preview/VideoCanvas";
import {
  insertLineBreak,
  mergeSegments,
  patchSegment,
  proposeSplitText,
  splitSegment,
  updateSubtitleStyle,
  type EditorDraft,
} from "./model";
import { regenerateVoice, retranslateWithNewContext } from "./actions";
import type { EditorStoreState } from "./store";
import { formatTimecode, parseTimecode } from "./SubtitleTimeline";
import { useMediaUrl } from "./preview/useMediaUrl";

export function SubtitleInspector({
  store,
  api,
  projectId,
  sourceId,
  player,
  currentMs,
}: {
  store: StoreApi<EditorStoreState>;
  api: ApiLike;
  projectId: string;
  sourceId: string;
  player: RefObject<VideoCanvasHandle | null>;
  currentMs: number;
}) {
  const [state, setState] = useState(store.getState());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => store.subscribe(setState), [store]);
  const d = state.history?.present;
  const seg =
    d?.segments.find((s) => s.id === state.selection.segmentId) ??
    d?.segments[0];
  const voiceArtifact =
    seg?.committed?.voice.voice_artifact_id ??
    seg?.committed?.voice.artifact_id ??
    null;
  const voiceMedia = useMediaUrl(projectId, voiceArtifact);
  const voicePlayer = useRef<HTMLAudioElement>(null);
  if (!d || !seg)
    return (
      <section aria-label="Inspector">
        <p className="muted">Select a subtitle to edit.</p>
      </section>
    );
  const voiceState = seg.committed?.voice.state ?? "missing";
  const apply = (fn: (x: EditorDraft) => EditorDraft, key?: string) =>
    store.getState().apply(fn, key);
  const setTime = (field: "start_ms" | "end_ms", value: string) => {
    const n = parseTimecode(value);
    if (n === null) {
      setErrors((e) => ({ ...e, [field]: "Invalid timecode" }));
      return;
    }
    setErrors((e) => {
      const x = { ...e };
      delete x[field];
      return x;
    });
    apply(
      (x) => patchSegment(x, seg.id, { [field]: n }),
      `time:${seg.id}:${field}`,
    );
  };
  const action = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      setNotice("Job queued");
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Action failed");
    }
  };
  return (
    <section aria-label="Inspector" className="editor-inspector">
      <h3>Subtitle</h3>
      <label>
        Vietnamese
        <textarea
          aria-label="Translated text"
          value={seg.translated_text ?? ""}
          onChange={(e) =>
            apply(
              (x) =>
                patchSegment(x, seg.id, { translated_text: e.target.value }),
              `text:${seg.id}:translated_text`,
            )
          }
          onKeyDown={(e) => {
            if (e.key === "Enter" && e.shiftKey) {
              e.preventDefault();
              const el = e.currentTarget;
              apply(
                (x) =>
                  patchSegment(x, seg.id, {
                    translated_text: insertLineBreak(
                      seg.translated_text ?? "",
                      el.selectionStart,
                    ),
                  }),
                `text:${seg.id}:translated_text`,
              );
            }
          }}
        />
      </label>
      <label>
        Source
        <textarea
          aria-label="Source text"
          value={seg.source_text}
          onChange={(e) =>
            apply(
              (x) => patchSegment(x, seg.id, { source_text: e.target.value }),
              `text:${seg.id}:source_text`,
            )
          }
        />
      </label>
      <div className="inline-fields">
        <label>
          Start
          <input
            aria-label="Start time"
            defaultValue={formatTimecode(seg.start_ms)}
            onBlur={(e) => setTime("start_ms", e.currentTarget.value)}
          />
          {errors.start_ms && (
            <small className="field-error">{errors.start_ms}</small>
          )}
        </label>
        <label>
          End
          <input
            aria-label="End time"
            defaultValue={formatTimecode(seg.end_ms)}
            onBlur={(e) => setTime("end_ms", e.currentTarget.value)}
          />
          {errors.end_ms && (
            <small className="field-error">{errors.end_ms}</small>
          )}
        </label>
      </div>
      <div className="section-actions">
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            setTime(
              "start_ms",
              formatTimecode(player.current?.currentMs() ?? currentMs),
            )
          }
        >
          Set start to playhead
        </button>
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            setTime(
              "end_ms",
              formatTimecode(player.current?.currentMs() ?? currentMs),
            )
          }
        >
          Set end to playhead
        </button>
        <button
          type="button"
          className="button secondary"
          disabled={!(seg.start_ms < currentMs && currentMs < seg.end_ms)}
          onClick={() => {
            const f = (currentMs - seg.start_ms) / (seg.end_ms - seg.start_ms);
            const [l, r] = proposeSplitText(seg.source_text, f);
            const [tl, tr] = proposeSplitText(seg.translated_text ?? "", f);
            const out = splitSegment(
              d,
              seg.id,
              currentMs,
              { source_text: l, translated_text: tl || null },
              { source_text: r, translated_text: tr || null },
            );
            store.getState().apply(() => out.draft);
          }}
        >
          Split at playhead
        </button>
        <button
          type="button"
          className="button secondary"
          onClick={() => {
            const i = d.segments.findIndex((s) => s.id === seg.id);
            if (i >= 0 && d.segments[i + 1])
              store
                .getState()
                .apply(
                  (x) => mergeSegments(x, [seg.id, d.segments[i + 1].id]).draft,
                );
          }}
        >
          Merge with next
        </button>
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            store.getState().apply((x) => ({
              ...x,
              segments: x.segments.filter((s) => s.id !== seg.id),
              commands: [...x.commands, { op: "delete", id: seg.id }],
            }))
          }
        >
          Delete
        </button>
      </div>
      <label>
        <input
          type="checkbox"
          checked={seg.voice_enabled}
          onChange={(e) =>
            apply((x) =>
              patchSegment(x, seg.id, { voice_enabled: e.target.checked }),
            )
          }
        />{" "}
        Voice enabled
      </label>
      {seg.review_status !== "approved" && (
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            apply((x) => patchSegment(x, seg.id, { review_status: "approved" }))
          }
        >
          Approve
        </button>
      )}
      {(seg.translation_status === "stale" ||
        seg.translation_status === "context_stale") && (
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            void action(() =>
              retranslateWithNewContext(api, store, projectId, sourceId, [
                seg.id,
              ]),
            )
          }
        >
          Re-translate with new context
        </button>
      )}
      {(voiceState === "missing" || voiceState === "stale") && (
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            void action(() =>
              regenerateVoice(api, store, projectId, sourceId, [seg.id]),
            )
          }
        >
          Regenerate voice
        </button>
      )}
      <label>
        Font size
        <input
          type="number"
          min="8"
          max="200"
          value={d.render_spec.subtitle_style.font_size_px}
          onChange={(e) => {
            const n = Number(e.target.value);
            if (n < 8 || n > 200) {
              setNotice("Font size must be between 8 and 200");
              return;
            }
            setNotice(null);
            apply(
              (x) => updateSubtitleStyle(x, { font_size_px: n }),
              "style:font_size",
            );
          }}
        />
      </label>
      {notice && (
        <p role="status" className="muted">
          {notice}
        </p>
      )}
      <button
        type="button"
        className="button secondary"
        disabled={voiceState !== "ready"}
        title={voiceState !== "ready" ? "Voice is not ready" : "Play voice"}
        onClick={() => {
          void voicePlayer.current?.play();
        }}
      >
        Play voice
      </button>
      {voiceMedia.url && (
        <audio
          ref={voicePlayer}
          src={voiceMedia.url}
          preload="metadata"
          aria-label="Segment voice"
        />
      )}
    </section>
  );
}
