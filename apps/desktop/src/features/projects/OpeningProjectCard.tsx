import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import { OpenError, OpeningNote } from "./OpenProjectStatus";
import type { PendingOpen } from "./use-open-project";

/**
 * Stands in for a project card from the moment a folder is chosen until the engine has opened it. Not a link and every
 * action is disabled while it loads; a failure shows inline and the card goes away when dismissed.
 */
export function OpeningProjectCard({ open, onDismiss }: { open: PendingOpen; onDismiss(): void }) {
  const t = useT();
  const failed = open.error !== null;
  return <div
    className="flex h-full flex-col gap-3 rounded-lg border border-border bg-surface p-4"
    role="group"
    aria-busy={!failed}
    aria-label={t(failed ? "projects.open.failedCardLabel" : "projects.open.cardLabel", { name: open.name })}
  >
    <span className="flex min-w-0 items-center gap-3 pr-16">
      <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-accent-tint text-accent-strong"><Icons.folder aria-hidden="true" className="size-4" /></span>
      <strong className="truncate text-md font-semibold text-text-strong">{open.name}</strong>
    </span>
    <span className="truncate text-sm text-muted" title={open.rootPath}>{open.rootPath}</span>
    {open.error ? <OpenError error={open.error} onDismiss={onDismiss} /> : <span className="mt-auto"><OpeningNote /></span>}
    {!failed && <div className="absolute top-3 right-3 flex items-center gap-1">
      <IconButton icon={Icons.moveFolder} label={t("projects.move.label", { name: open.name })} size="sm" disabled />
      <IconButton icon={Icons.delete} label={t("projects.delete.project.label", { name: open.name })} variant="destructive" size="sm" disabled />
    </div>}
  </div>;
}
