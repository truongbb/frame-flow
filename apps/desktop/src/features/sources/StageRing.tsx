/** Progress drawn around a round stage button. An unknown value is a turning arc; it never invents a percentage. */
export function StageRing({ label, value }: { label: string; value: number | null | undefined }) {
  const known = value != null && Number.isFinite(value) ? Math.round(Math.max(0, Math.min(1, value)) * 100) : null;
  return <span role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ?? undefined}
    className="pointer-events-none absolute -inset-1 text-accent-solid">
    <svg viewBox="0 0 36 36" aria-hidden="true" className={known === null ? "size-full motion-safe:animate-spin" : "size-full -rotate-90"}>
      <circle cx="18" cy="18" r="16.5" fill="none" strokeWidth="2.5" className="stroke-surface-3" />
      <circle cx="18" cy="18" r="16.5" fill="none" strokeWidth="2.5" strokeLinecap="round" pathLength={100}
        strokeDasharray={`${known ?? 25} 100`} opacity={known === 0 ? 0 : 1} className="stroke-current" />
    </svg>
  </span>;
}
