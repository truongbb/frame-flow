import { create, type StoreApi, type UseBoundStore } from "zustand";
import type { ApiLike } from "@/lib/api/api-like";
import { toApiError } from "@/lib/use-resource";
import type { MixSettings, RecapError, RecapImportFailure, RecapItem, RecapItemState, RecapProject, RecapScript, RecapStep } from "./types";
import { getRecap, listRecapItems, saveRecapMix, saveRecapTimeline, getRecapJob, getRecapTimeline, listRecapJobs, getRecapScript, getRecapMix, getRecapNarration } from "./api";
import type { RecapJob } from "./types";

const defaultMix: MixSettings = { original_volume: 1, narration_volume: 1, original_muted: false, ducking: true };
export interface RecapStoreState {
  projectId: string;
  recapId: string;
  project: RecapProject | null;
  items: RecapItem[];
  importErrors: RecapImportFailure[];
  selectedItemId: string | null;
  activeStep: RecapStep;
  scriptVersion: number;
  scripts: Record<string, RecapScript | undefined>;
  mix: Record<string, MixSettings>;
  itemState: Record<string, RecapItemState>;
  timelineVersion: number | null;
  finalArtifactId: string | null;
  loading: boolean;
  error: RecapError | null;
  load(api: ApiLike): Promise<void>;
  selectItem(itemId: string | null): void;
  setStep(step: RecapStep): void;
  setScript(itemId: string, script: RecapScript): void;
  setMix(itemId: string, patch: Partial<MixSettings>): void;
  reorder(from: number, to: number): void;
  updateItem(itemId: string, patch: Partial<RecapItem>): void;
  appendItems(items: RecapItem[]): void;
  setImportErrors(errors: RecapImportFailure[]): void;
  setItemState(itemId: string, patch: Partial<RecapItemState>): void;
  setError(error: unknown): void;
  clearError(): void;
  persistMix(api: ApiLike, itemId: string): Promise<void>;
  persistTimeline(api: ApiLike): Promise<void>;
  watchJob(api: ApiLike, key: string, job: RecapJob): void;
  removeItem(itemId: string): void;
  reset(): void;
}

export type RecapStore = UseBoundStore<StoreApi<RecapStoreState>>;

