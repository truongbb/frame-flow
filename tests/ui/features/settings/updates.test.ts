import { beforeEach, describe, expect, it, vi } from "vitest";

const invoke = vi.fn();

import { useAppUpdate } from "@/lib/updates";

function desktop() { Object.defineProperty(window, "__TAURI_INTERNALS__", { configurable: true, value: { transformCallback: () => 1, invoke } }); }
const info = (extra: Partial<{ version: string | null; downloaded: boolean }> = {}) => ({ configured: true, current_version: "0.1.0", version: null, notes: null, downloaded: false, ...extra });

describe("application updater lifecycle", () => {
  beforeEach(() => {
    desktop(); localStorage.clear(); invoke.mockReset();
    useAppUpdate.setState({ info: info(), phase: "idle", progress: null, error: null, checked: false, initialized: false, autoCheck: true, autoDownload: false });
  });

  it("checks manually, downloads with progress, then installs on request", async () => {
    invoke.mockImplementation(async (command: string, args?: { onProgress?: { onmessage?: (value: unknown) => void } }) => {
      if (command === "check_app_update") return info({ version: "0.2.0" });
      if (command === "download_app_update") { args?.onProgress?.onmessage?.({ downloaded: 50, total: 100 }); return info({ version: "0.2.0", downloaded: true }); }
      if (command === "install_app_update") return undefined;
      return info();
    });
    await useAppUpdate.getState().check();
    expect(useAppUpdate.getState().info?.version).toBe("0.2.0");
    await useAppUpdate.getState().download();
    expect(useAppUpdate.getState().progress).toEqual({ downloaded: 50, total: 100 });
    expect(useAppUpdate.getState().info?.downloaded).toBe(true);
    await useAppUpdate.getState().install();
    expect(invoke.mock.lastCall?.[0]).toBe("install_app_update");
  });

  it("does not check the network when automatic checking is disabled", async () => {
    useAppUpdate.getState().setAutoCheck(false);
    invoke.mockResolvedValue(info());
    await useAppUpdate.getState().initialize();
    expect(invoke.mock.calls.some(([command]) => command === "get_app_update")).toBe(true);
    expect(invoke.mock.calls.some(([command]) => command === "check_app_update")).toBe(false);
  });

  it("keeps the update available after a failed download so the user can retry", async () => {
    useAppUpdate.setState({ info: info({ version: "0.2.0" }) });
    invoke.mockRejectedValueOnce(new Error("network down"));
    await useAppUpdate.getState().download();
    expect(useAppUpdate.getState().phase).toBe("idle");
    expect(useAppUpdate.getState().info?.version).toBe("0.2.0");
    invoke.mockResolvedValueOnce(info({ version: "0.2.0", downloaded: true }));
    await useAppUpdate.getState().download();
    expect(useAppUpdate.getState().info?.downloaded).toBe(true);
  });
});
