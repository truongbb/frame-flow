import { useState } from "react";
import { clampPageSize } from "./ui/Pagination";

/** A remembered rows-per-page for one list (per viewer, survives restarts). */
export function usePageSize(list: string, fallback: number): [number, (n: number) => void] {
  const key = `frameflow.pageSize.${list}`;
  const [size, setSize] = useState(() => {
    try {
      const saved = Number(localStorage.getItem(key));
      return saved > 0 ? clampPageSize(saved) : fallback;
    } catch {
      return fallback;
    }
  });
  const update = (n: number) => {
    const next = clampPageSize(n);
    setSize(next);
    try { localStorage.setItem(key, String(next)); } catch { /* Keeps the size for this session. */ }
  };
  return [size, update];
}
