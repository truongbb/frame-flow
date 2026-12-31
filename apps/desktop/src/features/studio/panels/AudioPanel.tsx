import { useEffect, useId, useRef, useState } from "react";
import { useT } from "@/i18n";
import { engineText, errorMessage, jobStateLabel, jobStepLabel } from "@/i18n/engine";
import type { ApiError } from "@/lib/api/errors";
import type { LocalizationSettings, SourceDetail } from "@/lib/api/types";
import { JobProgress } from "@/lib/ui/JobProgress";
import { toApiError, useResource } from "@/lib/use-resource";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/app/Field";
import { Section } from "@/components/app/Section";
import { NativeSelect } from "@/components/app/NativeSelect";
import { Icons } from "@/components/app/icons";
import { AddedMusicFields, AudioMixFields, VoiceSettingsFields, VoiceTrackPlayer } from "@/features/editor/AudioFields";
import { updateAudio } from "@/features/editor/model";
import { ListenButton } from "@/features/editor/ListenButton";
import { VOLUME_PREVIEW_SCOPE } from "@/features/editor/use-volume-preview";
import { useStudioVolumePreview } from "../use-studio-volume-preview";
import { ErrorBanner } from "@/lib/ui/ErrorBanner";
import { ACTIVE_JOB_STATES, JOB_TERMINAL_OR_REVIEW } from "@/features/jobs/states";
import { useJob } from "@/features/jobs/sync-context";
import { useSyncStore, type JobEntry } from "@/features/jobs/sync-store";
import { getProviderSettings, getVoiceEngines, getWorkflowSettings } from "@/features/settings/api";
import { fetchVoiceBlob, listVoices } from "@/features/voices/api";
import { VoiceEngineField } from "@/features/sources/VoiceEngineField";
import { CLONE_PROVIDERS } from "@/features/sources/video-setup-model";
import { voiceByContent } from "../preset-status";
import { specOf } from "../save-model";
import { defaultLibraryName, selectConflict, selectDirty, selectDirtyOutsideEditor } from "../studio-store";
import { useEditorState, useStudio, useStudioContext } from "../StudioContext";
import { useStudioSelector, useStudioSpec } from "../use-studio-spec";
import { ReferenceVoice } from "./ReferenceVoice";

/** Jobs that write the video or its voice: a voice action waits for them. */
const VIDEO_JOB_KINDS = ["render", "preview_render", "tts"];

/** The Audio & voice panel: the mix, the voice and its settings, the reference voice, and the generated voice track. */
export function AudioPanel() {
  const detail = useStudio((s) => s.detail);
  if (!detail) return null;
  return <div className="flex flex-col gap-3">
    <Mix />
    <Voice detail={detail} />
    <Reference />
    <VoiceTrack detail={detail} />
  </div>;
}

const isCloneVoice = (settings: LocalizationSettings | null) => !settings || CLONE_PROVIDERS.includes(settings.voice.provider);
const useLocalization = () => useStudioSelector((s) => s.localization());
/** The states in which the store drops run actions: engine, reference and voice (studio-store.ts `run`, `videoAction`). */
const useActionsBlocked = () => useStudioSelector((s, e) =>
  s.saving || s.busy || !!s.video.busy || e.saving || s.detail?.workflow_status === "ai_running");

/** A level the in-app player cannot reach: it stops at 100% (preview/sync.ts `previewScale`). */
const aboveFull = (audio: { original_volume: number; voice_volume: number; music_artifact_id?: string | null; music_volume: number }) =>
  audio.original_volume > 1 || audio.voice_volume > 1 || (!!audio.music_artifact_id && audio.music_volume > 1);

