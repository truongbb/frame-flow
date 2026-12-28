import { useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from "react";
import type { StoreApi } from "zustand/vanilla";
import type { EditorStoreState } from "./store";
import { deleteSegment, isRepeat, mergeAllRepeats, mergeRepeat, patchSegment, repeatRuns } from "./model";
import { tooLongLines } from "./too-long";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { hasMessage, useT } from "@/i18n";
import { cn } from "@/lib/utils";
/** Two lines of text beside the row's buttons, then one line with the times and labels. */
export const ROW_HEIGHT = 84;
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
  /** Beside the video (wide windows) the list takes the height it is given instead of its own. */
  fill?: boolean;
}
const MARKER_COLOR: Record<string, "ok" | "warn" | "danger" | "info" | "accent"> = {
  approved: "ok", needs_review: "warn", stale: "warn", context_stale: "warn", failed: "danger", voice_failed: "danger", pending: "info", edited: "accent",
};
export function SubtitleTimeline({
  store,
  currentMs,
  follow,
  onSeek,
  fill = false,
}: SubtitleTimelineProps): JSX.Element {
  const t = useT();
  const [state, setState] = useState(store.getState());
  const [scrollTop, setScrollTop] = useState(0);
  const viewport = useRef<HTMLDivElement>(null);
  const [viewportHeight, setViewportHeight] = useState(280);
  const hasRows = !!state.history?.present.segments.length;
  /** Where a row is relative to the visible part: 0 in view, otherwise how the list must scroll; null when it is gone. */
  const offsetOf = useCallback((id: string | null, view: HTMLDivElement): number | null => {
    const index = store.getState().history?.present.segments.findIndex((s) => s.id === id) ?? -1;
    if (index < 0) return null;
    const above = index * ROW_HEIGHT - view.scrollTop;
    const below = (index + 1) * ROW_HEIGHT - (view.scrollTop + view.clientHeight);
    return above < 0 ? above : Math.max(0, below);
  }, [store]);
  /** A row waiting to be shown: the list cannot scroll while it is hidden. */
  const toReveal = useRef<string | null>(null);
  const revealNow = useCallback(() => {
    const view = viewport.current;
    if (!view?.clientHeight || !toReveal.current) return;
    view.scrollTop += offsetOf(toReveal.current, view) ?? 0;
    toReveal.current = null;
  }, [offsetOf]);
  useEffect(() => {
    const el = viewport.current;
    if (!el || !globalThis.ResizeObserver) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.height <= 0) return;
      setViewportHeight(entry.contentRect.height);
      revealNow();   // the list is on screen (again): a row chosen while it was hidden can be shown now
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasRows, revealNow]);
  useEffect(() => store.subscribe(setState), [store]);
  const segments = state.history?.present.segments ?? [];
  const selected = state.selection.segmentId ?? segments[0]?.id ?? null;
  const active = segments.findIndex(
    (s) => currentMs >= s.start_ms && currentMs < s.end_ms,
  );
  const range = virtualRange(scrollTop, viewportHeight, ROW_HEIGHT, segments.length);
  // Follows the playing subtitle, but never undoes a scroll: once the user scrolls its row out of view, the list stays
  // put until that row is in view again. Switching the option on goes to it at once.
  const activeId = segments[active]?.id;
  const followed = useRef<string | null>(null);
  const scrolledAway = useRef(false);
  useEffect(() => {
    if (!follow) { followed.current = null; scrolledAway.current = false; }
    const view = viewport.current;
    if (!follow || !activeId || !view) return;
    // New subtitles (another extraction): what was scrolled away from is gone.
    if (offsetOf(followed.current, view) === null) scrolledAway.current = false;
    followed.current = activeId;
    const offset = offsetOf(activeId, view) ?? 0;
    if (offset === 0) scrolledAway.current = false;
    else if (!scrolledAway.current) view.scrollTop += offset;
  }, [follow, activeId, active, viewportHeight, offsetOf]);   // `active`: an edit above can move the row
  // A row selected elsewhere (the review screen, the inspector) comes into view; one clicked here already is. On opening,
  // the playing row goes first while the list follows it.
  const chosen = state.selection.segmentId;
  const opened = useRef(false);
  const playing = follow ? activeId : undefined;
  useEffect(() => {
    toReveal.current = opened.current ? chosen : playing ?? chosen;
    opened.current = true;
    revealNow();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `playing` only matters on opening; the effect above follows it after that
  }, [chosen, revealNow]);
  const onScroll = (view: HTMLDivElement) => {
    setScrollTop(view.scrollTop);
    const offset = offsetOf(followed.current, view);
    // Away means out of view altogether; a row that is partly cut off still counts as followed.
    scrolledAway.current = offset !== null && Math.abs(offset) >= ROW_HEIGHT;
  };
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
  // Approving confirms the translation: without one there is nothing to approve yet, and it would lock the line for the AI.
  const canApprove = (s: typeof segments[number]) => !!s.translated_text?.trim() && (s.review_status !== "approved" || needsConfirmation(s));
  const untranslated = segments.length > 0 && !segments.some((s) => s.translated_text?.trim());
  const repeats = repeatRuns(segments).reduce((n, run) => n + run.length - 1, 0);
  const present = state.history?.present;
  const tooLong = useMemo(() => new Set(present ? tooLongLines(present).map((line) => line.segment.id) : []), [present]);
  const marker = (m: string) => { const key = `studio.timeline.markers.${m}`; return hasMessage(key) ? t(key) : m; };
  return (
    <>
    <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border px-3 py-1.5">
      <Button type="button" size="sm" disabled={state.saving || !segments.some(canApprove)}
        onClick={() => store.getState().apply((d) => d.segments.filter(canApprove).reduce((next, s) => patchSegment(next, s.id, { review_status: "approved" }), d))}>
        {t(confirmTranslations ? "studio.timeline.confirmTranslations" : "studio.timeline.approveAll")}
      </Button>
      {repeats > 0 && <Button type="button" size="sm" variant="outline" disabled={state.saving} title={t("studio.timeline.mergeAllHint")}
        onClick={() => { store.getState().apply(mergeAllRepeats); store.getState().select({ segmentId: null }); }}>
        <Icons.merge aria-hidden />{t.plural("studio.timeline.mergeAll", repeats)}
      </Button>}
      <small className="min-w-0 text-xs text-muted">{t(untranslated ? "studio.timeline.approveNeedsTranslation" : confirmTranslations ? "studio.timeline.confirmHint" : "studio.timeline.approveAllHint")}</small>
    </div>
    <div
      ref={viewport}
      role="grid"
      aria-rowcount={segments.length}
      aria-colcount={4}
      aria-label={t("studio.timeline.grid")}
      tabIndex={0}
      aria-activedescendant={selected ? `subtitle-${selected}` : undefined}
      onScroll={(e) => onScroll(e.currentTarget)}
      onKeyDown={key}
      className={cn("h-56 min-h-0 overflow-y-auto outline-none focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:ring-inset", fill && "xl:h-auto xl:flex-1")}
    >
      <div className="relative" style={{ height: segments.length * ROW_HEIGHT }}>
        {ids.map((id, i) => {
          const s = segments[range.start + i];
          const next = segments[range.start + i + 1];
          const row = range.start + i + 1;
          const duplicate = next && isRepeat(s, next);
          // The row has room for little: a voice that does not fit comes first, and a line without a translation has nothing to review.
          const statuses: string[] = tooLong.has(id) ? ["voice_failed"] : s.translation_status === "pending" ? ["pending"] : [s.translation_status, s.review_status];
          const markers = statuses.filter((x) => x !== "complete" && x !== "untouched");
          return (
            <div
              key={id}
              id={`subtitle-${id}`}
              role="row"
              aria-rowindex={row}
              aria-selected={id === selected}
              onClick={() => select(id)}
              className="absolute inset-x-0 flex cursor-pointer flex-col justify-center gap-1 border-b border-border px-3 py-1.5 hover:bg-surface-2 aria-selected:bg-accent-tint-strong aria-selected:before:absolute aria-selected:before:inset-y-0 aria-selected:before:left-0 aria-selected:before:w-1 aria-selected:before:bg-accent"
              style={{ top: (range.start + i) * ROW_HEIGHT, height: ROW_HEIGHT }}
            >
              <div className="flex min-w-0 items-start gap-2">
              <div role="gridcell" className="line-clamp-2 min-w-0 flex-1 text-base text-text-body">
                {s.translated_text || <em className="text-muted">{s.source_text}</em>}
              </div>
              <div role="gridcell" className="flex shrink-0 items-center" onClick={(e) => e.stopPropagation()}>
                {duplicate && <IconButton icon={Icons.merge} size="sm" label="studio.timeline.mergeRepeat" tooltip={t("studio.timeline.mergeRepeatHint")}
                  disabled={state.saving}
                  onClick={() => { let mergedId = id; store.getState().apply((d) => { const result = mergeRepeat(d, [id, next.id]); mergedId = result.id; return result.draft; }); store.getState().select({ segmentId: mergedId }); }} />}
                <IconButton icon={Icons.confirm} size="sm" label={t("studio.timeline.approve", { n: row })} tooltip={t("studio.timeline.approveHint")}
                  disabled={state.saving || !canApprove(s)} disabledReason={s.translated_text?.trim() ? null : t("studio.timeline.approveNeedsTranslation")}
                  onClick={() => store.getState().apply((d) => patchSegment(d, id, { review_status: "approved" }))} />
                <IconButton icon={Icons.delete} variant="destructive" size="sm" label={t("studio.timeline.delete", { n: row })} tooltip={t("studio.timeline.deleteHint")}
                  className="text-danger hover:bg-danger-bg hover:text-danger" disabled={state.saving}
                  onClick={() => { store.getState().apply((d) => deleteSegment(d, id)); if (selected === id) store.getState().select({ segmentId: next?.id ?? null }); }} />
              </div>
              </div>
              <div className="flex min-w-0 items-center gap-1.5">
              <div role="gridcell" className="flex shrink-0 items-center gap-1" onClick={(e) => e.stopPropagation()}>
                {(["start_ms", "end_ms"] as const).map((field) => <input
                  key={`${id}:${field}:${s[field]}`} aria-label={t(field === "start_ms" ? "studio.timeline.start" : "studio.timeline.end", { n: row })}
                  defaultValue={formatTimecode(s[field])} disabled={state.saving}
                  className="h-6 w-18 rounded-md border border-border-strong bg-surface px-1.5 text-xs tabular-nums outline-none focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent/40 disabled:opacity-50"
                  onBlur={(e) => {
                    const n = parseTimecode(e.currentTarget.value);
                    if (n === null || (field === "start_ms" ? n >= s.end_ms : n <= s.start_ms) || n < 0 || n > (state.history?.present.base.duration_ms ?? Infinity)) {
                      e.currentTarget.value = formatTimecode(s[field]); return;
                    }
                    store.getState().apply((d) => patchSegment(d, id, { [field]: n }));
                  }} />)}
              </div>
              <div role="gridcell" className="flex min-w-0 items-center gap-1">
                {s.region_id && <Badge variant="info" className="min-w-0 shrink px-1.5">
                  <span className="truncate">{t(state.history?.present.render_spec.subtitle_regions.find((r) => r.id === s.region_id)?.kind === "dialogue"
                    ? "studio.regions.captionRegionDialogue" : "studio.regions.captionRegionLabel")}</span>
                </Badge>}
                {markers.map((m) => <Badge variant={MARKER_COLOR[m] ?? "neutral"} key={m} title={marker(m)} className="min-w-0 shrink px-1.5"><span className="truncate">{marker(m)}</span></Badge>)}
              </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
    </>
  );
}
