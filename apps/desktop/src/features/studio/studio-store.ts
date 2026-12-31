// The studio's store: the setup and extraction drafts next to the editor store, one ordered Save
// that carries every draft onto each newer server revision, and the actions of today's setup,
// extraction and editor tabs.
import { readTimelineSide, type TimelineSide } from "./timeline-side";
import { createStore, type StoreApi } from "zustand/vanilla";
import type { ApiLike } from "@/lib/api/api-like";
import { isRevisionConflict, type ApiError } from "@/lib/api/errors";
import type {
  EditorState, LocalizationSettings, MaterializePresetResponse, ModelState, Preset, SourceDetail, SourceStartResponse, SubtitleStyle, VoiceReferenceResponse, Watermark,
} from "@/lib/api/types";
import type { NormRect } from "@/lib/geometry";
import { toApiError } from "@/lib/use-resource";
import { notify } from "@/lib/ui/notifications";
import { hasMessage, translate, type MessageKey } from "@/i18n";
import { engineText } from "@/i18n/engine";
import { useSyncStore } from "@/features/jobs/sync-store";
import { listModels } from "@/features/settings/api";
import {
  getEditorState, getSource, putSourceVoiceEngine, putSourceWorkflow, saveExtractionConfig, saveSetup, startSource,
  uploadSourceVoiceReference, type VoiceEngine, activateExtraction, startExtraction, clearSourceVoiceReference,
} from "@/features/sources/api";
import {
  applyPreset, draftFromServer, OCR_MODES, releasedStyleFields, resolvePlacedForSize, sameDraft, setupErrors, setupPayload, stableJson, type SetupBoxKind, type SetupDraft,
} from "@/features/sources/video-setup-model";
import {
  formFromConfig, needsAsr, needsOcr, sameForm, validateExtractionForm, withDefaultModels, type ExtractionFormValue,
} from "@/features/sources/extraction-form";
import {
  completeRenderSpec, deepEqual, isDirty, libraryIdOf, missingLibraryCopies, missingLibrarySubtitleFont, pruneLibraryStyleFields, setLocalization, specDirty, stripWatermarkUi,
  withLibraryId, withServerReference, type DraftRenderSpec,
} from "@/features/editor/model";
import { EditorConflictError, type EditorStoreState } from "@/features/editor/store";
import type { StageMode } from "@/features/editor/preview/geometry";
import { exportFullVideo, generateAllVoices, rebuildVoiceTrack, renderPreview } from "@/features/editor/actions";
import { rebaseValue, specOwner, type SaveAllResult, type SaveNotice, type SavePart, type SpecOwner } from "./save-model";
import { putAppliedPreset, type AppliedPreset } from "./api";
import { isInstalled, resolvedModel } from "./preset-status";
import { createVoice } from "@/features/voices/api";
import { watermarkFromSource } from "@/features/watermark-library/api";
import { styleFromSource } from "@/features/subtitle-style-library/api";
import * as libraryApi from "./library-api";

/** The steps a video can be restarted from: "translate" reruns the whole AI, "voice" keeps the approved translation,
 *  "preview" only renders the preview again. */
export type RestartStep = "translate" | "voice" | "preview";

/** A clip and its transcript waiting for Save. `libraryVoiceId`: the library voice the clip was copied from (a pick or an
 *  applied preset's voice), so the Audio panel and the preset chip can tell it from a file chosen outside the library.
 *  `fromPreset`: an applied preset brought that library voice, so applying another preset drops it. */
export interface PendingReference { file: File | null; transcript: string; libraryVoiceId: string | null; fromPreset?: true }
/** What callers pass to `setReference`: no `libraryVoiceId` means a file from outside the library. */
export type PendingReferenceInput = Omit<PendingReference, "libraryVoiceId"> & { libraryVoiceId?: string | null };
/** The waiting clip is to be added to the voice library under this name when it is saved (only a clip from outside the library). */
export interface SaveToLibrary { name: string }
/** The engine's limit on a library voice's name. */
export const LIBRARY_NAME_MAX = 120;
/** The name a clip gets in the voice library unless the user types another: its file name without the extension. */
export const defaultLibraryName = (file: File) => file.name.replace(/\.[^.]*$/, "").trim().slice(0, LIBRARY_NAME_MAX);
/** What the Subtitles panel shows after an extraction request: the job it queued, or why nothing happened. */
export interface ExtractionRequestResult { jobId?: string; notice?: MessageKey; error?: ApiError }
/** One drawing target: the OCR search area is the subtitle box (see extractionValue), so there is no separate OCR target. */
export type DrawTarget = "boxes";

/** The extraction value that is validated, compared and saved. Its region is never edited on its own:
 *  OCR modes read inside the subtitle box (engine services/setup.py:105-123), other modes send null. */
export function extractionValue(form: ExtractionFormValue, subtitleBox: NormRect | null): ExtractionFormValue {
  return { ...form, region: OCR_MODES.has(form.mode) ? subtitleBox : null };
}

