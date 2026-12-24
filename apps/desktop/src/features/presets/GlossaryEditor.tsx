import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { translate, useT } from "@/i18n";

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
    const row = i + 1;
    if (!key) errors.push(translate("presets.validation.glossaryRowKey", { row }));
    else if (seen.has(key)) errors.push(translate("presets.validation.glossaryRowDuplicate", { row, term: key }));
    if (!r.value.trim()) errors.push(translate("presets.validation.glossaryRowValue", { row }));
    seen.add(key);
  });
  return errors;
}

export function GlossaryEditor({ rows, onChange }: { rows: GlossaryRow[]; onChange(rows: GlossaryRow[]): void }) {
  const t = useT();
  const update = (id: string, patch: Partial<GlossaryRow>) => onChange(rows.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  return <div data-slot="glossary" className="flex flex-col gap-2">
    {rows.length > 0 && <div aria-hidden="true" className="grid grid-cols-2 gap-2 pr-10 text-sm font-medium text-muted">
      <span>{t("presets.glossary.chinese")}</span><span>{t("presets.glossary.vietnamese")}</span>
    </div>}
    {rows.map((r, i) => <div className="flex items-center gap-2" key={r.id}>
      <div className="grid min-w-0 flex-1 grid-cols-2 gap-2">
        <Input aria-label={t("presets.glossary.chineseNumber", { n: i + 1 })} value={r.key} onChange={(e) => update(r.id, { key: e.target.value })} />
        <Input aria-label={t("presets.glossary.vietnameseNumber", { n: i + 1 })} value={r.value} onChange={(e) => update(r.id, { value: e.target.value })} />
      </div>
      <IconButton icon={Icons.delete} variant="destructive" label={t("presets.glossary.remove", { n: i + 1 })} onClick={() => onChange(rows.filter((x) => x.id !== r.id))} />
    </div>)}
    <div>
      <Button type="button" variant="outline" size="sm" onClick={() => onChange([...rows, { id: `g${++rowId}`, key: "", value: "" }])}>
        <Icons.add aria-hidden="true" />{t("presets.glossary.add")}
      </Button>
    </div>
  </div>;
}
