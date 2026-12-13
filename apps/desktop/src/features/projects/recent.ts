// localStorage key "frameflow.recentProjects": [{id, openedAt}], newest first, at most 10. Ids only.
const KEY = "frameflow.recentProjects";
const MAX = 10;
interface Entry { id: string; openedAt: string }

function read(): Entry[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    if (!Array.isArray(value)) return [];
    return value.filter((e): e is Entry => typeof e === "object" && e !== null && typeof (e as Entry).id === "string" && typeof (e as Entry).openedAt === "string");
  } catch { return []; }
}
function write(entries: Entry[]): void {
  try { localStorage.setItem(KEY, JSON.stringify(entries.slice(0, MAX))); } catch { /* storage unavailable: recent list is best effort */ }
}
export function recordRecentProject(id: string, openedAtIso: string): void {
  write([{ id, openedAt: openedAtIso }, ...read().filter((e) => e.id !== id)].sort((a, b) => b.openedAt.localeCompare(a.openedAt)));
}
export function recentProjectIds(): string[] { return read().map((e) => e.id); }
export function forgetRecentProject(id: string): void { write(read().filter((e) => e.id !== id)); }