type VideoBusy = "preview" | "export" | "voice" | "rebuild";
export interface StudioState {
  status: "loading" | "ready" | "error"; error: ApiError | null;
  detail: SourceDetail | null; models: ModelState[];
  setup: { draft: SetupDraft | null; baseline: SetupDraft | null; conflict: boolean };
  extraction: { form: ExtractionFormValue | null; baseline: ExtractionFormValue | null; savedRevision: number | null;
                serverErrors: Record<string, string[]>; conflict: number | null };
  noteEdit: string | null; reference: PendingReference;
  saveToLibrary: SaveToLibrary | null;
  /** The preset the last Apply chose, with its revision at that moment, until Save records it (spec §6.3). */
  appliedPresetPending: AppliedPreset | null;
  saving: boolean; saveFailure: { part: SavePart; message: string } | null; busy: boolean;
  /** `sample`: the stage shows a sample subtitle over the whole video instead of the real ones. */
  ui: { stageMode: StageMode; draw: DrawTarget | null; sample: boolean; boxKind: SetupBoxKind; selectedBoxId: string | null;
        currentMs: number; timelineVisible: boolean; timelineSide: TimelineSide; follow: boolean };
  /** `voiceJobId`: the last job Generate voice or Rebuild voice track queued; `jobId`: the last one of any video action. */
  video: { jobId: string | null; voiceJobId: string | null; busy: VideoBusy | null; notice: string | null; error: string | null };
  load(): Promise<void>; reloadDetail(): Promise<void>;
  owner(): SpecOwner; spec(): DraftRenderSpec; localization(): LocalizationSettings | null;
  editSpec(fn: (s: DraftRenderSpec) => DraftRenderSpec, key?: string): void;
  editLocalization(s: LocalizationSettings): void;
  setExtraction<K extends Exclude<keyof ExtractionFormValue, "region">>(k: K, v: ExtractionFormValue[K]): void;
  setEngine(e: VoiceEngine | null): Promise<void>; setNote(n: string | null): void; setReference(r: PendingReferenceInput): void; setSaveToLibrary(v: SaveToLibrary | null): void;
  /** Fills the drafts from the preset (and `voice`, its library voice already fetched, as the pending reference) and marks
   *  the preset to be recorded by the next Save. False when nothing was applied, because the drafts cannot be edited now. */
  applyPresetValue(p: Preset, voice?: PendingReferenceInput | null, materialized?: MaterializePresetResponse | null): boolean;
  /** Asks the engine to copy the preset's watermarks and style into the project (writes no spec). Refused while the studio cannot be
   *  edited, so no copy is made for an apply that would be turned down. */
  materializePreset(presetId: string, expectedRevision?: number): Promise<MaterializePresetResponse>;
  /** Adds a copy of a library watermark (its files copied into the project, a new id) to the draft that owns the spec. */
  addLibraryWatermark(libraryId: string): Promise<void>;
  /** Merges a library style into the draft: not the fields the user edited (unless `overwriteAll`), never the box or the position
   *  fields. The applied fields wait in the draft's set until Save. Resolves to how many of the user's edits were kept. */
  applyLibraryStyle(libraryId: string, opts: { overwriteAll: boolean }): Promise<{ kept: number }>;
  /** Saves a draft watermark into the watermark library under `name`. */
  saveWatermarkToLibrary(watermarkId: string, name: string): Promise<void>;
  /** Saves the draft's subtitle style (and its font) into the subtitle style library under `name`. */
  saveStyleToLibrary(name: string): Promise<void>;
  /** Restore missing library watermarks and subtitle fonts in a recovered editor draft. */
  restoreLibraryCopies(): Promise<number>;
  setUi(patch: Partial<StudioState["ui"]>): void;
  saveAll(): Promise<SaveAllResult>; discardAll(): void;
  reloadDiscarding(part: "setup" | "extraction"): Promise<void>;
  /** Hand the video to the AI (the only workflow); an AI run that already finished is simply run again.
   *  `from` restarts at a step instead: unsaved drafts are saved first, then "translate" reruns the whole AI,
   *  "voice" keeps the approved translation, "preview" only renders the preview again (no AI run). */
  startAI(from?: RestartStep): Promise<void>;
  renderPreview(): Promise<void>; exportFull(): Promise<void>; generateVoice(): Promise<void>; rebuildVoiceTrack(): Promise<void>;
  /** The Subtitles panel's Start and "Use new subtitles", run like Start: the studio is busy until each settles. */
  startExtractionJob(): Promise<ExtractionRequestResult>;
  activatePendingExtraction(): Promise<ExtractionRequestResult>;
  /** The Audio panel's immediate reference voice writes, run like Start. They resolve to the error the panel shows, if any;
   *  a revision conflict is flagged on the setup instead. */
  saveReferenceNow(): Promise<ApiError | null>;
  clearReference(): Promise<ApiError | null>;
  /** Stops following the editor store and job updates. */
  dispose(): void;
}

/** The subtitle style fields that place the text: a library style never sets them (design 7.3). */
const STYLE_POSITION_FIELDS = ["alignment", "margin_left_px", "margin_right_px", "margin_vertical_px"];
const NO_REFERENCE: PendingReference = { file: null, transcript: "", libraryVoiceId: null };
/** The states editor/store.ts:384 refreshes on. */
const ENDED = new Set(["completed", "failed", "cancelled", "waiting_review"]);

// --- derived values, shared by the store and the selectors -------------------------------------

const pendingSetup = (s: StudioState) => !!s.setup.draft && !!s.setup.baseline && !sameDraft(s.setup.draft, s.setup.baseline);
/** The editor draft has unsaved spec or localization changes (a restored stash can have them without a playable preview). */
function pendingEditorSpec(e: EditorStoreState): boolean {
  const d = e.history?.present;
  return !!d && (d.localization_dirty || specDirty(d));
}
/** specOwner, except that a draft with unsaved spec changes keeps the spec until it is saved or discarded, even if the
 *  preview starts or stops playing meanwhile: its edits would otherwise be neither shown nor saved as shown. */
const ownerOf = (s: StudioState, e: EditorStoreState): SpecOwner =>
  pendingSetup(s) ? "setup" : pendingEditorSpec(e) ? "editor" : specOwner(e.status === "ready", e.derivedResources?.preview);
/** The spec being edited: the editor draft's once the editor owns it, the setup draft's before. */
function draftSpec(s: StudioState, e: EditorStoreState): DraftRenderSpec | null {
  return ownerOf(s, e) === "editor" ? e.history?.present.render_spec ?? null : s.setup.draft?.render_spec ?? null;
}
const draftBox = (s: StudioState, e: EditorStoreState): NormRect | null => draftSpec(s, e)?.subtitle_box ?? null;
/** The subtitle box as last saved, read from the base of whichever draft holds the box. */
function savedBox(s: StudioState, e: EditorStoreState): NormRect | null {
  if (ownerOf(s, e) === "editor") return e.history?.present.base.render_spec.subtitle_box ?? null;
  return (s.setup.baseline?.render_spec ?? e.derivedResources?.editor.render_spec)?.subtitle_box ?? null;
}
/** The newest server editor state the editor store knows: a save updates the draft base before the resources refresh. */
function latestServer(e: EditorStoreState): EditorState | null {
  const loaded = e.derivedResources?.editor ?? null;
  const base = e.history?.present.base ?? null;
  if (!loaded || !base) return loaded ?? base;
  return base.editor_revision > loaded.editor_revision ? base : loaded;
}
/** Three-way rebase of a setup draft: changed spec and localization keys stay, the rest follow the server;
 *  the reference voice is always the server's (it is never edited in the draft). */
function rebaseSetup(draft: SetupDraft, oldBase: SetupDraft, newBase: SetupDraft): SetupDraft {
  const [mine, old, next] = [draft.localization_settings, oldBase.localization_settings, newBase.localization_settings];
  const localization = mine && old && next ? rebaseValue(mine, old, next)
    : stableJson(mine) !== stableJson(old) ? mine : next;
  return {
    render_spec: rebaseValue(draft.render_spec, oldBase.render_spec, newBase.render_spec),
    localization_settings: withServerReference(localization, next),
    extraction_mode: newBase.extraction_mode,
    library_style_fields: draft.library_style_fields ?? [],
  };
}
const noteChanged = (s: StudioState) => s.noteEdit !== null && s.noteEdit !== (s.detail?.workflow_note ?? "");
function extractionChanged(s: StudioState, e: EditorStoreState): boolean {
  const { form, baseline } = s.extraction;
  return !!form && !!baseline && !sameForm(extractionValue(form, draftBox(s, e)), extractionValue(baseline, savedBox(s, e)));
}
function extractionValid(s: StudioState, e: EditorStoreState): boolean {
  const form = s.extraction.form;
  return !!form && Object.keys(validateExtractionForm(extractionValue(form, draftBox(s, e)), s.models)).length === 0;
}

