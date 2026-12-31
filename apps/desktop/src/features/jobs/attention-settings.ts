import { create } from "zustand";
import { NOTIFY_ATTENTION_KEY, readNotifyEnabled } from "./attention-model";

interface NotifyAttentionState { enabled: boolean; setEnabled(enabled: boolean): void }

/** The "notify me when a video needs me" preference, kept in this window's storage; on by default. */
export const useNotifyAttention = create<NotifyAttentionState>()((set) => ({
  enabled: readNotifyEnabled(),
  setEnabled: (enabled) => {
    try { localStorage.setItem(NOTIFY_ATTENTION_KEY, enabled ? "on" : "off"); } catch { /* The choice still applies for this session. */ }
    set({ enabled });
  },
}));
