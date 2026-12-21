import { afterEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { renderApp } from "../support/render-app";
import { createFakeSidecar } from "../support/fake-sidecar";
import type { SidecarConnection, SidecarState } from "@/lib/sidecar";
import { createMockApi } from "../support/mock-api";
import { ENGINE_RETRY_DELAY_MS } from "@/app/SidecarGate";
import { useConnectionStore } from "@/lib/connection-store";
import { paths } from "@/app/routes";
import {
  fixtureEditorState,
  fixturePreview,
} from "../features/editor/fixtures";

describe("sidecar gate", () => {
  afterEach(() => vi.useRealTimers());
  async function exhaustRestarts() {
    await act(async () => { await Promise.resolve(); });
    for (let i = 0; i < 5; i++) await act(async () => { await vi.advanceTimersByTimeAsync(ENGINE_RETRY_DELAY_MS); });
  }
  const unavailable: SidecarState = { state: "unavailable", reason: "startup timeout", exit_code: null, stderr_tail: [] };
  it("stops automatically after five failures even when restart rejects", async () => {
    vi.useFakeTimers();
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar(unavailable);
    const restart = vi.spyOn(sidecar, "restart").mockRejectedValue(new Error("native failure"));
    renderApp({ route: "/", sidecar });
    await exhaustRestarts();
    expect(restart).toHaveBeenCalledTimes(5);
    expect(screen.getByRole("button", { name: "Engine unavailable" })).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
    expect(restart).toHaveBeenCalledTimes(5);
  });
  it("does not overlap restarts or retry after unmounting", async () => {
    vi.useFakeTimers();
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar(unavailable);
    let finish!: (s: SidecarState) => void;
    const restart = vi.spyOn(sidecar, "restart").mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const { unmount } = renderApp({ route: "/", sidecar });
    await act(async () => { await Promise.resolve(); await vi.advanceTimersByTimeAsync(ENGINE_RETRY_DELAY_MS); });
    act(() => { sidecar.setState(unavailable); sidecar.setState(unavailable); });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(restart).toHaveBeenCalledTimes(1);
    unmount();
    await act(async () => { finish(unavailable); await vi.advanceTimersByTimeAsync(60_000); });
    expect(restart).toHaveBeenCalledTimes(1);
  });
  it("cancels a scheduled retry when the engine connects", async () => {
    vi.useFakeTimers();
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar(unavailable);
    renderApp({ route: "/", sidecar, api: createMockApi().on("GET", "/projects", []) });
    await act(async () => { await Promise.resolve(); });
    await act(async () => { sidecar.setState({ state: "ready", port: 5000 }); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(sidecar.restartCalls).toBe(0);
    expect(screen.getByRole("button", { name: "New project" })).toBeEnabled();
  });
  it("does not adopt an older Ready response after a failure event", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({ state: "starting" });
    let finish!: (c: SidecarConnection) => void;
    vi.spyOn(sidecar, "getConnection").mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    const createApi = vi.fn(() => createMockApi());
    renderApp({ route: "/", sidecar, api: createApi });
    act(() => sidecar.setState(unavailable));
    await act(async () => { finish({ state: { state: "ready", port: 5000 }, base_url: "http://127.0.0.1:5000", ws_url: "ws://127.0.0.1:5000/events", token: "old" }); });
    expect(useConnectionStore.getState().sidecar.state).toBe("unavailable");
    expect(createApi).not.toHaveBeenCalled();
  });
  it("shows screens while the engine starts and only enables their actions once it is ready", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({ state: "starting" });
    renderApp({
      route: "/",
      sidecar,
      api: createMockApi().on("GET", "/projects", []),
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("heading", { name: "Projects" })).toBeVisible();
    expect(screen.queryByText(/The local engine is starting/)).toBeNull();
    expect(screen.getByRole("button", { name: "New project" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "Projects" })).toBeVisible();
    expect(screen.getByRole("status", { name: "Live updates: Starting local engine" })).toBeVisible();
    act(() => sidecar.setState({ state: "ready", port: 5000 }));
    await waitFor(() => expect(screen.getByRole("button", { name: "New project" })).toBeEnabled());
    expect(screen.queryByText(/The local engine is starting/)).toBeNull();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
  it("keeps failure compact in the top status area and exposes recovery actions", async () => {
    vi.useFakeTimers();
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({
      state: "unavailable",
      reason: "SIDECAR_BIND_FAILED",
      exit_code: 3,
      stderr_tail: ["boom"],
    });
    const { user } = renderApp({ route: "/", sidecar });
    await exhaustRestarts();
    vi.useRealTimers();
    expect(sidecar.restartCalls).toBe(5);
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Engine unavailable" }));
    expect(screen.getByRole("region", { name: "Engine recovery options" })).toHaveTextContent("SIDECAR_BIND_FAILED");
    await user.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(sidecar.restartCalls).toBe(6);
  });
  it("shows the incompatible message with both API versions", async () => {
    useConnectionStore.getState().reset();
    const sidecar = createFakeSidecar({
      state: "incompatible",
      expected_api_version: 1,
      actual_api_version: 99,
    });
    const { user } = renderApp({ route: "/", sidecar });
    await user.click(await screen.findByRole("button", { name: "Engine unavailable" }));
    expect(screen.getByRole("region", { name: "Engine recovery options" })).toHaveTextContent("Engine version mismatch (expected API 1, got 99). Reinstall FrameFlow.");
    expect(screen.queryByRole("dialog")).toBeNull();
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
    expect(screen.getByRole("status", { name: "Live updates: Reconnecting engine (1/5)" })).toBeVisible();
    expect(name).toBeDisabled();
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
  it("opens diagnostics from the status menu with working native controls and no useApi call", async () => {
    vi.useFakeTimers();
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
    await exhaustRestarts();
    vi.useRealTimers();
    await user.click(screen.getByRole("button", { name: "Engine unavailable" }));
    await user.click(
      screen.getByRole("link", { name: "Open diagnostics" }),
    );
    expect(
      await screen.findByRole("heading", { name: "Diagnostics" }),
    ).toBeVisible();
    expect(location()).toBe(paths.diagnostics);
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(sidecar.restartCalls).toBe(6);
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
      await screen.findByRole("grid", { name: "Subtitles" }),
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
