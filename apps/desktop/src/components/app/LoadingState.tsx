/** A centred spinner with a muted label, announced politely to assistive technology. */
export function LoadingState({ label }: { label: string }) {
  return (
    <div role="status" data-slot="loading-state" className="flex items-center justify-center gap-2 px-6 py-12 text-base text-muted">
      <span aria-hidden="true" className="size-4 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" />
      <span>{label}</span>
    </div>
  );
}
