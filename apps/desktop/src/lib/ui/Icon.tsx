import type { ReactNode } from "react";

export type IconName =
  | "library" | "settings" | "system" | "plus" | "folder" | "arrow" | "search" | "close" | "check" | "refresh" | "layers" | "film"
  | "sidebar" | "sun" | "moon" | "monitor" | "chevron-left" | "chevron-right" | "chevrons-left" | "chevrons-right" | "chevron-down"
  | "alert" | "download" | "captions" | "translate" | "mic" | "render" | "clock" | "save" | "play" | "file-text" | "upload" | "regenerate" | "trash";

const PATHS: Record<IconName, ReactNode> = {
  library: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
  settings: <><path d="m9 3-1 3-3 1-2 5 2 5 3 1 1 3h6l1-3 3-1 2-5-2-5-3-1-1-3Z" /><circle cx="12" cy="12" r="3" /></>,
  system: <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8M12 17v4M7 11h3l2-4 2 7 2-3h2" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  folder: <path d="M3 7V5a1 1 0 0 1 1-1h5l3 3h8a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z" />,
  arrow: <path d="M5 12h14m-5-5 5 5-5 5" />,
  search: <><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 5 5" /></>,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  check: <path d="m5 12 4 4L19 6" />,
  refresh: <path d="M20 10a8 8 0 1 0-1 7M20 4v6h-6" />,
  regenerate: <><path d="M20 10a8 8 0 0 0-14-4L3 9M3 4v5h5" /><path d="M4 14a8 8 0 0 0 14 4l3-3m0 5v-5h-5" /></>,
  layers: <><path d="m12 3 9 5-9 5-9-5 9-5Z" /><path d="m3 13 9 5 9-5" /></>,
  film: <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4" /></>,
  sidebar: <><rect x="3" y="4" width="18" height="16" rx="2.5" /><path d="M9 4v16" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2M12 19.5v2M4.6 4.6 6 6M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4 6 18M18 6l1.4-1.4" /></>,
  moon: <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z" />,
  monitor: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></>,
  "chevron-left": <path d="m15 6-6 6 6 6" />,
  "chevron-right": <path d="m9 6 6 6-6 6" />,
  "chevrons-left": <path d="m17 6-6 6 6 6M11 6l-6 6 6 6" />,
  "chevrons-right": <path d="m7 6 6 6-6 6M13 6l6 6-6 6" />,
  "chevron-down": <path d="m6 9 6 6 6-6" />,
  alert: <><path d="M10.3 4.2 2.6 17.6A2 2 0 0 0 4.3 20.6h15.4a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0Z" /><path d="M12 9.5v4.5M12 17.2v.1" /></>,
  download: <path d="M12 4v11m-4.5-4.5L12 15l4.5-4.5M5 20h14" />,
  captions: <><rect x="3" y="5" width="18" height="14" rx="2.5" /><path d="M10 10.5a2.2 2.2 0 1 0 0 3M17 10.5a2.2 2.2 0 1 0 0 3" /></>,
  translate: <path d="M4 5h9M8.5 3v2c0 4-2.5 7-5 8.5M6 9c1 2 3 3.8 5.5 4.8M13 21l4-10 4 10M14.4 17.5h5.2" />,
  mic: <><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" /></>,
  render: <><path d="M4 8h16v11a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1Z" /><path d="m4 8 1.5-4h13L20 8M9 4 8 8M15 4l-1 4" /></>,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>,
  save: <><path d="M5 4h11l3 3v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1Z" /><path d="M8 4v5h7V4M8 20v-6h8v6" /></>,
  play: <path d="M8 5.5v13l10.5-6.5Z" />,
  trash: <><path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7" /></>,
  "file-text": <><path d="M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7Z" /><path d="M14 3v4h4M9 12h6M9 16h6" /></>,
  upload: <path d="M12 16V5m-4.5 4.5L12 5l4.5 4.5M5 20h14" />,
};

export function Icon({ name, size = 20, className }: { name: IconName; size?: number; className?: string }) {
  return <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{PATHS[name]}</svg>;
}
