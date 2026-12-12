// Small selectors the shell reads; later tasks route them to the project store and sync engine.
export function useCurrentProjectName(): string | null { return null; }
import { useSyncStatus } from "@/features/jobs/sync-context";
const LABELS = { live: ["Live", "ok"], syncing: ["Syncing…", "busy"], connecting: ["Connecting…", "busy"], reconnecting: ["Reconnecting…", "busy"], error: ["Live updates stopped", "bad"], stopped: ["Offline", "bad"] } as const;
export function useSyncStatusLabel(): { label: string; tone: "ok" | "busy" | "bad" } {
  const [label, tone] = LABELS[useSyncStatus()];
  return { label, tone };
}
