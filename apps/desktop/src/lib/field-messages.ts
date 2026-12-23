/** Messages for `path` and every nested key under it (e.g. "fitting" shows "fitting.max_speed"). */
export function fieldMessages(errors: Record<string, string[]>, path: string): string[] {
  return Object.entries(errors).filter(([k]) => k === path || k.startsWith(`${path}.`)).flatMap(([, v]) => v);
}
