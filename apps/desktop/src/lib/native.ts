import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";
import { requestMediaUrl } from "./api/media";

export const VIDEO_EXTENSIONS = ["mp4", "mov", "mkv", "webm", "flv", "m4v"] as const;

export const defaultNative = {
  async pickDirectory(): Promise<string | null> {
    const path = await open({ directory: true, multiple: false, title: "Choose a project folder" });
    return typeof path === "string" ? path : null;
  },
  async pickVideoFiles(): Promise<string[]> {
    const paths = await open({ multiple: true, filters: [{ name: "Video", extensions: [...VIDEO_EXTENSIONS] }] });
    if (paths === null) return [];
    return Array.isArray(paths) ? paths : [paths];
  },
  async revealInFolder(projectId: string, relPath: string): Promise<void> {
    await invoke("reveal_in_folder", { projectId, relPath });
  },
  requestMediaUrl,
};
