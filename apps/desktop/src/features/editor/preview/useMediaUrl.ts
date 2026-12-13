import { useCallback, useEffect, useRef, useState } from "react";
import { useNative } from "@/app/providers";

/** A ticket belongs to one artifact key. Superseded requests and unmounts cannot publish it. */
export function useMediaUrl(
  projectId: string,
  artifactId: string | null,
): {
  url: string | null;
  error: Error | null;
  renew: () => Promise<string | null>;
} {
  const native = useNative();
  const key = `${projectId}:${artifactId ?? ""}`;
  const [resolved, setResolved] = useState<{
    key: string;
    url: string | null;
    error: Error | null;
  }>({ key: "", url: null, error: null });
  const epoch = useRef(0);
  const mounted = useRef(true);
  const renew = useCallback(async () => {
    const mine = ++epoch.current;
    if (!artifactId) return null;
    try {
      const url = await native.requestMediaUrl(projectId, artifactId);
      if (mounted.current && mine === epoch.current)
        setResolved({ key, url, error: null });
      return mounted.current && mine === epoch.current ? url : null;
    } catch (e) {
      if (mounted.current && mine === epoch.current)
        setResolved({
          key,
          url: null,
          error: e instanceof Error ? e : new Error(String(e)),
        });
      return null;
    }
  }, [native, projectId, artifactId, key]);
  // URL resolution synchronizes an external artifact service, with epoch-guarded async state.
  useEffect(() => {
    mounted.current = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void renew();
    return () => {
      epoch.current++;
    };
  }, [renew]);
  useEffect(
    () => () => {
      mounted.current = false;
      epoch.current++;
    },
    [],
  );
  return {
    url: resolved.key === key ? resolved.url : null,
    error: resolved.key === key ? resolved.error : null,
    renew,
  };
}
