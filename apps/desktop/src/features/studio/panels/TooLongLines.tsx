import { useMemo } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatTimecode } from "@/features/editor/SubtitleTimeline";
import { speakFaster, speedThatFits, startEarlier, tooLongLines } from "@/features/editor/too-long";
import { useLocale, useT } from "@/i18n";
import { Icons } from "@/components/app/icons";
import { Section } from "@/components/app/Section";
import { useEditorState, useStudioContext } from "../StudioContext";

/** Lines whose voice is longer than their time: which ones, and what makes them fit. Gone when there are none. */
export function TooLongLines() {
  const t = useT();
  const { locale } = useLocale();
  const { editor, player } = useStudioContext();
  const draft = useEditorState((e) => e.history?.present ?? null);
  const selected = useEditorState((e) => e.selection.segmentId);
  const saving = useEditorState((e) => e.saving);
  const lines = useMemo(() => draft ? tooLongLines(draft) : [], [draft]);
  // Known from the saved video, so the card stays to say what is next once the draft makes room for every line.
  const waiting = !!draft && draft.segments.some((s) => s.voice_enabled && s.committed?.voice.state === "failed");
  if (!waiting) return null;
  const number = (value: number, digits: number) => value.toLocaleString(locale, { minimumFractionDigits: digits, maximumFractionDigits: 2 });
  const earlier = lines.filter((line) => line.earlierStartMs !== null).length;
  const speed = speedThatFits(lines);
  const stuck = lines.some((line) => line.earlierStartMs === null && (speed === null || line.neededSpeed > speed));
  const open = (id: string, startMs: number) => {
    editor.getState().select({ segmentId: id });
    player.current?.seek(startMs);
  };
  return (
    <Section icon={Icons.warning} title={t("studio.subtitles.tooLong.title")}>
      {lines.length === 0
        ? <p role="status" className="m-0 text-sm text-ok">{t("studio.subtitles.tooLong.fits")}</p>
        : <>
          <p className="m-0 text-sm text-muted">{t("studio.subtitles.tooLong.intro")}</p>
          <ul className="m-0 flex max-h-60 list-none flex-col gap-1.5 overflow-y-auto p-0">
            {lines.map(({ segment, voiceMs, availableMs }) => (
              <li key={segment.id}>
                <button type="button" aria-pressed={segment.id === selected} onClick={() => open(segment.id, segment.start_ms)}
                  className="flex w-full cursor-pointer flex-col gap-1 rounded-md border border-border bg-surface p-2 text-left hover:bg-surface-2 aria-pressed:border-accent aria-pressed:bg-accent-tint">
                  <span className="flex w-full items-center justify-between gap-2">
                    <span className="text-sm font-medium tabular-nums text-text-strong">{formatTimecode(segment.start_ms)}</span>
                    <Badge variant="danger">{t("studio.subtitles.tooLong.lengths", { voice: number(voiceMs / 1000, 1), available: number(availableMs / 1000, 1) })}</Badge>
                  </span>
                  <span className="line-clamp-2 text-sm text-text-body">{segment.translated_text}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="flex flex-col items-start gap-1.5">
            {earlier > 0 && <>
              <Button type="button" size="sm" disabled={saving} onClick={() => editor.getState().apply(startEarlier)}>{t.plural("studio.subtitles.tooLong.earlier", earlier)}</Button>
              <p className="m-0 text-sm text-muted">{t("studio.subtitles.tooLong.earlierHint")}</p>
            </>}
            {speed !== null && <>
              <Button type="button" size="sm" variant="outline" disabled={saving} onClick={() => editor.getState().apply(speakFaster)}>{t("studio.subtitles.tooLong.faster", { speed: number(speed, 1) })}</Button>
              <p className="m-0 text-sm text-muted">{t("studio.subtitles.tooLong.fasterHint")}</p>
            </>}
            {stuck && <p className="m-0 text-sm text-muted">{t("studio.subtitles.tooLong.stuck")}</p>}
          </div>
        </>}
    </Section>
  );
}
