import { useEffect, useState, type RefObject } from "react";
import type { StoreApi } from "zustand/vanilla";
import type { ApiLike } from "@/lib/api/api-like";
import type { VideoCanvasHandle } from "./preview/VideoCanvas";
import {
  insertLineBreak,
  deleteSegment,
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
import { Icon } from "@/lib/ui/Icon";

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
  const voiceArtifact = seg?.committed?.voice.artifact_id ?? null;
  const voiceMedia = useMediaUrl(projectId, voiceArtifact);
  if (!d || !seg)
    return (
      <section aria-label="Inspector">
        <p className="muted">Select a subtitle to edit.</p>
      </section>
    );
  const voiceState = seg.committed?.voice.state ?? "missing";
  const rate = d.localization_settings?.translation_profile.speaking_rate_sps ?? 4.5;
  const estimatedMs = Math.ceil((seg.translated_text?.trim().split(/\s+/).filter(Boolean).length ?? 0) * 1000 / rate);
  const next = d.segments[d.segments.findIndex((s) => s.id === seg.id) + 1];
  const availableEnd = d.localization_settings?.fitting.allow_gap_borrow
    ? Math.max(seg.end_ms, next?.start_ms ?? d.base.duration_ms ?? seg.end_ms) : seg.end_ms;
  const availableMs = availableEnd - seg.start_ms;
  const estimatedFittedMs = estimatedMs / (d.localization_settings?.fitting.max_speed ?? 1.2);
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
      <div className="voice-review-dock" aria-label="Voice review player">
        <div className="voice-review-dock-copy"><strong>Voice review</strong><small>{voiceState === "ready" ? "Listen and approve this line" : "No approved voice audio yet"}</small></div>
        {voiceMedia.url ? <audio src={voiceMedia.url} preload="metadata" controls onError={() => setNotice("Voice audio could not be loaded. Regenerate this line’s voice to try again.")} aria-label="Segment voice" /> : <span className="voice-review-unavailable">Audio unavailable</span>}
        <div className="voice-review-actions">
          <button type="button" className="button icon-only voice-approve" aria-label="Approve voice" title="Approve voice" disabled={!voiceMedia.url} onClick={() => apply((x) => patchSegment(x, seg.id, { review_status: "approved" }))}><Icon name="check" size={16} /></button>
          <button type="button" className="button icon-only voice-reject" aria-label="Reject voice" title="Reject voice" onClick={() => apply((x) => patchSegment(x, seg.id, { review_status: "needs_review" }))}><Icon name="close" size={16} /></button>
        </div>
      </div>
      <h3>Subtitle</h3>
      <p className="field-help">Edit the selected line, then adjust its timing or generated voice.</p>
      <div className="inspector-group editor-subtitle-text">
      <label className="editor-field" title="Translated text shown in the output subtitle and used for generated speech">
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
      <label className="editor-field" title="Original text extracted from the source video">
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
      </div>
      <div className="inspector-group">
      <h4>Timing</h4>
      <div className="editor-field-grid editor-timing-fields">
        <label className="editor-field">
          Start
          <input
            aria-label="Start time"
            key={`start:${seg.start_ms}`}
            defaultValue={formatTimecode(seg.start_ms)}
            onBlur={(e) => setTime("start_ms", e.currentTarget.value)}
          />
          {errors.start_ms && (
            <small className="field-error">{errors.start_ms}</small>
          )}
        </label>
        <label className="editor-field">
          End
          <input
            aria-label="End time"
            key={`end:${seg.end_ms}`}
            defaultValue={formatTimecode(seg.end_ms)}
            onBlur={(e) => setTime("end_ms", e.currentTarget.value)}
          />
          {errors.end_ms && (
            <small className="field-error">{errors.end_ms}</small>
          )}
        </label>
      </div>
      <div className="section-actions editor-timing-actions">
        <button
          type="button"
          className="button secondary"
          title="Use the current video position as this subtitle’s start time"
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
          title="Use the current video position as this subtitle’s end time"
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
          title="Divide this subtitle into two lines at the current video position"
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
            store.getState().select({ segmentId: out.leftId });
          }}
        >
          Split at playhead
        </button>
        <button
          type="button"
          className="button secondary"
          title="Combine this line with the following subtitle, including its text and timing"
          disabled={!d.segments[d.segments.findIndex((s) => s.id === seg.id) + 1]}
          onClick={() => {
            const i = d.segments.findIndex((s) => s.id === seg.id);
            if (i >= 0 && d.segments[i + 1]) {
              const out = mergeSegments(d, [seg.id, d.segments[i + 1].id]);
              store.getState().apply(() => out.draft);
              store.getState().select({ segmentId: out.id });
            }
          }}
        >
          Merge with next
        </button>
        <button
          type="button"
          className="button danger editor-delete-subtitle"
          title="Remove the selected subtitle and its voice"
          onClick={() => {
            const index = d.segments.findIndex((s) => s.id === seg.id);
            store.getState().apply((x) => deleteSegment(x, seg.id));
            store.getState().select({ segmentId: d.segments[index + 1]?.id ?? d.segments[index - 1]?.id ?? null });
          }}
        >
          Delete
        </button>
      </div>
      </div>
      <div className="inspector-group">
      <h4>Voice & review</h4>
      {seg.voice_enabled && estimatedFittedMs > availableMs && <p className="field-help">Estimated speech {(estimatedFittedMs / 1000).toFixed(1)} s for {(availableMs / 1000).toFixed(1)} s available. Shorten the text, merge repeated lines or extend timing before generating voice. This estimate uses the configured speaking rate.</p>}
      <p className="field-help">Voice enabled controls speech for this line. Turn it off to keep the subtitle without generated speech.</p>
      {voiceState === "failed" && <p role="status" className="field-error">Voice does not fit this subtitle’s timing. Merge repeated lines, shorten the translation or extend its timing, then regenerate this line.</p>}
      <label className="editor-toggle" title="Include generated speech for this subtitle">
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
      <div className="section-actions editor-voice-actions">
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
          Re-translate this line
        </button>
      )}
      {(voiceState === "missing" || voiceState === "stale" || voiceState === "failed") && (
        <button
          type="button"
          className="button secondary"
          onClick={() =>
            void action(() =>
              regenerateVoice(api, store, projectId, sourceId, [seg.id]),
            )
          }
        >
          Regenerate voice for this line
        </button>
      )}
      </div>
      </div>
      <div className="inspector-group">
      <label className="editor-field" title="Set the font size for all subtitles in the output video">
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
      <p className="field-help">Applies to every subtitle in this video.</p>
      </div>
      {notice && (
        <p role="status" className="muted">
          {notice}
        </p>
      )}
      {voiceMedia.error && <p role="status">Voice audio could not be loaded.</p>}
    </section>
  );
}