/** Unsaved drafts that a video action does not save itself: it saves only the editor draft. */
export function selectDirtyOutsideEditor(s: StudioState, e: EditorStoreState): boolean {
  return pendingSetup(s) || s.reference.file !== null || extractionChanged(s, e);
}
/** Drafts that block Start, the AI draft actions and the stage actions. A changed AI note is NOT part of it. */
export function selectDirty(s: StudioState, e: EditorStoreState): boolean {
  return selectDirtyOutsideEditor(s, e) || (!!e.history && isDirty(e.history.present));
}
/** selectDirty, a changed AI note, or an applied preset that Save has yet to record (that alone does not block Start). Drives everything about saving: the badge, Save (selectCanSave) and the leave/close guard. */
export function selectUnsaved(s: StudioState, e: EditorStoreState): boolean {
  return selectDirty(s, e) || noteChanged(s) || s.appliedPresetPending !== null;
}
export function selectConflict(s: StudioState, e: EditorStoreState): boolean {
  return s.setup.conflict || s.extraction.conflict !== null || !!e.conflict || !!e.layoutConflict || !!e.unsupportedStash;
}
export function selectCanSave(s: StudioState, e: EditorStoreState): boolean {
  if (s.status !== "ready" || s.saving || s.busy || s.video.busy || e.saving || selectConflict(s, e)) return false;
  const valid = extractionValid(s, e);
  if (!selectUnsaved(s, e) && !(s.extraction.savedRevision === null && valid)) return false;
  const { draft } = s.setup;
  if (pendingSetup(s) && draft && setupErrors({ ...draft, extraction_mode: s.extraction.form?.mode ?? draft.extraction_mode }).length) return false;
  return !extractionChanged(s, e) || valid;
}

/** Equal settings, a missing key and a null being the same (applying a preset writes nulls the server value leaves out). */
const sameSettings = (a: LocalizationSettings, b: LocalizationSettings | null): boolean =>
  b !== null && deepEqual(JSON.parse(JSON.stringify(a, (_k, v) => v ?? undefined)), JSON.parse(JSON.stringify(b, (_k, v) => v ?? undefined)));

/** The extraction form with the preset's capture settings. A preset model that this machine lacks is not taken, or Save would
 *  be blocked by it: the video keeps its model, and also its mode when it has no installed model for the preset's mode. */
function formWithPreset(form: ExtractionFormValue, preset: Preset, models: ModelState[]): ExtractionFormValue {
  const d = preset.extraction_defaults;
  if (!d) return form;
  const kept: ExtractionFormValue = { ...form, sample_fps: d.sample_fps, ocr_merge_gap_ms: d.ocr_merge_gap_ms };
  const model = (area: "ocr" | "asr", id: string | null | undefined, current: string | null, used: boolean): string | null => {
    const want = used ? resolvedModel(id, models, area) : id ?? null;
    return isInstalled(want, models, area) ? want : current;
  };
  const next = withDefaultModels({
    ...kept, mode: d.mode,
    ocr_model_id: model("ocr", d.ocr_model_id, form.ocr_model_id, needsOcr(d.mode)),
    asr_model_id: model("asr", d.asr_model_id, form.asr_model_id, needsAsr(d.mode)),
  }, models);
  const runs = (!needsOcr(d.mode) || isInstalled(next.ocr_model_id, models, "ocr")) && (!needsAsr(d.mode) || isInstalled(next.asr_model_id, models, "asr"));
  return runs ? next : kept;
}

function stripBody(fe: Record<string, string[]>): Record<string, string[]> {
  return Object.fromEntries(Object.entries(fe).map(([k, v]) => [k.replace(/^body\./, ""), v]));
}
/** A failure's text: a conflict gets the studio's copy, an engine code its translation, anything else its own message. */
function failureText(e: unknown): string {
  if (isRevisionConflict(e) || e instanceof EditorConflictError) return translate("studio.save.conflict");
  const code = (e as { code?: unknown } | null)?.code;
  const key = typeof code === "string" ? `errors.${code}` : "";
  if (key && hasMessage(key)) return translate(key);
  return e instanceof Error ? engineText(translate, e.message) : String(e);
}

/**
 * What a DEPENDENCIES_STALE restart tells the user. "voice" needs the translation; "preview" can miss the voice, but
 * also the separated audio or a font/image/music file, which the engine names in `details.causes`.
 */
function staleStartMessage(from: "voice" | "preview", err: ApiError): string {
  if (from === "voice") return translate("studio.start.needsTranslation");
  const causes = err.details?.causes;
  if (!Array.isArray(causes) || causes.includes("voice")) return translate("studio.start.needsVoice");
  if (causes.includes("separation")) return translate("studio.start.needsSeparation");
  if (causes.includes("font") || causes.includes("asset")) return translate("studio.start.needsAsset");
  return failureText(err);
}

