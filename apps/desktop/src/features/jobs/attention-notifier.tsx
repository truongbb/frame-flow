import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";
import { useNative } from "@/app/providers";
import { useT } from "@/i18n";
import { useApi, useGeneration } from "@/lib/api/context";
import { notify } from "@/lib/ui/notifications";
import { getAttention } from "./attention-api";
import { attentionPath, type AttentionItem } from "./attention-model";
import { useNotifyAttention } from "./attention-settings";
import { startAttentionWatch } from "./attention-watch";
import { useSyncOptional } from "./sync-context";

/** More than this many new occurrences at once become one summary toast, so a burst cannot bury the screen. */
export const MAX_ATTENTION_TOASTS = 4;

/**
 * Headless: tells the user when a video needs them (preview to approve, a retry, an AI that needs review or failed),
 * with a toast that opens the video and, while the window is not focused, an operating-system notification.
 */
export function AttentionNotifier() {
  const t = useT();
  const native = useNative();
  const navigate = useNavigate();
  const api = useApi();
  const generation = useGeneration();
  const engine = useSyncOptional();
  const enabled = useNotifyAttention((s) => s.enabled);
  // The watcher outlives renders: it reads the latest helpers from here instead of restarting on each one.
  const latest = useRef({ t, native, navigate });
  useEffect(() => { latest.current = { t, native, navigate }; });

  useEffect(() => {
    if (!engine || !enabled) return;
    function announce(items: AttentionItem[]): void {
      const { t: tr, native: nat, navigate: go } = latest.current;
      const unfocused = typeof document !== "undefined" && !document.hasFocus();
      const message = (item: AttentionItem) => tr(`attention.${item.kind}`, { title: item.title ?? tr("attention.untitled") });
      for (const item of items.slice(0, MAX_ATTENTION_TOASTS)) {
        const text = message(item);
        notify(text, "warning", { label: tr("attention.open"), onClick: () => go(attentionPath(item)) });
        if (unfocused) void nat.notifyOs("FrameFlow", text).catch(() => undefined);
      }
      const rest = items.length - MAX_ATTENTION_TOASTS;
      if (rest > 0) {
        const text = tr("attention.more", { count: rest });
        notify(text, "warning");
        if (unfocused) void nat.notifyOs("FrameFlow", text).catch(() => undefined);
      }
    }
    return startAttentionWatch({ engine, load: () => getAttention(api), onFresh: announce });
  }, [engine, api, generation, enabled]);

  return null;
}
