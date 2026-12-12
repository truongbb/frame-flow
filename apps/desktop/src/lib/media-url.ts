import { useEffect, useState } from "react";
import { useNative } from "@/app/providers";

/** Resolves an artifact to a media URL; null while loading, when absent, or when access fails. */
export function useMediaUrl(projectId: string | null, artifactId: string | null): string | null {
  const native = useNative();
  const [resolved, setResolved] = useState<{ key: string; url: string | null } | null>(null);
  const key = projectId && artifactId ? `${projectId}/${artifactId}` : null;
  useEffect(() => {
    if (!projectId || !artifactId) return;
    let live = true;
    const k = `${projectId}/${artifactId}`;
    native.requestMediaUrl(projectId, artifactId).then((url) => { if (live) setResolved({ key: k, url }); }, () => { if (live) setResolved({ key: k, url: null }); });
    return () => { live = false; };
  }, [native, projectId, artifactId]);
  return key && resolved?.key === key ? resolved.url : null;
}
