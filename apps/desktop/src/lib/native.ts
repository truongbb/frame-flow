import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { translate } from "@/i18n";
import { isDesktop } from "./sidecar";
import { requestMediaUrl } from "./api/media";

export const VIDEO_EXTENSIONS = ["mp4", "mov", "mkv", "webm", "flv", "m4v"] as const;

export const defaultNative = {
  async pickDirectory(title?: string): Promise<string | null> {
    const path = await open({ directory: true, multiple: false, title: title ?? translate("common.chooseProjectFolder") });
    return typeof path === "string" ? path : null;
  },
  async pickVideoFiles(): Promise<string[]> {
    const paths = await open({ multiple: true, filters: [{ name: translate("common.videoFiles"), extensions: [...VIDEO_EXTENSIONS] }] });
    if (paths === null) return [];
    return Array.isArray(paths) ? paths : [paths];
  },
  async revealInFolder(projectId: string, relPath: string): Promise<void> {
    await invoke("reveal_in_folder", { projectId, relPath });
  },
  /** Opens one http(s) link in the default browser; the native side refuses any other scheme. */
  async openExternalUrl(url: string): Promise<void> {
    if (isDesktop()) await invoke("open_external_url", { url });
    else window.open(url, "_blank", "noopener,noreferrer");
  },
  requestMediaUrl,
  async notifyOs(title: string, body: string): Promise<void> {
    if (isDesktop()) await invoke("notify_os", { title, body });
  },
  async onCloseRequested(handler: (event: { preventDefault(): void }) => void | Promise<void>): Promise<() => void> {
    if (!isDesktop()) return () => undefined;
    return getCurrentWindow().onCloseRequested(handler);
  },
  async destroyWindow(): Promise<void> {
    if (isDesktop()) await getCurrentWindow().destroy();
  },
};
