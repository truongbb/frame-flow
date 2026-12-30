import { Icons } from "@/components/app/icons";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

/** A failed library action (delete blocked, duplicate failed), already translated, with a way to dismiss it. */
export function LibraryAlert({ message, onDismiss }: { message: string | null; onDismiss(): void }) {
  const t = useT();
  if (!message) return null;
  return <div role="alert" data-slot="library-alert" className="flex items-start gap-3 rounded-lg border border-danger-border bg-danger-bg px-4 py-3 text-base text-text">
    <Icons.error aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
    <p className="min-w-0 flex-1 font-medium break-words text-text-strong">{message}</p>
    <Button type="button" variant="outline" size="sm" onClick={onDismiss}>{t("common.screens.dismiss")}</Button>
  </div>;
}
