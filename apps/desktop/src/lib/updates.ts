import { Channel, invoke } from "@tauri-apps/api/core";
import { create } from "zustand";
import { isDesktop } from "./sidecar";

export interface AppUpdateInfo { configured: boolean; current_version: string; version: string | null; notes: string | null; downloaded: boolean }
export interface UpdateProgress { downloaded: number; total: number | null }
type Phase = "idle" | "checking" | "downloading" | "installing";
interface UpdateStore {
  info: AppUpdateInfo | null; phase: Phase; progress: UpdateProgress | null; error: string | null; checked: boolean; initialized: boolean; autoCheck: boolean; autoDownload: boolean;
  initialize(): Promise<void>; check(): Promise<void>; download(): Promise<void>; install(): Promise<void>; setAutoCheck(value: boolean): void; setAutoDownload(value: boolean): void;
}
function preference(key: string, fallback: boolean): boolean { try { const value = localStorage.getItem(key); return value === null ? fallback : value === "true"; } catch { return fallback; } }
function savePreference(key: string, value: boolean) { try { localStorage.setItem(key, String(value)); } catch { /* session fallback */ } }
export const useAppUpdate = create<UpdateStore>((set, get) => ({
  info: null, phase: "idle", progress: null, error: null, checked: false, initialized: false,
  autoCheck: preference("frameflow.updates.autoCheck", true), autoDownload: preference("frameflow.updates.autoDownload", false),
  async initialize() { if (get().initialized || !isDesktop()) return; set({ initialized: true }); try { set({ info: await invoke<AppUpdateInfo>("get_app_update") }); } catch { set({ error: "UPDATE_CONFIGURATION" }); return; } if (get().autoCheck) await get().check(); },
  async check() { if (!isDesktop() || get().phase !== "idle") return; set({ phase: "checking", error: null }); try { const info = await invoke<AppUpdateInfo>("check_app_update"); set({ info, checked: true, phase: "idle" }); if (info.version && !info.downloaded && get().autoDownload) await get().download(); } catch (error) { set({ phase: "idle", error: String(error) }); } },
  async download() { if (get().phase !== "idle" || !get().info?.version) return; set({ phase: "downloading", error: null, progress: { downloaded: 0, total: null } }); const onProgress = new Channel<UpdateProgress>(); onProgress.onmessage = (progress) => set({ progress }); try { set({ info: await invoke<AppUpdateInfo>("download_app_update", { onProgress }), phase: "idle" }); } catch (error) { set({ phase: "idle", error: String(error), progress: null }); } },
  async install() { if (get().phase !== "idle" || !get().info?.downloaded) return; set({ phase: "installing", error: null }); try { await invoke("install_app_update"); } catch (error) { set({ phase: "idle", error: String(error) }); } },
  setAutoCheck(value) { savePreference("frameflow.updates.autoCheck", value); set({ autoCheck: value }); }, setAutoDownload(value) { savePreference("frameflow.updates.autoDownload", value); set({ autoDownload: value }); },
}));
