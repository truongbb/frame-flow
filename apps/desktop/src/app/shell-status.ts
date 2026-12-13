import { useSyncStatus } from "@/features/jobs/sync-context";
import { useProjectStore } from "@/features/projects/project-store";

export function useCurrentProjectName(): string | null { return useProjectStore((s) => s.current?.name ?? null); }
const LABELS = { live: ["Live", "ok"], syncing: ["Syncing…", "busy"], connecting: ["Connecting…", "busy"], reconnecting: ["Reconnecting…", "busy"], error: ["Live updates stopped", "bad"], stopped: ["Offline", "bad"] } as const;
export function useSyncStatusLabel(): { label: string; tone: "ok" | "busy" | "bad" } {
  const [label, tone] = LABELS[useSyncStatus()];
  return { label, tone };
}
