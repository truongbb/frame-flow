import { useId, useMemo, useState } from "react";
import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { Input } from "@/components/ui/input";
import { useLocale, useT } from "@/i18n";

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
 * first / previous / next / last. `page` is 1-based. `noun` is the list's already-translated,
 * lowercase name (default `common.screens.pagination.records`).
 */
export function Pagination({ page, pageSize, total, onPage, onPageSize, noun, disabled = false }: {
  page: number; pageSize: number; total: number; onPage(page: number): void; onPageSize(size: number): void;
  noun?: string; disabled?: boolean;
}) {
  const t = useT();
  const { locale } = useLocale();
  const number = useMemo(() => new Intl.NumberFormat(locale), [locale]);
  const sizeId = useId();
  const list = noun ?? t("common.screens.pagination.records");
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
  const summary = total === 0
    ? t("common.screens.pagination.empty", { list })
    : t("common.screens.pagination.range", { first: number.format(first), last: number.format(last), total: number.format(total), list });
  return (
    <nav data-slot="pagination" aria-label={t("common.screens.pagination.nav", { list })} className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted">
      <span className="tabular-nums">{summary}</span>
      <div className="flex flex-wrap items-center gap-4">
        <div className="flex items-center gap-2">
          <label htmlFor={sizeId}>{t("common.screens.pagination.rowsPerPage")}</label>
          <Input id={sizeId} inputMode="numeric" value={sizeText} disabled={disabled} className="h-7 w-16 px-2 text-center text-sm tabular-nums"
            onChange={(e) => setDraft(e.target.value.replace(/[^0-9]/g, ""))}
            onBlur={commitSize} onKeyDown={(e) => { if (e.key === "Enter") commitSize(); }} />
        </div>
        <div className="flex items-center gap-1">
          <IconButton icon={Icons.firstPage} label="common.screens.pagination.first" size="sm" disabled={disabled || page <= 1} onClick={() => onPage(1)} />
          <IconButton icon={Icons.back} label="common.screens.pagination.previous" size="sm" disabled={disabled || page <= 1} onClick={() => onPage(page - 1)} />
          <span className="px-2 tabular-nums" aria-live="polite">
            {t("common.screens.pagination.page", { page: number.format(Math.min(page, pages)), pages: number.format(pages) })}
          </span>
          <IconButton icon={Icons.forward} label="common.screens.pagination.next" size="sm" disabled={disabled || page >= pages} onClick={() => onPage(page + 1)} />
          <IconButton icon={Icons.lastPage} label="common.screens.pagination.last" size="sm" disabled={disabled || page >= pages} onClick={() => onPage(pages)} />
        </div>
      </div>
    </nav>
  );
}
