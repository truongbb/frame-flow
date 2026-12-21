import { useState } from "react";
import { Icon } from "./Icon";

export const PAGE_SIZE_MIN = 1;
export const PAGE_SIZE_MAX = 200;

export function clampPageSize(n: number): number {
  return Math.min(PAGE_SIZE_MAX, Math.max(PAGE_SIZE_MIN, Math.round(n)));
}
export function pageCount(total: number, pageSize: number): number {
  return Math.max(1, Math.ceil(total / pageSize));
}

/**
 * The pager every list in the app uses: total records, total pages, an editable page size and
 * first / previous / next / last. `page` is 1-based.
 */
export function Pagination({ page, pageSize, total, onPage, onPageSize, noun = "records", disabled = false }: {
  page: number; pageSize: number; total: number; onPage(page: number): void; onPageSize(size: number): void;
  noun?: string; disabled?: boolean;
}) {
  const pages = pageCount(total, pageSize);
  // While typing, the field holds a draft; otherwise it shows the current page size.
  const [draft, setDraft] = useState<string | null>(null);
  const sizeText = draft ?? String(pageSize);
  const commitSize = () => {
    const n = Number(sizeText);
    setDraft(null);
    if (!Number.isFinite(n) || sizeText.trim() === "") return;
    const next = clampPageSize(n);
    if (next !== pageSize) onPageSize(next);
  };
  const first = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const last = Math.min(total, page * pageSize);
  return <nav className="pager" aria-label={`${noun} pages`}>
    <span className="pager-summary">{total === 0 ? <>No {noun}</> : <><strong>{first}–{last}</strong> of <strong>{total}</strong> {noun}</>}</span>
    <div className="pager-controls">
      <label className="pager-size">Rows per page
        <input inputMode="numeric" value={sizeText} disabled={disabled} aria-label="Rows per page"
          onChange={(e) => setDraft(e.target.value.replace(/[^0-9]/g, ""))}
          onBlur={commitSize} onKeyDown={(e) => { if (e.key === "Enter") commitSize(); }} />
      </label>
      <div className="pager-nav">
        <button type="button" className="icon-button" aria-label="First page" title="First page" disabled={disabled || page <= 1} onClick={() => onPage(1)}><Icon name="chevrons-left" size={16} /></button>
        <button type="button" className="icon-button" aria-label="Previous page" title="Previous page" disabled={disabled || page <= 1} onClick={() => onPage(page - 1)}><Icon name="chevron-left" size={16} /></button>
        <span className="pager-page" aria-live="polite">Page {Math.min(page, pages)} of {pages}</span>
        <button type="button" className="icon-button" aria-label="Next page" title="Next page" disabled={disabled || page >= pages} onClick={() => onPage(page + 1)}><Icon name="chevron-right" size={16} /></button>
        <button type="button" className="icon-button" aria-label="Last page" title="Last page" disabled={disabled || page >= pages} onClick={() => onPage(pages)}><Icon name="chevrons-right" size={16} /></button>
      </div>
    </div>
  </nav>;
}