function Mix() {
  const t = useT();
  const { api, projectId, studio } = useStudioContext();
  const spec = useStudioSpec();
  // Sliders are not form controls, so the panel fieldset does not reach them: disabled here in the same states.
  const blocked = useStudioSelector((s, e) => s.saving || s.busy || e.saving || s.detail?.workflow_status === "ai_running");
  // Until the video is processed the audio is never separated yet: the pipeline does that for the mode chosen here
  //, so a missing separation only limits the modes once the editor owns the spec.
  const separation = useStudioSelector((s, e) => {
    const state = e.derivedResources?.editor.dependencies.separation ?? "not_needed";
    return state === "missing" && s.owner() === "setup" ? "not_needed" : state;
  });
  const edit = (patch: Partial<typeof spec.audio>, key?: string) => studio.getState().editSpec(specOf((d) => updateAudio(d, patch)), key);
  const listen = useStudioVolumePreview();
  return <>
    <Section icon={Icons.audio} title={t("studio.audio.mix")}>
      {/* A press inside this block (the sliders and Listen) keeps the sound going; anywhere else stops it. */}
      <div {...VOLUME_PREVIEW_SCOPE}>
        <AudioMixFields audio={spec.audio} separation={separation} disabled={blocked} onChange={edit} />
      </div>
      <ListenButton preview={listen} disabled={blocked} help={t("studio.audio.listenHelp")} />
      {aboveFull(spec.audio) && <p className="text-sm text-muted" role="note">{t("studio.audio.previewCeiling")}</p>}
    </Section>
    <Section icon={Icons.audio} title={t("studio.audio.addedMusic")}>
      <AddedMusicFields api={api} projectId={projectId} audio={spec.audio} disabled={blocked} onChange={edit} />
    </Section>
  </>;
}

function Voice({ detail }: { detail: SourceDetail }) {
  const t = useT();
  const id = useId();
  const { api, studio } = useStudioContext();
  const settings = useLocalization();
  const blocked = useActionsBlocked();
  const providers = useResource(() => getProviderSettings(api).then((r) => r.providers).catch(() => null), [api]);
  const engines = useResource(() => getVoiceEngines(api).then((r) => r.engines).catch(() => null), [api]);
  const workflow = useResource(() => getWorkflowSettings(api).catch(() => null), [api]);

  const voice = settings?.voice;
  const engine = detail.voice_engine;
  // Without an override the video follows Settings; while a saved override exists Settings' own engine is only known
  // from /settings/workflow.
  const settingsEngine = workflow.data?.voice_engine ?? (detail.voice_engine === null ? detail.effective_voice_engine : null);
  const tts = providers.data?.filter((p) => p.role === "tts") ?? [];
  const voices = tts.find((p) => p.provider_id === voice?.provider)?.capabilities.voices ?? [];
  const setVoice = (patch: Partial<LocalizationSettings["voice"]>) => {
    const current = studio.getState().localization();
    if (current) studio.getState().editLocalization({ ...current, voice: { ...current.voice, ...patch } });
  };
  return <Section icon={Icons.voice} title={t("studio.audio.voice")}>
    {isCloneVoice(settings)
      ? <VoiceEngineField value={engine} settingsEngine={settingsEngine} applied={engine ?? settingsEngine ?? detail.effective_voice_engine}
          engines={engines.data ?? null} busy={blocked} onChange={(e) => void studio.getState().setEngine(e)} />
      : voice && <Field label={t("studio.audio.provider")} htmlFor={`${id}-provider`}>
          <NativeSelect id={`${id}-provider`} className="h-7 text-sm" value={voice.provider} onChange={(e) => setVoice({ provider: e.target.value })}>
            {!tts.some((p) => p.provider_id === voice.provider) && <option value={voice.provider}>{voice.provider}</option>}
            {tts.map((p) => <option key={p.provider_id} value={p.provider_id}>{p.provider_id}</option>)}
          </NativeSelect>
        </Field>}
    {voice && voices.length > 0 && <Field label={t("studio.audio.voiceName")} htmlFor={`${id}-voice`}>
      <NativeSelect id={`${id}-voice`} className="h-7 text-sm" value={voice.voice_id} onChange={(e) => setVoice({ voice_id: e.target.value })}>
        {!voices.some((v) => v.voice_id === voice.voice_id) && <option value={voice.voice_id}>{voice.voice_id}</option>}
        {voices.map((v) => <option key={v.voice_id} value={v.voice_id}>{engineText(t, v.label)}</option>)}
      </NativeSelect>
    </Field>}
    {settings && <VoiceSettingsFields settings={settings} onChange={(next) => studio.getState().editLocalization(next)} />}
  </Section>;
}

