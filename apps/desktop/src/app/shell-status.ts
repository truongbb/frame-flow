// Small selectors the shell reads; later tasks route them to the project store and sync engine.
export function useCurrentProjectName(): string | null { return null; }
export function useSyncStatusLabel(): { label: string; tone: "ok" | "busy" | "bad" } { return { label: "Offline", tone: "bad" }; }
