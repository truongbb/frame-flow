import { useProjectStore } from "@/features/projects/project-store";

export function useCurrentProjectName(): string | null { return useProjectStore((s) => s.current?.name ?? null); }
