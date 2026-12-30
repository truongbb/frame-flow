import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { useSyncStore } from "@/features/jobs/sync-store";
import { fx } from "../../support/fixtures";
import { renderStudio, studioApi } from "./support";

const notify = vi.hoisted(() => vi.fn());
vi.mock("@/lib/ui/notifications", async (orig) => ({ ...(await orig<typeof import("@/lib/ui/notifications")>()), notify }));

beforeEach(() => {
  localStorage.clear(); notify.mockClear();
  useConnectionStore.getState().reset(); useProjectStore.getState().clear(); useSyncStore.getState().reset();
});

describe("Save as preset through presetFromSource", () => {
  it("names the library items the engine created in the success notice", async () => {
    const preset = fx.preset({ id: "pr2", name: "Mới" });
    const a = studioApi().on("POST", "/presets/from-source", {
      preset, created_library_items: [{ kind: "watermark", id: "w1", name: "Logo A" }, { kind: "subtitle_style", id: "s1", name: "Kiểu B" }],
    });
    const { user } = renderStudio({ api: a });
    await user.click(await screen.findByRole("button", { name: "No preset" }));
    await user.click(await within(await screen.findByRole("dialog")).findByRole("button", { name: "Save as preset…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Save this setup as a preset" }));
    await user.type(dialog.getByRole("textbox", { name: "Preset name" }), "Mới");
    await waitFor(() => expect(dialog.getByRole("button", { name: "Save as preset" })).toBeEnabled());
    await user.click(dialog.getByRole("button", { name: "Save as preset" }));
    await waitFor(() => expect(notify).toHaveBeenCalled());
    const call = a.calls.find((c) => c.method === "POST" && c.path === "/presets/from-source")!;
    expect(call.body).toMatchObject({ source_id: "s1", name: "Mới" });
    expect(notify.mock.calls[0][0]).toContain("Logo A, Kiểu B");
  });
});
