import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from "react";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
export const ROW_HEIGHT = 56;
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
  const range = virtualRange(scrollTop, 560, ROW_HEIGHT, segments.length);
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
  };
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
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
  const ids = useMemo(
    () => segments.slice(range.start, range.end).map((s) => s.id),
    [segments, range.start, range.end],
  );
  return (
    <div
      ref={viewport}
      role="listbox"
      aria-label="Subtitles"
      tabIndex={0}
      aria-activedescendant={selected ? `subtitle-${selected}` : undefined}
      onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
      onKeyDown={key}
      style={{ overflowY: "auto", height: 560 }}
    >
      <div
        style={{ height: segments.length * ROW_HEIGHT, position: "relative" }}
      >
        {ids.map((id, i) => {
          const s = segments[range.start + i];
          const markers = [s.translation_status, s.review_status].filter(
            (x) => x !== "complete" && x !== "untouched",
          );
          return (
            <div
              key={id}
              id={`subtitle-${id}`}
              role="option"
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
              <span className="mono">
                {formatTimecode(s.start_ms)} – {formatTimecode(s.end_ms)}
              </span>
              <span style={{ marginLeft: 12 }}>
                {s.translated_text || <em>{s.source_text}</em>}
              </span>
              {markers.map((m) => (
                <span className="chip" key={m} style={{ marginLeft: 6 }}>
                  {m}
                </span>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}
