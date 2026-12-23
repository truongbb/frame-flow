/** Marks the conflict banners in StudioBanners, in the order they are shown. */
export const CONFLICT_BANNER = "data-studio-conflict";

/** "Resolve conflict": brings the first conflict banner into view and moves the focus to it. */
export function focusFirstConflict(): void {
  const banner = document.querySelector<HTMLElement>(`[${CONFLICT_BANNER}]`);
  banner?.scrollIntoView({ block: "nearest" });
  banner?.focus();
}
