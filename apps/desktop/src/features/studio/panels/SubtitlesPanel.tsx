import { useCallback, useId, useRef, useState } from "react";
import { useT } from "@/i18n";
import { Switch } from "@/components/ui/switch";
import { Section } from "@/components/app/Section";
import { Icons } from "@/components/app/icons";
import { SubtitleInspector } from "@/features/editor/SubtitleInspector";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { ExtractionSection } from "./ExtractionSection";
import { PendingExtraction } from "./PendingExtraction";
import { TooLongLines } from "./TooLongLines";

/** One extraction request at a time across the panel: start, use new subtitles, keep current subtitles. */
export interface PanelAction {
  busy: boolean;
  run(work: () => Promise<void>): Promise<void>;
}

function usePanelAction(): PanelAction {
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const run = useCallback(async (work: () => Promise<void>) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    try { await work(); } finally { inFlight.current = false; setBusy(false); }
  }, []);
  return { busy, run };
}

/** The selected subtitle and the follow-playhead switch. The list itself is the docked timeline under the stage. */
function Segments() {
  const t = useT();
  const id = useId();
  const { api, projectId, sourceId, studio, editor, player } = useStudioContext();
  const segmentId = useEditorState((e) => e.selection.segmentId);
  // Only this part follows the playhead, so the extraction settings do not re-render on every tick.
  const currentMs = useStudio((s) => s.ui.currentMs);
  const follow = useStudio((s) => s.ui.follow);
  return (
    <Section icon={Icons.subtitles} title={t("studio.subtitles.segments.title")}>
      <div className="flex flex-col gap-1">
        <div className="flex items-center gap-2">
          <Switch id={`${id}-follow`} checked={follow} aria-describedby={`${id}-follow-help`}
            onCheckedChange={(on) => studio.getState().setUi({ follow: on })} />
          <label htmlFor={`${id}-follow`} className="text-sm font-medium text-text-strong">{t("studio.subtitles.segments.follow")}</label>
        </div>
        <p id={`${id}-follow-help`} className="text-sm text-muted">{t("studio.subtitles.segments.followHelp")}</p>
      </div>
      <SubtitleInspector key={segmentId} store={editor} api={api} projectId={projectId} sourceId={sourceId} player={player} currentMs={currentMs} />
    </Section>
  );
}

/** The Subtitles panel: lines whose voice does not fit, a pending replacement, the extraction settings, and the selected subtitle. */
export function SubtitlesPanel() {
  const action = usePanelAction();
  return (
    <div className="flex flex-col gap-3">
      <TooLongLines />
      <PendingExtraction action={action} />
      <ExtractionSection action={action} />
      <Segments />
    </div>
  );
}
