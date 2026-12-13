import { describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { renderApp } from "../support/render-app";
import { createFakeSidecar } from "../support/fake-sidecar";
import { createMockApi } from "../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";
import { paths } from "@/app/routes";
import {
  fixtureEditorState,
  fixturePreview,
} from "../features/editor/fixtures";

describe("sidecar gate", () => {
  it("shows the starting overlay, then the app when ready", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({ state: "starting" });
    renderApp({
      route: "/",
      sidecar,
      api: createMockApi().on("GET", "/projects", []),
    });
    expect(screen.getByRole("dialog")).toHaveTextContent(
      "Starting FrameFlow engine",
    );
    act(() => sidecar.setState({ state: "ready", port: 5000 }));
    expect(
      await screen.findByRole("heading", { name: "Projects" }),
    ).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
  it("shows reason, exit code and stderr tail when unavailable and restarts on click", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({
      state: "unavailable",
      reason: "SIDECAR_BIND_FAILED",
      exit_code: 3,
      stderr_tail: ["boom"],
    });
    const { user } = renderApp({ route: "/", sidecar });
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(dialog).toHaveTextContent("Engine stopped"));
    expect(dialog).toHaveTextContent("SIDECAR_BIND_FAILED");
    expect(dialog).toHaveTextContent("Exit code 3");
    expect(screen.getByText("boom").tagName).toBe("PRE");
    await user.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(sidecar.restartCalls).toBe(1);
  });
  it("shows the incompatible message with both API versions", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({
      state: "incompatible",
      expected_api_version: 1,
      actual_api_version: 99,
    });
    renderApp({ route: "/", sidecar });
    await waitFor(() =>
      expect(screen.getByRole("dialog")).toHaveTextContent(
        "Engine version mismatch (expected API 1, got 99). Reinstall FrameFlow.",
      ),
    );
  });
  it("keeps routed content mounted while the engine is unavailable", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({ state: "ready", port: 5000 });
    const api = createMockApi()
      .on("GET", "/settings/providers", { providers: [] })
      .on("GET", "/models", { models: [] });
    const { user } = renderApp({ route: "/presets/new", sidecar, api });
    const name = await screen.findByLabelText("Name", { selector: "input" });
    await user.type(name, "Draft kept");
    act(() =>
      sidecar.setState({
        state: "unavailable",
        reason: "crashed",
        exit_code: 1,
        stderr_tail: [],
      }),
    );
    expect(await screen.findByRole("dialog")).toHaveTextContent(
      "Engine stopped",
    );
    expect(name.closest("[inert]")).not.toBeNull();
    act(() => sidecar.setState({ state: "ready", port: 5000 }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByLabelText("Name", { selector: "input" })).toBe(name);
    expect(name).toHaveValue("Draft kept");
  });
  it("bumps generation and builds a new client when port or token changes", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar(
      { state: "ready", port: 5000 },
      { token: "a" },
    );
    const createApi = vi.fn((_conn: { base_url: string; token: string }) =>
      createMockApi(),
    );
    renderApp({ route: "/", sidecar, api: createApi });
    await waitFor(() =>
      expect(useConnectionStore.getState().generation).toBe(1),
    );
    act(() => sidecar.setState({ state: "ready", port: 5000 }, { token: "a" }));
    await waitFor(() => expect(createApi).toHaveBeenCalledTimes(1));
    act(() => sidecar.setState({ state: "ready", port: 5001 }, { token: "b" }));
    await waitFor(() =>
      expect(useConnectionStore.getState().generation).toBe(2),
    );
    expect(createApi).toHaveBeenCalledTimes(2);
    expect(createApi.mock.calls[1][0]).toMatchObject({
      base_url: "http://127.0.0.1:5001",
      token: "b",
    });
  });
  it("opens diagnostics from the failure overlay with working native controls and no useApi call", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({
      state: "unavailable",
      reason: "crashed",
      exit_code: null,
      stderr_tail: [],
    });
    const createApi = vi.fn((_conn: { base_url: string; token: string }) =>
      createMockApi(),
    );
    const { user, location } = renderApp({
      route: "/",
      sidecar,
      api: createApi,
    });
    await user.click(
      await screen.findByRole("link", { name: "Open diagnostics" }),
    );
    expect(
      await screen.findByRole("heading", { name: "Diagnostics" }),
    ).toBeVisible();
    expect(location()).toBe(paths.diagnostics);
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(sidecar.restartCalls).toBe(1);
    expect(createApi).not.toHaveBeenCalled();
  });
  it("registers the editor route and loads its state", async () => {
    useConnectionStore.getState().reset();
    const api = createMockApi().on("GET", "/projects/p1", {
      id: "p1",
      name: "Alpha",
      root_path: "/x",
      schema_version: 1,
      created_at: "",
      updated_at: "",
    });
    api
      .on(
        "GET",
        "/sources/s1/editor",
        fixtureEditorState({ project_id: "p1", source_id: "s1" }),
      )
      .on("GET", "/sources/s1/preview", fixturePreview());
    renderApp({ route: paths.editor("p1", "s1"), api });
    expect(
      await screen.findByRole("listbox", { name: "Subtitles" }),
    ).toBeVisible();
  });
  it("marks the active navigation link", async () => {
    useConnectionStore.getState().reset();
    renderApp({ route: "/presets" });
    expect(
      await screen.findByRole("link", { name: "Presets" }),
    ).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Projects" })).not.toHaveAttribute(
      "aria-current",
    );
  });
});
