export interface GlossaryRow { id: string; key: string; value: string }
let rowId = 0;
export function rowsFromGlossary(g: Record<string, string> | undefined): GlossaryRow[] {
  return Object.entries(g ?? {}).map(([key, value]) => ({ id: `g${++rowId}`, key, value }));
}
export function glossaryFromRows(rows: GlossaryRow[]): Record<string, string> {
  return Object.fromEntries(rows.map((r) => [r.key.trim(), r.value.trim()]));
}
/** Empty and duplicate (after trimming) terms, which a mapping alone cannot represent. */
export function glossaryRowErrors(rows: GlossaryRow[]): string[] {
  const errors: string[] = [];
  const seen = new Set<string>();
  rows.forEach((r, i) => {
    const key = r.key.trim();
    if (!key) errors.push(`Row ${i + 1}: enter a Chinese term`);
    else if (seen.has(key)) errors.push(`Row ${i + 1}: duplicate term ${key}`);
    if (!r.value.trim()) errors.push(`Row ${i + 1}: enter a Vietnamese term`);
    seen.add(key);
  });
  return errors;
}

export function GlossaryEditor({ rows, onChange }: { rows: GlossaryRow[]; onChange(rows: GlossaryRow[]): void }) {
  const update = (id: string, patch: Partial<GlossaryRow>) => onChange(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  return <div className="glossary">
    {rows.length > 0 && <div className="glossary-head"><span>Chinese term</span><span>Vietnamese term</span><span /></div>}
    {rows.map((r, i) => <div className="glossary-row" key={r.id}>
      <input className="form-input" aria-label={`Chinese term ${i + 1}`} value={r.key} onChange={(e) => update(r.id, { key: e.target.value })} />
      <input className="form-input" aria-label={`Vietnamese term ${i + 1}`} value={r.value} onChange={(e) => update(r.id, { value: e.target.value })} />
      <button type="button" className="button secondary small" onClick={() => onChange(rows.filter((x) => x.id !== r.id))}>Remove</button>
    </div>)}
    <button type="button" className="button secondary small" onClick={() => onChange([...rows, { id: `g${++rowId}`, key: "", value: "" }])}>Add term</button>
  </div>;
}
