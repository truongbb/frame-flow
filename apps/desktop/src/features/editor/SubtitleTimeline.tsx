import {
  useEffect,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from "react";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { deleteSegment, mergeSegments, patchSegment } from "./model";
import { Icon } from "@/lib/ui/Icon";
export const ROW_HEIGHT = 112;
export function virtualRange(
  scrollTop: number,
  viewportHeight: number,
  rowHeight: number,
  count: number,
  overscan = 5,
) {
  return {
    start: Math.max(0, Math.floor(scrollTop / rowHeight) - overscan),
    end: Math.min(
      count,
      Math.ceil((scrollTop + viewportHeight) / rowHeight) + overscan,
    ),
  };
}
export function formatTimecode(ms: number) {
  const sign = ms < 0 ? "-" : "";
  ms = Math.abs(Math.round(ms));
  const h = Math.floor(ms / 3600000),
    m = Math.floor(ms / 60000) % 60,
    s = Math.floor(ms / 1000) % 60,
    rest = ms % 1000;
  return `${sign}${h ? `${h}:` : ""}${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${String(rest).padStart(3, "0")}`;
}
export function parseTimecode(s: string): number | null {
  const m = s.trim().match(/^(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?$/);
  if (!m) return null;
  const h = Number(m[1] ?? 0),
    min = Number(m[2]),
    sec = Number(m[3]),
    ms = Number((m[4] ?? "").padEnd(3, "0") || 0);
  if (min > 59 || sec > 59) return null;
  return h * 3600000 + min * 60000 + sec * 1000 + ms;
}
export interface SubtitleTimelineProps {
  store: StoreApi<EditorStoreState>;
  currentMs: number;
  follow: boolean;
  onSeek(ms: number): void;
}
export function SubtitleTimeline({
  store,
  currentMs,
  follow,
  onSeek,
}: SubtitleTimelineProps): JSX.Element {
  const [state, setState] = useState(store.getState());
  const [scrollTop, setScrollTop] = useState(0);
  const viewport = useRef<HTMLDivElement>(null);
  useEffect(() => store.subscribe(setState), [store]);
  const segments = state.history?.present.segments ?? [];
  const selected = state.selection.segmentId ?? segments[0]?.id ?? null;
  const active = segments.findIndex(
    (s) => currentMs >= s.start_ms && currentMs < s.end_ms,
  );
  const range = virtualRange(scrollTop, 280, ROW_HEIGHT, segments.length);
  useEffect(() => {
    if (!follow || active < 0 || !viewport.current) return;
    const top = active * ROW_HEIGHT,
      bottom = top + ROW_HEIGHT;
    if (top < scrollTop) viewport.current.scrollTop = top;
    else if (bottom > scrollTop + viewport.current.clientHeight)
      viewport.current.scrollTop = bottom - viewport.current.clientHeight;
  }, [follow, active, scrollTop]);
  const select = (id: string) => {
    store.getState().select({ segmentId: id });
    const s = segments.find((x) => x.id === id);
    if (s) onSeek(s.start_ms);
    const index = segments.findIndex((s) => s.id === id);
    const view = viewport.current;
    if (view && index >= 0) {
      const top = index * ROW_HEIGHT;
      if (top < view.scrollTop || top + ROW_HEIGHT > view.scrollTop + (view.clientHeight || 224)) {
        view.scrollTop = top;
        setScrollTop(top);
      }
    }
  };
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    const idx = Math.max(
      0,
      segments.findIndex((s) => s.id === selected),
    );
    let next = idx;
    if (e.key === "ArrowDown") next = Math.min(segments.length - 1, idx + 1);
    else if (e.key === "ArrowUp") next = Math.max(0, idx - 1);
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = segments.length - 1;
    else return;
    e.preventDefault();
    if (segments[next]) select(segments[next].id);
  };
  const ids = segments.slice(range.start, range.end).map((s) => s.id);
  const needsConfirmation = (s: typeof segments[number]) => !!s.translated_text?.trim()
    && ["stale", "context_stale"].includes(s.translation_status);
  const confirmTranslations = segments.some(needsConfirmation);
  return (
    <>
    <div className="subtitle-review-toolbar">
      <button type="button" className="button primary small" disabled={state.saving || !segments.some((s) => s.review_status !== "approved" || needsConfirmation(s))}
        onClick={() => store.getState().apply((d) => d.segments.reduce((next, s) => patchSegment(next, s.id, { review_status: "approved" }), d))}>
        {confirmTranslations ? "Confirm translations" : "Approve all"}
      </button>
      <small>{confirmTranslations ? "Confirm keeps the displayed translations for the current source and settings. Save changes to apply." : "Approve all confirms the subtitle text only. Save changes to apply."}</small>
    </div>
    <div
      ref={viewport}
      role="grid"
      aria-rowcount={segments.length}
      aria-colcount={3}
      aria-label="Subtitles"
      tabIndex={0}
      aria-activedescendant={selected ? `subtitle-${selected}` : undefined}
      onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
      onKeyDown={key}
      className="subtitle-timeline"
      style={{ overflowY: "auto", height: 224 }}
    >
      <div
        style={{ height: segments.length * ROW_HEIGHT, position: "relative" }}
      >
        {ids.map((id, i) => {
          const s = segments[range.start + i];
          const next = segments[range.start + i + 1];
          const duplicate = next && s.source_text.trim() === next.source_text.trim()
            && (s.translated_text ?? "").trim() === (next.translated_text ?? "").trim();
          const markers = [s.translation_status, s.review_status].filter(
            (x) => x !== "complete" && x !== "untouched",
          );
          return (
            <div
              key={id}
              id={`subtitle-${id}`}
              role="row"
              aria-rowindex={range.start + i + 1}
              className="subtitle-row"
              aria-selected={id === selected}
              onClick={() => select(id)}
              style={{
                position: "absolute",
                top: (range.start + i) * ROW_HEIGHT,
                height: ROW_HEIGHT,
                left: 0,
                right: 0,
                padding: "8px 12px",
                cursor: "pointer",
              }}
            >
              <div role="gridcell" className="subtitle-row-text">
                {s.translated_text || <em>{s.source_text}</em>}
              </div>
              <div role="gridcell" className="subtitle-row-actions" onClick={(e) => e.stopPropagation()}>
                {(["start_ms", "end_ms"] as const).map((field) => <input
                  key={`${id}:${field}:${s[field]}`} aria-label={`${field === "start_ms" ? "Start" : "End"} subtitle ${range.start + i + 1}`}
                  defaultValue={formatTimecode(s[field])} disabled={state.saving}
                  onBlur={(e) => {
                    const n = parseTimecode(e.currentTarget.value);
                    if (n === null || (field === "start_ms" ? n >= s.end_ms : n <= s.start_ms) || n < 0 || n > (state.history?.present.base.duration_ms ?? Infinity)) {
                      e.currentTarget.value = formatTimecode(s[field]); return;
                    }
                    store.getState().apply((d) => patchSegment(d, id, { [field]: n }));
                  }} />)}
                <button type="button" className="button secondary small" aria-label={`Approve subtitle ${range.start + i + 1}`} title="Approve this subtitle" disabled={state.saving || (s.review_status === "approved" && !needsConfirmation(s))}
                  onClick={() => store.getState().apply((d) => patchSegment(d, id, { review_status: "approved" }))}><Icon name="check" size={14} /></button>
                <button type="button" className="button danger small" aria-label={`Delete subtitle ${range.start + i + 1}`} title="Delete subtitle and its voice" disabled={state.saving}
                  onClick={() => { store.getState().apply((d) => deleteSegment(d, id)); if (selected === id) store.getState().select({ segmentId: next?.id ?? null }); }}><Icon name="trash" size={14} /></button>
                {duplicate && <button type="button" className="button secondary small" disabled={state.saving} title="Keep one reading from this start time through the next line’s end"
                  onClick={() => { let mergedId = id; store.getState().apply((d) => { const result = mergeSegments(d, [id, next.id]); mergedId = result.id; return result.draft; }); store.getState().select({ segmentId: mergedId }); }}>Merge repeat</button>}
              </div>
              <div role="gridcell" className="subtitle-row-status">{markers.map((m) => (
                <span className="chip" key={m} style={{ marginLeft: 6 }}>
                  {({ pending: "Needs translation", stale: "Translation changed", context_stale: "Context changed", failed: "Failed", needs_review: "Needs review", edited: "Edited", approved: "Approved" } as Record<string, string>)[m] ?? m}
                </span>
              ))}</div>
            </div>
          );
        })}
      </div>
    </div>
    </>
  );
}
