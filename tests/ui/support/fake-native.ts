import type { NativeBridge } from "@/app/providers";

export function createFakeNative(over?: Partial<NativeBridge>): NativeBridge & { revealed: [string, string][] } {
  const revealed: [string, string][] = [];
  return {
    revealed,
    pickDirectory: () => Promise.resolve(null),
    pickVideoFiles: () => Promise.resolve([]),
    revealInFolder: (projectId, relPath) => { revealed.push([projectId, relPath]); return Promise.resolve(); },
    requestMediaUrl: (_projectId, artifactId) => Promise.resolve(`asset://thumb-${artifactId}`),
    onCloseRequested: () => Promise.resolve(() => undefined),
    destroyWindow: () => Promise.resolve(),
    ...over,
  };
}