export function createStudioStore({ api, projectId: p, sourceId: s, editor }: {
  api: ApiLike; projectId: string; sourceId: string; editor: StoreApi<EditorStoreState>;
}): StoreApi<StudioState> {
  const ed = () => editor.getState();
  let saveRun: Promise<SaveAllResult> | null = null;
  let running = false;
  let detailEpoch = 0;
  let adoptedDetail: SourceDetail | null = null;
  let adoptedEditor: EditorState | null = null;
  let endedJob: string | null = null;
  let adoptServer = () => {};

  const store = createStore<StudioState>((set, get) => {
    const patchSetup = (patch: Partial<StudioState["setup"]>) => set({ setup: { ...get().setup, ...patch } });
    const patchExtraction = (patch: Partial<StudioState["extraction"]>) => set({ extraction: { ...get().extraction, ...patch } });
    const patchVideo = (patch: Partial<StudioState["video"]>) => set({ video: { ...get().video, ...patch } });
    const extractionBaseline = (detail: SourceDetail) =>
      withDefaultModels(formFromConfig(detail.extraction_config ?? null), get().models);

    /** A clean slice follows the server, a dirty one keeps
     *  its draft. A dirty setup draft keeps only the keys it changed, so its next PUT never writes back stale server values. */
    function adopt() {
      const { detail } = get();
      if (!detail) return;
      const detailChanged = detail !== adoptedDetail;
      if (detailChanged) {
        adoptedDetail = detail;
        const baseline = extractionBaseline(detail);
        const { form, baseline: old } = get().extraction;
        patchExtraction({
          baseline, savedRevision: detail.extraction_config?.revision ?? null,
          form: form && old ? rebaseValue(form, old, baseline) : baseline,
        });
      }
      const server = ed().derivedResources?.editor ?? null;
      if (server && (detailChanged || server !== adoptedEditor)) {
        adoptedEditor = server;
        const baseline = draftFromServer(server, detail);
        const { draft, baseline: old } = get().setup;
        patchSetup({ baseline, draft: !draft || !old || sameDraft(draft, old) ? baseline : rebaseSetup(draft, old, baseline) });
      }
    }
    adoptServer = adopt;
    async function fetchDetail(): Promise<SourceDetail> {
      const n = ++detailEpoch;
      const detail = await getSource(api, p, s);
      if (n === detailEpoch) { set({ detail }); adopt(); }
      return detail;
    }
    /** One action at a time; a revision conflict flags the setup, anything else is shown. */
    async function run(work: () => Promise<void>) {
      // Nor while a video action is starting: it saves the editor draft and sends its revision.
      if (running || get().saving || get().video.busy) return;
      running = true; set({ busy: true, error: null });
      try { await work(); } catch (e) {
        const err = toApiError(e);
        if (err.code === "REVISION_CONFLICT") patchSetup({ conflict: true }); else set({ error: err });
      } finally { running = false; set({ busy: false }); }
    }

    /** Adds the waiting clip to the voice library first, when asked to. It is then a library voice, so a retry after a
     *  failed upload does not add it twice. A failure leaves the clip waiting and uploads nothing. */
    async function addToLibrary(): Promise<void> {
      const { reference: ref, saveToLibrary: lib } = get();
      if (!lib || !ref.file || ref.libraryVoiceId) return;
      const name = lib.name.trim() || defaultLibraryName(ref.file) || ref.file.name;
      const voice = await createVoice(api, { file: ref.file, name, transcript: ref.transcript });
      // "Save now" does not lock the clip: one chosen meanwhile is not the voice that was just added.
      if (get().reference.file === ref.file) set({ reference: { ...get().reference, libraryVoiceId: voice.id }, saveToLibrary: null });
    }

    async function sequence(fail: (part: SavePart, e: unknown) => SaveAllResult): Promise<SaveAllResult> {
      /** The revision our first revision-producing write expected, and the revision our last one returned. */
      let sent: number | null = null;
      let wrote: number | null = null;
      let referenceWaiting = false;
      // Captured once: saving the setup draft can hand the spec to the editor mid-sequence.
      const owner = get().owner();

      /** Step 3. Carries every draft onto the revision our own writes produced, or stops on someone else's. */
      async function sync(): Promise<SaveAllResult | null> {
        let server: EditorState;
        try { server = await getEditorState(api, p, s); } catch (err) { return fail("editor", err); }
        const conflict = () => { ed().markConflict(server.editor_revision); return fail("editor", translate("studio.save.conflict")); };
        if (server.editor_revision !== wrote) return conflict();
        let keep = owner === "editor";
        const current = ed().history?.present;
        if (current && current.expected_editor_revision !== sent) {
          // The editor draft predates a revision we did not write: moving its edits on would overwrite that revision.
          if (isDirty(current)) return conflict();
          keep = false;
        }
        const setupBefore = get().setup;
        const extractionBefore = get().extraction;
        if (ed().rebaseOnto(server, { spec: keep, localization: keep }) === "conflict") return fail("editor", translate("studio.save.conflict"));
        let detail: SourceDetail;
        try { detail = await fetchDetail(); } catch (err) { return fail("editor", err); }
        const setupBase = draftFromServer(server, detail);
        patchSetup({
          baseline: setupBase,
          draft: setupBefore.draft && setupBefore.baseline ? rebaseSetup(setupBefore.draft, setupBefore.baseline, setupBase) : setupBase,
        });
        const extractionBase = extractionBaseline(detail);
        patchExtraction({
          baseline: extractionBase, savedRevision: detail.extraction_config?.revision ?? null,
          form: extractionBefore.form && extractionBefore.baseline ? rebaseValue(extractionBefore.form, extractionBefore.baseline, extractionBase) : extractionBase,
        });
        return null;
      }
      /** A failure after a committed revision-producing write still syncs first, so a retry does not start from a stale revision. */
      async function stop(part: SavePart, err: unknown): Promise<SaveAllResult> {
        if (wrote !== null) await sync();
        return fail(part, err);
      }

      // 1. setup: the setup draft (while it owns the spec), the voice engine and the AI note.
      {
        const st = get(); const e = ed();
        const server = latestServer(e);
        if (pendingSetup(st) && st.setup.draft && server && st.detail) {
          const draft = { ...st.setup.draft, extraction_mode: st.extraction.form?.mode ?? st.setup.draft.extraction_mode };
          try {
            const saved = await saveSetup(api, p, s, setupPayload(draft, server, st.detail));
            const next: SetupDraft = {
              ...get().setup.draft!, render_spec: completeRenderSpec(saved.render_spec), localization_settings: saved.localization_settings ?? null, library_style_fields: [],
            };
            patchSetup({ draft: next, baseline: next });
            sent = server.editor_revision;
            wrote = saved.editor_revision;
          } catch (err) {
            if (isRevisionConflict(err)) patchSetup({ conflict: true });
            return fail("setup", err);
          }
        }
      }
      if (noteChanged(get())) {
        try { await putSourceWorkflow(api, p, s, { note: get().noteEdit || null }); set({ noteEdit: null }); }
        catch (err) { return stop("setup", err); }
      }

      // 2. reference: a clip without its transcript waits; everything else is saved now.
      const ref = get().reference;
      if (ref.file && ref.transcript.trim()) {
        const revision = wrote ?? latestServer(ed())?.editor_revision;
        if (revision === undefined) return fail("reference", translate("studio.save.notLoaded"));
        try { await addToLibrary(); } catch (err) { return stop("library", err); }
        try {
          const r = await uploadSourceVoiceReference(api, p, s, revision, ref.file, ref.transcript);
          sent ??= revision;
          wrote = r.editor_revision;
          set({ reference: NO_REFERENCE, saveToLibrary: null });
        } catch (err) { return stop("reference", err); }
      } else if (ref.file) referenceWaiting = true;

      // 3. sync
      if (wrote !== null) {
        const stopped = await sync();
        if (stopped) return stopped;
      }

      // 4. extraction: before the editor PUT, so a moved box and its OCR area are written in the same Save.
      {
        const st = get(); const e = ed();
        const { form, savedRevision } = st.extraction;
        if (form && (extractionChanged(st, e) || savedRevision === null) && extractionValid(st, e)) {
          patchExtraction({ serverErrors: {}, conflict: null });
          try {
            const saved = await saveExtractionConfig(api, p, s, savedRevision, extractionValue(form, draftBox(st, e)));
            const value = withDefaultModels(formFromConfig(saved), get().models);
            patchExtraction({ form: value, baseline: value, savedRevision: saved.revision });
          } catch (err) {
            const a = toApiError(err);
            if (a.code === "REVISION_CONFLICT") patchExtraction({ conflict: typeof a.details?.current_revision === "number" ? a.details.current_revision : -1 });
            else if (a.status === 422 && Object.keys(a.fieldErrors).length) patchExtraction({ serverErrors: stripBody(a.fieldErrors) });
            return fail("extraction", err);
          }
        }
      }

      // 5. editor
      const e = ed();
      if (e.history && isDirty(e.history.present)) {
        try {
          const out = await e.save();
          if (out?.kind === "conflict") return fail("editor", translate("studio.save.conflict"));
          if (out?.kind === "invalid") return fail("editor", translate("studio.save.invalid"));
        } catch (err) { return fail("editor", err); }
      }

      // 6. the applied preset, last: no step before it failed. (Step 4 skips a form it cannot send; the chip then shows
      //    that group as different.)
      let notice: SaveNotice | undefined;
      const applied = get().appliedPresetPending;
      if (applied) {
        try {
          await putAppliedPreset(api, p, s, applied);
        } catch (err) {
          // The preset was deleted meanwhile: everything else is saved, so this is a success that says so.
          if (toApiError(err).status !== 404) return fail("preset", err);
          notice = "presetDeleted";
        }
        set({ appliedPresetPending: null });
      }
      return { ok: true, referenceWaiting, ...(notice ? { notice } : {}) };
    }

    async function runSave(): Promise<SaveAllResult> {
      set({ saving: true, saveFailure: null });
      // An undo or edit of the box mid-sequence would save a box that differs from the OCR area just written.
      ed().setLocked(true);
      try { return await saveSequence(); } finally { ed().setLocked(false); }
    }
    async function saveSequence(): Promise<SaveAllResult> {
      const fail = (part: SavePart, e: unknown): SaveAllResult => {
        set({ saveFailure: { part, message: typeof e === "string" ? e : failureText(e) } });
        return { ok: false, part };
      };
      let result: SaveAllResult;
      try {
        result = get().detail ? await sequence(fail) : fail("setup", translate("studio.save.notLoaded"));
      } catch (err) {
        result = fail("editor", err);
      }
      await get().reloadDetail();
      ed().refreshResources();
      if (result.ok) {
        if (result.referenceWaiting) notify(translate("studio.save.referenceWaiting"), "warning");
        if (result.notice === "presetDeleted") notify(translate("studio.save.presetDeleted"), "warning");
        else if (!result.referenceWaiting) notify(translate("studio.save.saved"));
      }
      return result;
    }

    /** Re-reads the editor until it shows `revision` or later: true then. False after three reads that land short or
     *  fail, or when no read lands within 30 s. */
    function editorReaches(revision: number): Promise<boolean> {
      return new Promise((resolve) => {
        let reads = 1;
        const finish = (ok: boolean) => { clearTimeout(timer); off(); resolve(ok); };
        const timer = setTimeout(() => finish(false), 30_000);
        const off = editor.subscribe((e, prev) => {
          if (e.derivedResources === prev.derivedResources && e.error === prev.error) return;
          if ((e.derivedResources?.editor.editor_revision ?? -1) >= revision) finish(true);
          else if (reads >= 3) finish(false);
          else { reads++; ed().refreshResources(); }
        });
        ed().refreshResources();
      });
    }

    /** Writes the reference voice at once, then carries every draft onto the revision that wrote, as Save's sync does. */
    async function writeReference(write: (revision: number) => Promise<VoiceReferenceResponse>): Promise<ApiError | null> {
      let error: ApiError | null = null;
      await run(async () => {
        const sent = latestServer(ed())?.editor_revision;
        if (sent === undefined) return;
        let wrote: number | null = null;
        try {
          wrote = (await write(sent)).editor_revision;
          const server = await getEditorState(api, p, s);
          const draft = ed().history?.present;
          const base = draft && completeRenderSpec(draft.base.render_spec);
          const specEdited = !!draft && specDirty(draft);
          // Edits made on another revision or layout than the one just written over must not be moved on silently.
          const diverged = !!draft && isDirty(draft) && (draft.expected_editor_revision !== sent || server.editor_revision !== wrote
            || (specEdited && !deepEqual(completeRenderSpec(server.render_spec), base)));
          if (diverged) ed().markConflict(server.editor_revision);
          else ed().rebaseOnto(server, { spec: specEdited, localization: !!draft?.localization_dirty });
        } catch (err) {
          const a = toApiError(err);
          if (a.code === "REVISION_CONFLICT") throw err;
          error = a; // the panel shows it; studio.error would show it a second time
        } finally {
          if (wrote !== null) { await get().reloadDetail(); ed().refreshResources(); }
        }
      });
      return error;
    }

    async function videoAction(
      kind: VideoBusy,
      call: (a: ApiLike, st: StoreApi<EditorStoreState>, projectId: string, sourceId: string) => Promise<{ job_id: string }>,
      queued: MessageKey | null,
      fallback: MessageKey,
    ) {
      // Video actions save the editor draft and send its revision: never while the studio Save or a run action
      // (start, mode, engine) is in progress.
      if (get().video.busy || get().saving || running) return;
      patchVideo({ busy: kind, notice: null, error: null });
      try {
        const r = await call(api, editor, p, s);
        patchVideo({ jobId: r.job_id, notice: queued ? translate(queued) : null });
        if (kind === "voice" || kind === "rebuild") patchVideo({ voiceJobId: r.job_id });
      } catch (e) {
        patchVideo({ error: e instanceof Error ? failureText(e) : translate(fallback) });
      } finally { patchVideo({ busy: null }); }
    }

    /** The moments an edit of the drafts is turned down: it would race a write, and a half-applied library item is worse than none. */
    function editBlocked(): boolean {
      const st = get(); const e = ed();
      return st.saving || st.busy || !!st.video.busy || e.saving || e.locked || !!e.unsupportedStash || st.detail?.workflow_status === "ai_running";
    }
    /** The size of the output frame, as far as it is known: the playing preview's, else the target size, else the source's. */
    function outputSize(): { width: number; height: number } | null {
      const g = ed().derivedResources?.preview.geometry;
      if (g) return { width: g.output_width, height: g.output_height };
      const t = get().spec().transform;
      if (t.target_width && t.target_height) return { width: t.target_width, height: t.target_height };
      const e = latestServer(ed());
      return e?.width && e.height ? { width: e.width, height: e.height } : null;
    }
    /** Watermarks the engine copied, with each placed one's rect worked out for this video's frame (the engine used 1080x1920). */
    function fitToFrame(marks: readonly Watermark[]): Watermark[] {
      const size = outputSize();
      return size ? marks.map((w) => resolvePlacedForSize(w, size.width, size.height)) : [...marks];
    }
    const busyError = () => new Error(translate("studio.presetChip.busySaving"));
    /** The style fields waiting to leave the user's ownership, in the draft that owns the spec. */
    const appliedFields = (): string[] =>
      (get().owner() === "editor" ? ed().history?.present.library_style_fields : get().setup.draft?.library_style_fields) ?? [];
    /** Writes the spec of the draft that owns it, and that draft's applied style fields with it (one undo step in the editor). */
    function writeSpec(change: (spec: DraftRenderSpec, applied: string[]) => { spec: DraftRenderSpec; applied: string[] }, key?: string) {
      if (get().owner() === "editor") {
        ed().apply((d) => { const r = change(d.render_spec, d.library_style_fields); return { ...d, render_spec: r.spec, library_style_fields: r.applied }; }, key);
        return;
      }
      const { draft } = get().setup;
      if (draft) { const r = change(draft.render_spec, draft.library_style_fields ?? []); patchSetup({ draft: { ...draft, render_spec: r.spec, library_style_fields: r.applied } }); }
    }
    let restoring: Promise<number> | null = null;
    /** Artifacts copied from the library by a restore: the editor state read before does not list them. */
    const restored = new Set<string>();
    /** Re-copies, from the library, the draft watermarks whose project copy was cleaned up. */
    async function restoreCopies(): Promise<number> {
      const draft = ed().history?.present;
      const assets = latestServer(ed())?.assets;
      if (!draft || !assets) return 0;
      let copied = 0;
      const have = new Set([...assets.map((a) => a.artifact_id), ...restored]);
      for (const w of missingLibraryCopies(draft.render_spec, have)) {
        try {
          const fresh = await libraryApi.addLibraryWatermark(api, p, s, libraryIdOf(w)!);
          const image = w.image_artifact_id && !have.has(w.image_artifact_id) ? fresh.image_artifact_id : undefined;
          const font = w.font_artifact_id && !have.has(w.font_artifact_id) ? fresh.font_artifact_id : undefined;
          for (const id of [image, font]) if (id) restored.add(id);
          if (ed().swapWatermarkArtifacts(w, { image_artifact_id: image, font_artifact_id: font })) copied++;
        } catch { /* The library item is gone (or cannot be read): the draft stays, and Save names what to add again. */ }
      }
      const subtitleFont = missingLibrarySubtitleFont(draft.render_spec, have);
      if (subtitleFont) {
        try {
          const fresh = await libraryApi.applyLibraryStyle(api, p, s, subtitleFont.library_id, false);
          const fontId = fresh.style.font_artifact_id;
          if (fontId && fresh.applied_fields.includes("font_artifact_id")) {
            restored.add(fontId);
            if (ed().swapSubtitleFontArtifact(subtitleFont, fontId)) copied++;
          }
        } catch { /* The style or its font cannot be read. Save can still identify the missing font. */ }
      }
      return copied;
    }

    return {
      status: "loading", error: null, detail: null, models: [],
      setup: { draft: null, baseline: null, conflict: false },
      extraction: { form: null, baseline: null, savedRevision: null, serverErrors: {}, conflict: null },
      noteEdit: null, reference: NO_REFERENCE, saveToLibrary: null, appliedPresetPending: null,
      saving: false, saveFailure: null, busy: false,
      ui: { stageMode: "output", draw: null, sample: false, boxKind: "subtitle", selectedBoxId: null, currentMs: 0, timelineVisible: true, timelineSide: readTimelineSide(), follow: true },
      video: { jobId: null, voiceJobId: null, busy: null, notice: null, error: null },

      async load() {
        const n = ++detailEpoch;
        set({ status: "loading", error: null });
        try {
          const [detail, models] = await Promise.all([getSource(api, p, s), listModels(api)]);
          if (n !== detailEpoch) return;
          set({ detail, models });
          adopt();
          set({ status: "ready" });
        } catch (e) {
          if (n === detailEpoch) set({ status: "error", error: toApiError(e) });
        }
      },
      async reloadDetail() {
        try { await fetchDetail(); } catch (e) { set({ error: toApiError(e) }); }
      },

      owner: () => ownerOf(get(), ed()),
      spec() {
        return draftSpec(get(), ed()) ?? completeRenderSpec(ed().derivedResources?.editor.render_spec ?? {});
      },
      localization() {
        return get().owner() === "editor" ? ed().history?.present.localization_settings ?? null : get().setup.draft?.localization_settings ?? null;
      },
      // While a save runs, the box it is writing (and the OCR area derived from it) must not move under it.
      editSpec(fn, key) {
        if (get().saving) return;
        // A field the user edits is theirs again: it leaves the applied set.
        writeSpec((spec, applied) => {
          const next = fn(spec);
          return { spec: next, applied: pruneLibraryStyleFields(applied, spec.subtitle_style, next.subtitle_style) };
        }, key);
      },
      editLocalization(value) {
        if (get().saving) return;
        if (get().owner() === "editor") { ed().apply((d) => setLocalization(d, value)); return; }
        const { draft } = get().setup;
        if (draft) patchSetup({ draft: { ...draft, localization_settings: value } });
      },
      setExtraction(k, v) {
        const { form, serverErrors } = get().extraction;
        if (!form || get().saving) return;
        const errors = { ...serverErrors };
        delete errors[k];
        patchExtraction({ form: { ...form, [k]: v }, serverErrors: errors });
      },
      async setEngine(engine) {
        if (!get().detail || get().saving) return;
        // The choice applies at once: there is no Save step for it.
        await run(async () => { await putSourceVoiceEngine(api, p, s, engine); await fetchDetail(); });
      },
      setNote(n) { if (!get().saving) set({ noteEdit: n }); },
      setReference(r) {
        if (get().saving) return;
        const libraryVoiceId = r.libraryVoiceId ?? null;
        // Only a clip from outside the library can be added to it.
        const { fromPreset, ...clip } = r;
        set({ reference: { ...clip, libraryVoiceId, ...(fromPreset && libraryVoiceId ? { fromPreset } : {}) }, ...(!r.file || libraryVoiceId ? { saveToLibrary: null } : {}) });
      },
      setSaveToLibrary(v) { if (!get().saving) set({ saveToLibrary: v }); },
      applyPresetValue(preset, voice = null, materialized = null) {
        const st = get();
        const form = st.extraction.form;
        // The same moments the editor store refuses an edit, or an edit would race a write: applying half of a preset is worse than none.
        if (!form || editBlocked()) return false;
        const spec = st.spec();
        const resolved = materialized && {
          ...materialized,
          watermarks: fitToFrame(materialized.watermarks).map((w, index) => {
            const libraryId = preset.watermark_slots?.[index]?.library_id;
            return libraryId ? withLibraryId(w, libraryId) : w;
          }),
        };
        const next = applyPreset({ render_spec: spec, localization_settings: st.localization(), extraction_mode: form.mode, library_style_fields: appliedFields() }, preset, undefined,
          resolved);
        const styleLibraryId = materialized?.subtitle_style_font_library_id;
        const fontId = next.render_spec.subtitle_style.font_artifact_id;
        if (styleLibraryId && fontId) next.render_spec.library_subtitle_font = { library_id: styleLibraryId, artifact_id: fontId };
        else if (!materialized && spec.library_subtitle_font) next.render_spec.library_subtitle_font = spec.library_subtitle_font;
        // A value that is already the video's is not an edit: a preset the video already matches changes nothing but the record.
        if (!deepEqual(next.render_spec, spec) || !deepEqual(next.library_style_fields ?? [], appliedFields())) {
          writeSpec(() => ({ spec: next.render_spec, applied: next.library_style_fields ?? [] }));
        }
        if (next.localization_settings && !sameSettings(next.localization_settings, st.localization())) st.editLocalization(next.localization_settings);
        patchExtraction({ form: formWithPreset(form, preset, st.models), serverErrors: {} });
        if (voice) st.setReference({ ...voice, fromPreset: true });
        // The voice of the preset applied before this one goes with it; a clip the user picked stays.
        else if (st.reference.fromPreset) st.setReference(NO_REFERENCE);
        // The revision as of now, not as of Save: a later edit of the preset still shows as "edited since applied".
        set({ appliedPresetPending: { preset_id: preset.id, preset_revision: preset.revision } });
        return true;
      },
      async materializePreset(presetId, expectedRevision) {
        if (editBlocked()) throw busyError();
        return libraryApi.materializePreset(api, p, s, presetId, expectedRevision);
      },
      async addLibraryWatermark(libraryId) {
        if (editBlocked()) throw busyError();
        const copy = await libraryApi.addLibraryWatermark(api, p, s, libraryId);
        if (editBlocked()) throw busyError();
        writeSpec((spec, applied) => ({ spec: { ...spec, watermarks: [...spec.watermarks, withLibraryId(fitToFrame([copy])[0]!, libraryId)] }, applied }));
      },
      async applyLibraryStyle(libraryId, { overwriteAll }) {
        if (editBlocked()) throw busyError();
        const r = await libraryApi.applyLibraryStyle(api, p, s, libraryId, overwriteAll);
        if (editBlocked()) throw busyError();
        // The style as the engine merged it holds the saved position too: only the fields it says it sets are taken.
        const fields = r.applied_fields.filter((f) => !STYLE_POSITION_FIELDS.includes(f));
        const incoming = r.style as unknown as Record<string, unknown>;
        const before = get().spec();
        const current = before.subtitle_style as unknown as Record<string, unknown>;
        const owned = overwriteAll ? [] : before.user_style_fields ?? [];
        const taken = fields.filter((f) => !owned.includes(f));
        const kept = fields.filter((f) => owned.includes(f) && !deepEqual(incoming[f], current[f])).length;
        const style = { ...before.subtitle_style, ...Object.fromEntries(taken.map((f) => [f, incoming[f]])) } as SubtitleStyle;
        const libraryFont = taken.includes("font_artifact_id") && style.font_artifact_id
          ? { library_id: libraryId, artifact_id: style.font_artifact_id } : undefined;
        // Fields the user owned and now gives up are released too, even where the value is the same.
        const released = releasedStyleFields(before.subtitle_style, style, overwriteAll ? before.user_style_fields ?? [] : [], taken);
        writeSpec((spec, applied) => ({
          spec: { ...spec, subtitle_style: style, ...(libraryFont ? { library_subtitle_font: libraryFont } : {}), ...(overwriteAll ? { user_style_fields: [] } : {}) },
          applied: [...new Set([...applied, ...released])],
        }));
        return { kept };
      },
      async saveWatermarkToLibrary(watermarkId, name) {
        const mark = get().spec().watermarks.find((w) => w.id === watermarkId);
        if (!mark) throw new Error(translate("studio.save.notLoaded"));
        await watermarkFromSource(api, p, { sourceId: s, watermark: stripWatermarkUi(mark), name });
      },
      async saveStyleToLibrary(name) {
        await styleFromSource(api, p, { sourceId: s, style: get().spec().subtitle_style, name });
      },
      restoreLibraryCopies() {
        restoring ??= restoreCopies().finally(() => { restoring = null; });
        return restoring;
      },
      setUi(patch) { set({ ui: { ...get().ui, ...patch } }); },

      saveAll() {
        if (saveRun) return saveRun;
        // A Start, mode or engine change, or a video action is writing: a Save now would race its revisions.
        if (running || get().video.busy) return Promise.resolve({ ok: false, busy: true });
        saveRun = runSave().finally(() => { saveRun = null; set({ saving: false }); });
        return saveRun;
      },
      discardAll() {
        const st = get();
        if (st.saving) return;
        set({
          setup: { ...st.setup, draft: st.setup.baseline },
          extraction: { ...st.extraction, form: st.extraction.baseline, serverErrors: {} },
          noteEdit: null, reference: NO_REFERENCE, saveToLibrary: null, appliedPresetPending: null, saveFailure: null,
        });
        if (!ed().saving) ed().discardDraft();
      },
      async reloadDiscarding(part) {
        if (get().saving) return;
        if (part === "setup") {
          // Also reloads the editor state the setup draft is built on.
          set({ setup: { draft: null, baseline: null, conflict: false }, appliedPresetPending: null });
          adoptedEditor = null;
          ed().refreshResources();
        } else {
          patchExtraction({ form: null, baseline: null, conflict: null, serverErrors: {} });
          set({ appliedPresetPending: null });
          adoptedDetail = null;
        }
        await get().reloadDetail();
      },
      async startAI(from) {
        // A restart reruns over what is on screen: save the drafts first, and give up if they cannot be saved.
        if (from && selectDirty(get(), ed())) {
          const saved = await get().saveAll();
          if (!saved.ok) return;
        }
        return run(async () => {
          const st = get();
          const detail = st.detail;
          if (!detail) return;
          if (noteChanged(st)) await putSourceWorkflow(api, p, s, { note: st.noteEdit || null });
          // The engine reads the subtitle box itself: an AI run re-extracts when the box moved since the last extraction.
          let r: SourceStartResponse;
          try {
            r = await startSource(api, p, s, {
              expected_editor_revision: latestServer(ed())?.editor_revision ?? detail.source.editor_revision,
              ...(from ? { start_from: from } : {}),
            });
          } catch (e) {
            // "voice" and "preview" need what the earlier steps made: say which step to run first.
            if (from && from !== "translate" && toApiError(e).code === "DEPENDENCIES_STALE") {
              notify(staleStartMessage(from, toApiError(e)), "error");
              return;
            }
            throw e;
          }
          await fetchDetail();
          set({ noteEdit: null });
          if (!r.started) { notify(translate(detail.workflow_status === "ai_needs_you" ? "studio.start.aiPaused" : "studio.start.alreadyRunning"), "warning"); return; }
          if (from === "preview") {
            patchVideo({ jobId: r.job_ids[0] ?? null, notice: translate("studio.video.previewQueued"), error: null });
            return;
          }
          notify(translate(from === "voice" ? "studio.start.startedVoice" : "studio.start.startedAi"));
        });
      },

      startExtractionJob() {
        const result: ExtractionRequestResult = {};
        return run(async () => {
          const st = get();
          const hash = st.detail?.source.source_hash;
          let revision = st.extraction.savedRevision;
          if (!hash || revision === null) return;
          let reload = false;
          try {
            // As startPipeline does: a stored OCR area that differs from the subtitle box is written first.
            const { baseline } = st.extraction;
            const box = draftBox(st, ed());
            if (baseline && OCR_MODES.has(baseline.mode) && box && stableJson(baseline.region) !== stableJson(box)) {
              const saved = await saveExtractionConfig(api, p, s, revision, extractionValue(baseline, box));
              const adopted = withDefaultModels(formFromConfig(saved), get().models);
              patchExtraction({ form: adopted, baseline: adopted, savedRevision: saved.revision });
              revision = saved.revision;
              reload = true; // the next setup PUT sends the config revision the detail holds
            }
            result.jobId = (await startExtraction(api, p, s, revision, hash)).job_id;
          } catch (err) {
            const a = toApiError(err);
            if (a.code === "SOURCE_HASH_MISMATCH" || a.code === "REVISION_CONFLICT") { result.notice = "studio.subtitles.extraction.changed"; reload = true; }
            else if (a.code === "MODEL_NOT_INSTALLED") result.notice = "studio.errors.installModel";
            else if (a.code === "SOURCE_NOT_READY") result.notice = "studio.subtitles.extraction.waitingDownload";
            else result.error = a; // the panel shows it; studio.error would show it a second time
          }
          if (reload) await fetchDetail();
        }).then(() => result);
      },
      activatePendingExtraction() {
        const result: ExtractionRequestResult = {};
        return run(async () => {
          const detail = get().detail;
          const pending = detail?.pending_extraction;
          const draft = ed().history?.present;
          // The new lines replace the editor draft only while it has no unsaved edits (the panel asks to save first).
          if (!detail || !pending || (draft && isDirty(draft))) return;
          let editorRevision: number;
          try {
            ({ editor_revision: editorRevision } = await activateExtraction(api, p, s, pending.id, {
              expected_active_extraction_id: detail.source.active_extraction_id ?? null,
              expected_editor_revision: detail.source.editor_revision ?? 1, replace_edited: true,
            }));
          } catch (err) {
            const a = toApiError(err);
            if (a.code !== "REVISION_CONFLICT") { result.error = a; return; } // shown by the panel, as above
            result.notice = "studio.subtitles.pending.changed";
            await fetchDetail();
            return;
          }
          // Busy until the editor shows the new lines, so no edit lands on the old draft meanwhile. If they cannot be
          // read, the old (clean) draft is marked behind the server, so it can never be saved over the new lines.
          if (!(await editorReaches(editorRevision))) {
            ed().markConflict(editorRevision);
            result.notice = "studio.subtitles.pending.notLoaded";
          }
          await fetchDetail();
        }).then(() => result);
      },

      renderPreview: () => videoAction("preview", renderPreview, "studio.video.previewQueued", "studio.video.previewFailed"),
      exportFull: () => videoAction("export", exportFullVideo, "studio.video.exportQueued", "studio.video.exportFailed"),
      generateVoice: () => videoAction("voice", generateAllVoices, null, "studio.video.voiceFailed"),
      rebuildVoiceTrack() {
        // A track made with another engine needs new voice, not a rebuild.
        const engineSwitched = !!ed().derivedResources?.preview.dependencies.voice_track.engine_changed;
        return videoAction("rebuild", engineSwitched ? generateAllVoices : rebuildVoiceTrack, null, "studio.video.voiceFailed");
      },
      saveReferenceNow() {
        if (!get().reference.file || !get().reference.transcript.trim()) return Promise.resolve(null);
        return writeReference(async (revision) => {
          const { file, transcript } = get().reference;
          await addToLibrary();
          const r = await uploadSourceVoiceReference(api, p, s, revision, file!, transcript);
          if (get().reference.file === file) set({ reference: NO_REFERENCE, saveToLibrary: null });
          notify(translate("studio.audio.referenceSaved"));
          return r;
        });
      },
      clearReference: () => writeReference((revision) => clearSourceVoiceReference(api, p, s, revision)),
      dispose() {
        detailEpoch++;
        unsubscribeEditor();
        unsubscribeJobs();
      },
    };
  });

  const unsubscribeEditor = editor.subscribe((e, prev) => {
    if (e.derivedResources?.editor !== prev.derivedResources?.editor) adoptServer();
    // A draft restored from its backup may point at library copies the cleanup removed since.
    if (e.status === "ready" && e.restoredFromStash && !(prev.status === "ready" && prev.restoredFromStash)) void store.getState().restoreLibraryCopies();
  });
  // When a job a video action queued ends, the editor resources show its result.
  const unsubscribeJobs = useSyncStore.subscribe((sync) => {
    const id = store.getState().video.jobId;
    const state = id ? sync.jobs[id]?.state : undefined;
    if (!id || id === endedJob || !state || !ENDED.has(state)) return;
    endedJob = id;
    ed().refreshResources();
  });
  return store;
}
