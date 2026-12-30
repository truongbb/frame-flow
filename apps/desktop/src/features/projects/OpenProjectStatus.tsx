import { IconButton } from "@/components/app/IconButton";
import { Icons } from "@/components/app/icons";
import { useT } from "@/i18n";
import { errorMessage } from "@/i18n/engine";
import type { ApiError } from "@/lib/api/errors";

/** The loading line of a project card that is being opened or reconnected. */
export function OpeningNote() {
  const t = useT();
  return <span role="status" className="inline-flex items-center gap-2 text-sm font-medium text-accent-strong">
    <span aria-hidden="true" className="size-3.5 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" />
    {t("projects.open.loading")}
  </span>;
}

/** Why a project could not be opened, inline on its card (no toast), with an X that removes the message or the card. */
export function OpenError({ error, onDismiss }: { error: ApiError; onDismiss(): void }) {
  const t = useT();
  return <div role="alert" className="flex items-start gap-2 rounded-md border border-danger-border bg-danger-bg py-2 pr-1 pl-3 text-sm text-text">
    <Icons.error aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
    <p className="min-w-0 flex-1 break-words">{errorMessage(t, error.code, error.message)}</p>
    <IconButton icon={Icons.close} label={t("common.screens.dismiss")} size="sm" onClick={onDismiss} />
  </div>;
}
