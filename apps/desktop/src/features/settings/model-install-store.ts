import { create } from "zustand";

/** App-wide installs survive navigation. The engine's model list reconciles missed events. */
export const useModelInstallStore = create<{ jobs: Record<string, string>; track(modelId: string, jobId: string): void; forget(jobId: string): void }>((set) => ({
  jobs: {},
  track(modelId, jobId) { set((s) => ({ jobs: { ...s.jobs, [modelId]: jobId } })); },
  forget(jobId) { set((s) => ({ jobs: Object.fromEntries(Object.entries(s.jobs).filter(([, id]) => id !== jobId)) })); },
}));