function Reference() {
  const t = useT();
  const { api, projectId, studio } = useStudioContext();
  const settings = useLocalization();
  const pending = useStudio((s) => s.reference);
  const blocked = useActionsBlocked();
  const dirty = useStudioSelector(selectDirty);
  const conflict = useStudioSelector(selectConflict);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const voices = useResource(() => listVoices(api), [api]);
  const saveToLibrary = useStudio((s) => s.saveToLibrary);

  // The library voice the saved reference was copied from, matched by its content.
  const saved = settings?.voice;
  const savedSha = saved?.reference_artifact_id ? saved.reference_sha256 ?? null : null;
  const matchId = voiceByContent(voices.data ?? [], savedSha, saved?.reference_text)?.id ?? null;
  // A Save can add a voice to the library: read it again when the saved clip changes, and when the waiting clip has
  // become a library voice (the library took it, but the video's own upload failed).
  const lastVoice = useRef(`${savedSha}|${pending.libraryVoiceId}`);
  useEffect(() => {
    const now = `${savedSha}|${pending.libraryVoiceId}`;
    if (lastVoice.current !== now) { lastVoice.current = now; void voices.reload(); }
  }, [savedSha, pending.libraryVoiceId, voices.reload]); // eslint-disable-line react-hooks/exhaustive-deps

  // Unknown engine text is shown as received.
  const fail = (e: ApiError) => setError(errorMessage(t, e.code, e.message));
  const pick = async (voiceId: string) => {
    const voice = voices.data?.find((v) => v.id === voiceId);
    if (!voice) return;
    if (!voice.transcript || voice.needs_replacement) { setError(t("studio.audio.libraryReplace")); return; }
    setPicking(true); setError(null);
    try {
      const blob = await fetchVoiceBlob(api, voice.id);
      // The store ignores a reference set while a Save runs.
      if (studio.getState().saving) { setError(t("studio.audio.libraryRetry")); return; }
      const file = new File([blob], `${voice.name}.wav`, { type: blob.type || "audio/wav" });
      studio.getState().setReference({ file, transcript: voice.transcript, libraryVoiceId: voice.id });
    } catch (e) { fail(toApiError(e)); } finally { setPicking(false); }
  };
  const write = async (action: Promise<ApiError | null>) => {
    setError(null);
    const failed = await action;
    if (failed) fail(failed);
  };
  return <Section icon={Icons.voice} title={t("studio.audio.reference")}>
    <ErrorBanner error={voices.error} onRetry={() => void voices.reload()} />
    <ReferenceVoice projectId={projectId} voice={saved ?? null} cloneVoice={isCloneVoice(settings)}
      pending={pending} onPending={(patch) => {
        setError(null);
        // A new file is from outside the library, whatever the previous one was.
        const reference = studio.getState().reference;
        studio.getState().setReference({ ...reference, ...("file" in patch ? { libraryVoiceId: null } : {}), ...patch });
        // A chosen "save to library" follows the new file's name.
        if ("file" in patch && studio.getState().saveToLibrary) {
          studio.getState().setSaveToLibrary(patch.file ? { name: defaultLibraryName(patch.file) } : null);
        }
      }}
      library={voices.data ?? null} selectedLibraryId={pending.file ? pending.libraryVoiceId : matchId}
      libraryBusy={picking} onSelectLibrary={(voiceId) => void pick(voiceId)}
      saveToLibrary={saveToLibrary} onSaveToLibrary={(v) => studio.getState().setSaveToLibrary(v)}
      canRemove={!blocked && !dirty && !conflict && !picking} removeHint={dirty ? t("studio.audio.removeSaveFirst") : null}
      onRemove={() => void write(studio.getState().clearReference())}
      onSaveNow={() => void write(studio.getState().saveReferenceNow())} canSaveNow={!blocked && !conflict && !picking}
      error={error} />
  </Section>;
}

/** The voice job to follow: the newest one the video lists, or the one just queued here until the list has it. */
function trackedVoiceJob(detail: SourceDetail, queuedId: string | null) {
  const newest = detail.jobs.filter((j) => j.kind === "tts" && j.state !== "created")
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null;
  return queuedId && !detail.jobs.some((j) => j.id === queuedId) ? { id: queuedId, job: null } : { id: newest?.id ?? null, job: newest };
}

