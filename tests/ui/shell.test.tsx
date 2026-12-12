import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "@/App";
import type { DesktopBridge, Project, ProjectService } from "@/lib/session";
import { ApiError } from "@/lib/api/errors";

const project: Project = { id: "p-1", name: "Hội An travel notes", root_path: "/Projects/Hội An", created_at: "2026-12-11T08:00:00.000Z", updated_at: "2026-12-11T08:00:00.000Z", schema_version: 3 };
function fixtures(native = true) {
  const unlisten = vi.fn();
  const bridge: DesktopBridge = {
    isDesktop: () => native,
    connect: vi.fn().mockResolvedValue({ base_url: "http://127.0.0.1:5000", ws_url: "ws://127.0.0.1:5000/events", token: "never-render-me", state: { state: "ready", port: 5000 } }),
    listen: vi.fn().mockResolvedValue(unlisten), restart: vi.fn(), chooseDirectory: vi.fn().mockResolvedValue(project.root_path),
  };
  const service: ProjectService = { list: vi.fn().mockResolvedValue([]), get: vi.fn().mockResolvedValue(project), create: vi.fn().mockResolvedValue(project), health: vi.fn().mockResolvedValue({ app_version: "0.1.0", api_version: 1, schema_version: 3, asr: { status: "unavailable" }, ocr: { status: "unavailable" }, separation: { status: "unavailable" } }), capabilities: vi.fn().mockResolvedValue({ platform: "darwin", architecture: "arm64", cpu_count: 8, ram_bytes: 16 * 1024 ** 3, cuda: { status: "unavailable" }, metal: { status: "unverified" }, videotoolbox: { status: "unverified" } }) };
  const factory = () => service;
  return { bridge, service, factory, unlisten };
}
beforeAll(() => { HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); }; HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); }; });
afterEach(cleanup);
describe("M1 project shell", () => {
  it("keeps browser preview honest and does not call the native bridge", () => {
    const { bridge, factory } = fixtures(false);
    render(<App bridge={bridge} serviceFactory={factory} eventsEnabled={false} />);
    expect(screen.getByText("Design preview")).toBeTruthy();
    expect((screen.getByRole("button", { name: /New project/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(bridge.connect).not.toHaveBeenCalled();
    expect(screen.queryByText("never-render-me")).toBeNull();
  });
  it("loads projects from the authenticated service and re-fetches before opening", async () => {
    const { bridge, service, factory, unlisten } = fixtures(); vi.mocked(service.list).mockResolvedValue([project]);
    const view = render(<App bridge={bridge} serviceFactory={factory} eventsEnabled={false} />);
    await userEvent.click(await screen.findByRole("button", { name: /Hội An travel notes/ }));
    expect(service.get).toHaveBeenCalledWith("p-1");
    expect(await screen.findByText("No processing jobs have been started.")).toBeTruthy();
    expect(screen.queryByText("never-render-me")).toBeNull();
    view.unmount(); expect(unlisten).toHaveBeenCalledOnce();
  });
  it("creates a project using the chosen folder and displays the real response", async () => {
    const { bridge, service, factory } = fixtures(); const user = userEvent.setup();
    render(<App bridge={bridge} serviceFactory={factory} eventsEnabled={false} />);
    await waitFor(() => expect((screen.getByRole("button", { name: /New project/ }) as HTMLButtonElement).disabled).toBe(false));
    await user.click(screen.getByRole("button", { name: /New project/ }));
    await user.type(screen.getByLabelText("Project name"), project.name);
    await user.click(screen.getByRole("button", { name: "Browse" }));
    await user.click(screen.getByRole("dialog").querySelector("button[type=submit]")!);
    expect(service.create).toHaveBeenCalledWith({ name: project.name, root_path: project.root_path });
    expect(await screen.findByRole("heading", { name: project.name })).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("keeps failed creation in the dialog and shows root validation", async () => {
    const { bridge, service, factory } = fixtures();
    vi.mocked(service.create).mockRejectedValue(new ApiError("Choose another folder.", { status: 422, code: "PROJECT_ROOT_INVALID", fieldErrors: { "body.root_path": ["The directory is not writable."] } }));
    const user = userEvent.setup(); render(<App bridge={bridge} serviceFactory={factory} eventsEnabled={false} />);
    await waitFor(() => expect((screen.getByRole("button", { name: /New project/ }) as HTMLButtonElement).disabled).toBe(false));
    await user.click(screen.getByRole("button", { name: /New project/ }));
    await user.type(screen.getByLabelText("Project name"), "Draft"); await user.click(screen.getByRole("button", { name: "Browse" }));
    await user.click(screen.getByRole("dialog").querySelector("button[type=submit]")!);
    expect(await screen.findByText("The directory is not writable.")).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy(); expect(screen.queryByText("PROJECT CREATED")).toBeNull();
  });
  it("does not open a stale project if the server rejects it", async () => {
    const { bridge, service, factory } = fixtures(); vi.mocked(service.list).mockResolvedValue([project]); vi.mocked(service.get).mockRejectedValue(new ApiError("Project no longer exists.", { status: 404, code: "NOT_FOUND" }));
    render(<App bridge={bridge} serviceFactory={factory} eventsEnabled={false} />);
    await userEvent.click(await screen.findByRole("button", { name: /Hội An travel notes/ }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Project no longer exists.");
    expect(screen.queryByText("No processing jobs have been started.")).toBeNull();
  });
});
