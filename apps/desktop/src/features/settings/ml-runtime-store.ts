import { create } from "zustand";

/** The local processing libraries install job this session started (shared by the prompt and Settings). */
interface MlRuntimeSession {
  jobId: string | null;
  track(jobId: string | null): void;
}

export const useMlRuntimeSession = create<MlRuntimeSession>((set) => ({
  jobId: null,
  track: (jobId) => set({ jobId }),
}));
