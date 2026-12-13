/** Messages for `path` and every nested key under it (e.g. "fitting" shows "fitting.max_speed"). */
export function fieldMessages(errors: Record<string, string[]>, path: string): string[] {
  return Object.entries(errors).filter(([k]) => k === path || k.startsWith(`${path}.`)).flatMap(([, v]) => v);
}
export function FieldErrors({ errors, path, id }: { errors: Record<string, string[]>; path: string; id?: string }) {
  const messages = fieldMessages(errors, path);
  if (messages.length === 0) return null;
  return <div className="field-errors" id={id}>{messages.map((m, i) => <p key={`${i}-${m}`} className="field-error">{m}</p>)}</div>;
}