export function createRecapStore(projectId: string, recapId: string): RecapStore {
  return create<RecapStoreState>()((set, get) => ({
    projectId, recapId, project: null, items: [], importErrors: [], selectedItemId: null, activeStep: "import", scriptVersion: 0,
    scripts: {}, mix: {}, itemState: {}, timelineVersion: null, finalArtifactId: null, loading: false, error: null,
    async load(api) {
      set({ loading: true, error: null });
      try {
        const [project, items, timeline, jobs] = await Promise.all([getRecap(api, projectId, recapId), listRecapItems(api, projectId, recapId), getRecapTimeline(api, projectId, recapId).catch(() => null), listRecapJobs(api, projectId, recapId).catch(() => [])]);
        const hydrated = await Promise.all(items.map(async (item) => {
          const [script, mix, narration] = await Promise.all([
            getRecapScript(api, projectId, recapId, item.id).catch(() => null),
            getRecapMix(api, projectId, recapId, item.id).catch(() => null),
            getRecapNarration(api, projectId, recapId, item.id).catch(() => null),
          ]);
          return { item, script, mix, narration };
        }));
        const seen = new Set<string>();
        const latestJobs = jobs.filter((job) => { const key = job.item_id ?? "__project__"; if (seen.has(key)) return false; seen.add(key); return true; });
        set((state) => { const itemState = { ...state.itemState }; const scripts = { ...state.scripts }; const mix = { ...state.mix }; for (const value of hydrated) { if (value.script) scripts[value.item.id] = value.script; if (value.mix) mix[value.item.id] = value.mix; if (value.narration) itemState[value.item.id] = { ...(itemState[value.item.id] ?? { progress: 100, error: null, job: null }), narration: value.narration }; } for (const job of latestJobs) if (job.item_id) {
          const terminal = ["completed", "failed", "cancelled", "paused", "needs_review"].includes(String(job.status));
          itemState[job.item_id] = {
            ...(itemState[job.item_id] ?? { progress: 5, error: null }),
            job,
            progress: job.status === "completed" ? 100 : terminal ? (itemState[job.item_id]?.progress ?? 5) : job.status === "running" ? 50 : 5,
            error: job.status === "failed" ? { message: job.error_message ?? job.error_code ?? "recap.common.jobFailed" } : null,
          };
        } return { project, items, scripts, mix, itemState, timelineVersion: timeline?.version ?? state.timelineVersion, finalArtifactId: timeline?.output_artifact_id ?? state.finalArtifactId, loading: false, selectedItemId: state.selectedItemId && items.some((item) => item.id === state.selectedItemId) ? state.selectedItemId : items[0]?.id ?? null }; });
        for (const job of latestJobs) get().watchJob(api, job.item_id ?? "__project__", job);
      } catch (error) { set({ loading: false, error: toApiError(error) }); }
    },
    selectItem: (selectedItemId) => set({ selectedItemId }),
    setStep: (activeStep) => set({ activeStep }),
    setScript: (itemId, script) => set((state) => ({ scripts: { ...state.scripts, [itemId]: script }, scriptVersion: script.version })),
    setMix: (itemId, patch) => set((state) => ({ mix: { ...state.mix, [itemId]: { ...defaultMix, ...state.mix[itemId], ...patch } } })),
    reorder: (from, to) => set((state) => {
      if (from === to || from < 0 || to < 0 || from >= state.items.length || to >= state.items.length) return state;
      const items = [...state.items]; const [item] = items.splice(from, 1); items.splice(to, 0, item);
      return { items: items.map((value, index) => ({ ...value, ordinal: index + 1 })) };
    }),
    updateItem: (itemId, patch) => set((state) => ({ items: state.items.map((item) => item.id === itemId ? { ...item, ...patch } : item) })),
    setImportErrors: (importErrors) => set({ importErrors }),
    appendItems: (items) => set((state) => ({ items: [...state.items, ...items.map((item, index) => ({ ...item, ordinal: item.ordinal ?? state.items.length + index + 1 }))] })),
    setItemState: (itemId, patch) => set((state) => ({ itemState: { ...state.itemState, [itemId]: { ...(state.itemState[itemId] ?? { progress: 0, error: null, job: null }), ...patch } } })),
    watchJob(api, key, initial) {
      const old = activePolls.get(`${projectId}:${recapId}:${key}`); if (old) clearTimeout(old);
      const pollKey = `${projectId}:${recapId}:${key}`; const generation = (pollGenerations.get(pollKey) ?? 0) + 1; pollGenerations.set(pollKey, generation);
      const tick = async (job: RecapJob) => {
        try {
          if (pollGenerations.get(pollKey) !== generation) return;
          const latest = job.status === "queued" || job.status === "running" ? await getRecapJob(api, projectId, recapId, job.id) : job;
          const terminal = ["completed", "failed", "cancelled", "paused", "needs_review"].includes(String(latest.status));
          const progress = terminal ? (latest.status === "completed" ? 100 : (get().itemState[key]?.progress ?? 0)) : latest.status === "running" ? Math.max(50, get().itemState[key]?.progress ?? 0) : Math.max(5, get().itemState[key]?.progress ?? 0);
          set((state) => ({ itemState: { ...state.itemState, [key]: { ...(state.itemState[key] ?? { progress: 0, error: null, job: null }), job: latest, progress, error: latest.error_message ? { message: latest.error_message } : latest.status === "failed" ? { message: latest.error_code ?? "recap.common.jobFailed" } : null } } }));
          if (key === "__project__" && latest.status === "completed" && latest.checkpoint_artifact_id) set({ finalArtifactId: latest.checkpoint_artifact_id });
          if (latest.status === "completed" && key !== "__project__") {
            const status = latest.stage === "understand" ? "needs_review" : latest.stage === "narration" ? "narrated" : latest.stage === "clip_render" ? "rendered" : undefined;
            if (status) get().updateItem(key, { status });
          }
          if (latest.status === "failed" && key !== "__project__") get().updateItem(key, { status: "failed", error_code: latest.error_code ?? null, error_message: latest.error_message ?? latest.error_code ?? "recap.common.jobFailed" });
          if (!terminal) activePolls.set(pollKey, setTimeout(() => void tick(latest), 750)); else activePolls.delete(pollKey);
        } catch (error) {
          set((state) => ({ itemState: { ...state.itemState, [key]: { ...(state.itemState[key] ?? { progress: 0, error: null, job: null }), error: { message: error instanceof Error ? error.message : String(error) } } } }));
          activePolls.set(pollKey, setTimeout(() => void tick(job), 1500));
        }
      };
      void tick(initial);
    },
    removeItem: (itemId) => set((state) => {
      const items = state.items.filter((item) => item.id !== itemId);
      const itemState = { ...state.itemState }; delete itemState[itemId];
      const selectedItemId = state.selectedItemId === itemId ? (items[0]?.id ?? null) : state.selectedItemId;
      return { items, selectedItemId, itemState };
    }),
    setError: (error) => set({ error: toApiError(error) }), clearError: () => set({ error: null }),
    async persistMix(api, itemId) { const mix = { ...defaultMix, ...get().mix[itemId] }; await saveRecapMix(api, projectId, recapId, itemId, mix); set((state) => ({ mix: { ...state.mix, [itemId]: mix } })); },
    async persistTimeline(api) { const timeline = await saveRecapTimeline(api, projectId, recapId, get().items.map((item) => item.id), get().timelineVersion); set({ timelineVersion: timeline.version }); },
    reset: () => set({ project: null, items: [], importErrors: [], selectedItemId: null, activeStep: "import", scriptVersion: 0, scripts: {}, mix: {}, itemState: {}, timelineVersion: null, finalArtifactId: null, loading: false, error: null }),
  })) as RecapStore;
}

const activePolls = new Map<string, ReturnType<typeof setTimeout>>();
const pollGenerations = new Map<string, number>();
let activeStore: RecapStore | null = null;
let activeKey = "";
export function useRecapStore(projectId: string, recapId: string): RecapStore {
  const key = `${projectId}:${recapId}`;
  if (!activeStore || activeKey !== key) { activeStore = createRecapStore(projectId, recapId); activeKey = key; }
  return activeStore;
}
export { defaultMix };
