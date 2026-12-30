import { useEffect, useEffectEvent, useState } from "react";

/**
 * blob: URL of a library file (the content routes need the API token, so the file is fetched as a blob). `key` names
 * what is shown (id plus the file's hash), so a new file refetches; null means there is nothing to load. The URL is
 * revoked on change and on unmount. Undefined while loading or when the fetch fails.
 */
export function useBlobUrl(key: string | null, load: () => Promise<Blob>): string | undefined {
  const [state, setState] = useState<{ key: string; url: string } | null>(null);
  const fetchBlob = useEffectEvent(load);
  useEffect(() => {
    if (!key) return;
    let live = true;
    let url: string | null = null;
    fetchBlob().then((blob) => {
      if (!live) return;
      url = URL.createObjectURL(blob);
      setState({ key, url });
    }, () => undefined);
    return () => {
      live = false;
      if (url) { const dead = url; URL.revokeObjectURL(dead); setState((s) => (s?.url === dead ? null : s)); }
    };
  }, [key]);
  return key && state?.key === key ? state.url : undefined;
}

/** blob: URL of a file the user just picked (shown before it is saved); revoked when the file changes. */
export function useFileUrl(file: File | null): string | undefined {
  return useBlobUrl(file ? `file:${file.name}:${file.size}:${file.lastModified}` : null, () => Promise.resolve(file!));
}
