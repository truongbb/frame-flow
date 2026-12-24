import { create } from "zustand";

interface ModelInstallState {
  jobs: Record<string, string>;
  /** The ids of the installed models as the model list last showed them; null until it has loaded. */
  installed: string | null;
  track(modelId: string, jobId: string): void;
  forget(jobId: string): void;
}

/** App-wide installs survive navigation. The engine's model list reconciles missed events. */
export const useModelInstallStore = create<ModelInstallState>((set) => ({
  jobs: {},
  installed: null,
  track(modelId, jobId) { set((s) => ({ jobs: { ...s.jobs, [modelId]: jobId } })); },
  forget(jobId) { set((s) => ({ jobs: Object.fromEntries(Object.entries(s.jobs).filter(([, id]) => id !== jobId)) })); },
}));