function VoiceTrack({ detail }: { detail: SourceDetail }) {
  const t = useT();
  const { projectId, sourceId, studio, editor } = useStudioContext();
  const blocked = useActionsBlocked();
  const unsaved = useStudioSelector(selectDirtyOutsideEditor);
  const conflict = useStudioSelector(selectConflict);
  const video = useStudio((s) => s.video);
  const player = useEditorState((e) => e.derivedResources?.editor.dependencies.voice_track);
  const track = useEditorState((e) => e.derivedResources?.preview.dependencies.voice_track);
  const outputs = useEditorState((e) => e.derivedResources?.preview.dependencies);
  const hasVoicedText = useEditorState((e) => !!e.history?.present.segments.some((s) => s.voice_enabled && s.translated_text?.trim()));

  const tracked = trackedVoiceJob(detail, video.voiceJobId);
  const job = useJob(tracked.id, tracked.job);
  const running = !!tracked.id && (!job || ACTIVE_JOB_STATES.has(job.state));
  // The voice job may end without an event (a snapshot after a reconnect): then the audio and the video's jobs are re-read here.
  const wasRunning = useRef<string | null>(null);
  const jobState = job?.state;
  useEffect(() => {
    if (running) { wasRunning.current = tracked.id; return; }
    if (!jobState || !JOB_TERMINAL_OR_REVIEW.has(jobState) || wasRunning.current !== tracked.id) return;
    wasRunning.current = null;
    editor.getState().onJobEvent({ source_video_id: sourceId, state: jobState });
    void studio.getState().reloadDetail();
  }, [running, jobState, tracked.id, editor, studio, sourceId]);

  const jobs = useSyncStore((s) => s.jobs);
  const videoJobRunning = detail.jobs.some((j) => VIDEO_JOB_KINDS.includes(j.kind) && ACTIVE_JOB_STATES.has(jobs[j.id]?.state ?? j.state));
  const queued = video.jobId ? jobs[video.jobId] : undefined;
  const queuedAction = !!video.jobId && (!queued || ACTIVE_JOB_STATES.has(queued.state));
  const outputPending = [outputs?.preview_render.job_state, outputs?.render.job_state].some((s) => !!s && ACTIVE_JOB_STATES.has(s));
  const disabled = blocked || unsaved || conflict || running || videoJobRunning || queuedAction || outputPending;
  const engineChanged = !!track?.engine_changed;
  const starting = video.busy === "voice";
  const rebuilding = video.busy === "rebuild";
  return <Section icon={Icons.voice} title={t("studio.audio.track")}>
    {player?.state === "current" && player.artifact_id && <VoiceTrackPlayer key={player.artifact_id} projectId={projectId} artifactId={player.artifact_id} />}
    <p className="text-sm text-muted">{t("studio.audio.trackHelp")}</p>
    <VoiceJob job={job} running={running} />
    <div className="flex flex-wrap gap-2">
      <Button type="button" size="sm" disabled={disabled || !hasVoicedText} onClick={() => void studio.getState().generateVoice()}>
        <Icons.voice aria-hidden="true" />{t(starting ? "studio.audio.starting" : running ? "studio.audio.generating" : "studio.audio.generate")}
      </Button>
      {track?.state === "stale" && <Button type="button" variant="outline" size="sm" disabled={disabled || (engineChanged && !hasVoicedText)}
        onClick={() => void studio.getState().rebuildVoiceTrack()}>
        {engineChanged ? <Icons.regenerate aria-hidden="true" /> : <Icons.refresh aria-hidden="true" />}
        {t(engineChanged ? (rebuilding ? "studio.audio.starting" : "studio.audio.regenerate") : rebuilding ? "studio.audio.rebuilding" : "studio.audio.rebuild")}
      </Button>}
    </div>
    {unsaved ? <p className="text-sm text-muted">{t("studio.audio.saveFirst")}</p>
      : !hasVoicedText && <p className="text-sm text-muted">{t("studio.errors.noVoiceSegments")}</p>}
  </Section>;
}

/** The followed voice job: its progress while it runs, or why it stopped. */
export function VoiceJob({ job, running }: { job: JobEntry | null; running: boolean }) {
  const t = useT();
  if (running) {
    const label = job?.step ? jobStepLabel(t, job.step) : t("studio.audio.queued");
    return <JobProgress label={label} progress={job?.state === "running" ? job.progress : null} startedAt={job?.startedAt} />;
  }
  if (!job || !["waiting_review", "failed", "cancelled"].includes(job.state)) return null;
  const code = job.job?.error_code;
  return <div role="alert" className="flex flex-col gap-1 text-sm text-danger wrap-anywhere">
    <p>{code ? errorMessage(t, code, engineText(t, job.job?.error_detail || code)) : jobStateLabel(t, job.state)}</p>
    {code && <p className="text-muted">{t("studio.audio.errorHelp")}</p>}
  </div>;
}
