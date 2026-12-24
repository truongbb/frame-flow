import { useEffect, useId, useState, type RefObject } from "react";
import type { StoreApi } from "zustand/vanilla";
import type { ApiLike } from "@/lib/api/api-like";
import { useLocale, useT } from "@/i18n";
import { errorMessage } from "@/i18n/engine";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { VideoCanvasHandle } from "./preview/VideoCanvas";
import {
  insertLineBreak,
  deleteSegment,
  mergeSegments,
  patchSegment,
  proposeSplitText,
  splitSegment,
  type EditorDraft,
} from "./model";
import { regenerateVoice, retranslateWithNewContext } from "./actions";
import type { EditorStoreState } from "./store";
import { formatTimecode, parseTimecode } from "./SubtitleTimeline";
import { useMediaUrl } from "./preview/useMediaUrl";

const label = "text-sm font-medium text-text-strong";
const groupTitle = "text-sm font-semibold text-text-strong";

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
  const t = useT();
  const { locale } = useLocale();
  const id = useId();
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
      <section aria-label={t("studio.subtitles.inspector.label")}>
        <p className="text-sm text-muted">{t("studio.subtitles.inspector.empty")}</p>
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
  const seconds = (ms: number) => (ms / 1000).toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const apply = (fn: (x: EditorDraft) => EditorDraft, key?: string) =>
    store.getState().apply(fn, key);
  const setTime = (field: "start_ms" | "end_ms", value: string) => {
    const n = parseTimecode(value);
    if (n === null) {
      setErrors((e) => ({ ...e, [field]: t("studio.subtitles.inspector.invalidTimecode") }));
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
      setNotice(t("studio.subtitles.inspector.queued"));
    } catch (e) {
      // Engine text is shown as received unless its code has a translation.
      const code = (e as { code?: unknown } | null)?.code;
      const raw = e instanceof Error && e.message ? e.message : t("studio.subtitles.inspector.failed");
      setNotice(errorMessage(t, typeof code === "string" ? code : undefined, raw));
    }
  };
  const ids = { translated: `${id}-translated`, source: `${id}-source`, start: `${id}-start`, end: `${id}-end`, voice: `${id}-voice` };
  return (
    <section aria-label={t("studio.subtitles.inspector.label")} className="flex flex-col gap-4">
      <div role="group" aria-label={t("studio.subtitles.inspector.voicePlayer")} className="flex flex-col gap-2 rounded-md border border-border bg-surface-2 p-3">
        <div className="flex flex-col gap-0.5">
          <strong className={label}>{t("studio.subtitles.inspector.generatedVoice")}</strong>
          <small className="text-sm text-muted">{t(voiceState === "ready" ? "studio.subtitles.inspector.voiceReady" : "studio.subtitles.inspector.voiceNotReady")}</small>
        </div>
        {voiceMedia.url
          ? <audio className="w-full" src={voiceMedia.url} preload="metadata" controls aria-label={t("studio.subtitles.inspector.segmentVoice")}
              onError={() => setNotice(t("studio.subtitles.inspector.voiceLoadFailed"))} />
          : <span className="text-sm text-muted">{t("studio.subtitles.inspector.audioUnavailable")}</span>}
      </div>
      <p className="text-sm text-muted">{t("studio.subtitles.inspector.help")}</p>
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-1.5">
          <label htmlFor={ids.translated} className={label} title={t("studio.subtitles.inspector.vietnameseHint")}>{t("studio.subtitles.inspector.vietnamese")}</label>
          <Textarea
            id={ids.translated}
            aria-label={t("studio.subtitles.inspector.translatedText")}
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
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={ids.source} className={label} title={t("studio.subtitles.inspector.sourceHint")}>{t("studio.subtitles.inspector.source")}</label>
          <Textarea
            id={ids.source}
            aria-label={t("studio.subtitles.inspector.sourceText")}
            value={seg.source_text}
            onChange={(e) =>
              apply(
                (x) => patchSegment(x, seg.id, { source_text: e.target.value }),
                `text:${seg.id}:source_text`,
              )
            }
          />
        </div>
      </div>
      <div className="flex flex-col gap-3">
        <h4 className={groupTitle}>{t("studio.subtitles.inspector.timing")}</h4>
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.start} className={label}>{t("studio.subtitles.inspector.start")}</label>
            <Input
              id={ids.start}
              className="h-7"
              aria-label={t("studio.subtitles.inspector.startTime")}
              key={`start:${seg.start_ms}`}
              defaultValue={formatTimecode(seg.start_ms)}
              onBlur={(e) => setTime("start_ms", e.currentTarget.value)}
            />
            {errors.start_ms && <p role="alert" className="text-sm text-danger">{errors.start_ms}</p>}
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.end} className={label}>{t("studio.subtitles.inspector.end")}</label>
            <Input
              id={ids.end}
              className="h-7"
              aria-label={t("studio.subtitles.inspector.endTime")}
              key={`end:${seg.end_ms}`}
              defaultValue={formatTimecode(seg.end_ms)}
              onBlur={(e) => setTime("end_ms", e.currentTarget.value)}
            />
            {errors.end_ms && <p role="alert" className="text-sm text-danger">{errors.end_ms}</p>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            title={t("studio.subtitles.inspector.setStartHint")}
            onClick={() =>
              setTime(
                "start_ms",
                formatTimecode(player.current?.currentMs() ?? currentMs),
              )
            }
          >
            {t("studio.subtitles.inspector.setStart")}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            title={t("studio.subtitles.inspector.setEndHint")}
            onClick={() =>
              setTime(
                "end_ms",
                formatTimecode(player.current?.currentMs() ?? currentMs),
              )
            }
          >
            {t("studio.subtitles.inspector.setEnd")}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            title={t("studio.subtitles.inspector.splitHint")}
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
            {t("studio.subtitles.inspector.split")}
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            title={t("studio.subtitles.inspector.mergeHint")}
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
            {t("studio.subtitles.inspector.merge")}
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="sm"
            title={t("studio.subtitles.inspector.deleteHint")}
            onClick={() => {
              const index = d.segments.findIndex((s) => s.id === seg.id);
              store.getState().apply((x) => deleteSegment(x, seg.id));
              store.getState().select({ segmentId: d.segments[index + 1]?.id ?? d.segments[index - 1]?.id ?? null });
            }}
          >
            {t("studio.subtitles.inspector.delete")}
          </Button>
        </div>
      </div>
      <div className="flex flex-col gap-3">
        <h4 className={groupTitle}>{t("studio.subtitles.inspector.voiceReview")}</h4>
        {seg.voice_enabled && estimatedFittedMs > availableMs && <p className="text-sm text-muted">
          {t("studio.subtitles.inspector.estimate", { estimated: seconds(estimatedFittedMs), available: seconds(availableMs) })}
        </p>}
        <p className="text-sm text-muted">{t("studio.subtitles.inspector.voiceHelp")}</p>
        {voiceState === "failed" && <p role="status" className="text-sm text-danger">{t("studio.subtitles.inspector.voiceFailed")}</p>}
        <div className="flex items-center gap-2" title={t("studio.subtitles.inspector.voiceEnabledHint")}>
          <Switch
            id={ids.voice}
            checked={seg.voice_enabled}
            onCheckedChange={(on) =>
              apply((x) =>
                patchSegment(x, seg.id, { voice_enabled: on }),
              )
            }
          />
          <label htmlFor={ids.voice} className={label}>{t("studio.subtitles.inspector.voiceEnabled")}</label>
        </div>
        <div className="flex flex-wrap gap-2">
          {seg.review_status !== "approved" && !!seg.translated_text?.trim() && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                apply((x) => patchSegment(x, seg.id, { review_status: "approved" }))
              }
            >
              {t("studio.subtitles.inspector.approve")}
            </Button>
          )}
          {(seg.translation_status === "stale" ||
            seg.translation_status === "context_stale") && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                void action(() =>
                  retranslateWithNewContext(api, store, projectId, sourceId, [
                    seg.id,
                  ]),
                )
              }
            >
              {t("studio.subtitles.inspector.retranslate")}
            </Button>
          )}
          {(voiceState === "missing" || voiceState === "stale" || voiceState === "failed") && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() =>
                void action(() =>
                  regenerateVoice(api, store, projectId, sourceId, [seg.id]),
                )
              }
            >
              {t("studio.subtitles.inspector.regenerate")}
            </Button>
          )}
        </div>
      </div>
      {notice && (
        <p role="status" className="text-sm text-muted">
          {notice}
        </p>
      )}
      {voiceMedia.error && <p role="status" className="text-sm text-danger">{t("studio.subtitles.inspector.voiceLoadError")}</p>}
    </section>
  );
}
