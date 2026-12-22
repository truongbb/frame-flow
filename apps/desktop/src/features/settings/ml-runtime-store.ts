import { create } from "zustand";

/** Session state of the local processing libraries (shared by the first-launch prompt and Settings). */
interface MlRuntimeSession {
  /** The install job this session started. */
  jobId: string | null;
  /** Installed while other jobs were running: restart as soon as the queue is idle. */
  restartPending: boolean;
  track(jobId: string | null): void;
  setRestartPending(pending: boolean): void;
}

export const useMlRuntimeSession = create<MlRuntimeSession>((set) => ({
  jobId: null,
  restartPending: false,
  track: (jobId) => set({ jobId }),
  setRestartPending: (restartPending) => set({ restartPending }),
}));
