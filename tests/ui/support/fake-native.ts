import type { NativeBridge } from "@/app/providers";

export function createFakeNative(over?: Partial<NativeBridge>): NativeBridge & { revealed: [string, string][]; notified: [string, string][]; opened: string[] } {
  const revealed: [string, string][] = [];
  const notified: [string, string][] = [];
  const opened: string[] = [];
  return {
    revealed,
    notified,
    opened,
    openExternalUrl: (url) => { opened.push(url); return Promise.resolve(); },
    notifyOs: (title, body) => { notified.push([title, body]); return Promise.resolve(); },
    pickDirectory: () => Promise.resolve(null),
    pickVideoFiles: () => Promise.resolve([]),
    revealInFolder: (projectId, relPath) => { revealed.push([projectId, relPath]); return Promise.resolve(); },
    requestMediaUrl: (_projectId, artifactId) => Promise.resolve(`asset://thumb-${artifactId}`),
    onCloseRequested: () => Promise.resolve(() => undefined),
    destroyWindow: () => Promise.resolve(),
    ...over,
  };
}
