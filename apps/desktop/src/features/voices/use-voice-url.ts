import { useEffect, useState } from "react";
import { useApi } from "@/lib/api/context";
import { fetchVoiceBlob } from "./api";

/** blob: URL of a voice clip (the content route needs the API token); revoked on change/unmount. "failed" when the fetch fails; null while loading or idle. */
export function useVoiceUrl(voiceId: string | null): string | "failed" | null {
  const api = useApi();
  const [state, setState] = useState<{ id: string; url: string | "failed" } | null>(null);
  useEffect(() => {
    if (!voiceId) return;
    let live = true;
    let url: string | null = null;
    fetchVoiceBlob(api, voiceId).then((blob) => {
      if (!live) return;
      url = URL.createObjectURL(blob);
      setState({ id: voiceId, url });
    }, () => { if (live) setState({ id: voiceId, url: "failed" }); });
    // Drop the URL from state as it is revoked, so a re-run never hands a dead blob: URL to <audio>.
    return () => { live = false; if (url) { const dead = url; URL.revokeObjectURL(dead); setState((s) => (s?.url === dead ? null : s)); } };
  }, [api, voiceId]);
  return voiceId && state?.id === voiceId ? state.url : null;
}
