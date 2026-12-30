import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import tauriConfig from "../../../apps/desktop/src-tauri/tauri.conf.json";

beforeEach(() => {
  useConnectionStore.getState().reset();
  useProjectStore.getState().clear();
  localStorage.removeItem("frameflow.sidebar");
});

describe("sidebar submenu disclosure", () => {
  it("collapses and expands Projects without navigating", async () => {
    const app = renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []) });
    const nav = within(screen.getByRole("navigation", { name: "Main navigation" }));
    const toggle = nav.getByRole("button", { name: "Collapse Projects menu" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(document.getElementById(toggle.getAttribute("aria-controls")!)).toContainElement(nav.getByRole("link", { name: "Recents" }));

    await app.user.click(toggle);
    expect(nav.queryByRole("link", { name: "Recents" })).toBeNull();
    expect(nav.getByRole("link", { name: "Projects" })).toBeVisible();
    expect(app.location()).toBe("/");

    const collapsed = nav.getByRole("button", { name: "Expand Projects menu" });
    collapsed.focus();
    await app.user.keyboard("{Enter}");
    expect(nav.getByRole("link", { name: "Recents" })).toBeVisible();
    expect(collapsed).toHaveAttribute("aria-expanded", "true");
  });

  it("leaves the settings sections to the Settings page's own menu", async () => {
    const app = renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []) });
    const nav = within(screen.getByRole("navigation", { name: "Main navigation" }));
    expect(nav.queryByRole("button", { name: /Settings menu/ })).toBeNull();
    await app.user.click(nav.getByRole("link", { name: "Settings" }));
    expect(app.location()).toBe("/settings");
    expect(nav.queryByRole("link", { name: "About" })).toBeNull();
  });

  it("lists Voices right under Presets and opens the voice library", async () => {
    const app = renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []).on("GET", "/voices", []) });
    const nav = within(screen.getByRole("navigation", { name: "Main navigation" }));
    const names = nav.getAllByRole("link").map((l) => l.textContent);
    expect(names.indexOf("Voices")).toBe(names.indexOf("Presets") + 1);
    await app.user.click(nav.getByRole("link", { name: "Voices" }));
    expect(app.location()).toBe("/voices");
    expect(await screen.findByRole("heading", { level: 1, name: "Voices" })).toBeInTheDocument();
  });

  it("lists Watermarks and Subtitle styles right under Voices and opens their libraries", async () => {
    const api = createMockApi().on("GET", "/projects", []).on("GET", "/watermark-library", []).on("GET", "/subtitle-style-library", []);
    const app = renderApp({ route: "/", api });
    const nav = within(screen.getByRole("navigation", { name: "Main navigation" }));
    const names = nav.getAllByRole("link").map((l) => l.textContent);
    expect(names.indexOf("Watermarks")).toBe(names.indexOf("Voices") + 1);
    expect(names.indexOf("Subtitle styles")).toBe(names.indexOf("Voices") + 2);
    await app.user.click(nav.getByRole("link", { name: "Watermarks" }));
    expect(app.location()).toBe("/watermarks");
    expect(await screen.findByRole("heading", { level: 1, name: "Watermarks" })).toBeInTheDocument();
    await app.user.click(nav.getByRole("link", { name: "Subtitle styles" }));
    expect(app.location()).toBe("/subtitle-styles");
    expect(await screen.findByRole("heading", { level: 1, name: "Subtitle styles" })).toBeInTheDocument();
    expect(nav.getByRole("link", { name: "Subtitle styles" })).toHaveAttribute("aria-current", "page");
  });

  it("shows the engine state once, at the foot of the sidebar", () => {
    renderApp({ route: "/", api: createMockApi().on("GET", "/projects", []) });
    const states = screen.getAllByRole("status", { name: /^Live updates:/ });
    expect(states).toHaveLength(1);
    expect(states[0].closest("aside")).not.toBeNull();
    expect(screen.queryByText("Local engine connected")).toBeNull();
  });

  it("shows the version the installer is built with", () => {
    const api = createMockApi().on("GET", "/projects", []);
    // The version stands next to the engine state once the engine is ready.
    useConnectionStore.setState({ sidecar: { state: "ready", port: 5000 }, api });
    renderApp({ route: "/", api });
    const sidebar = within(document.querySelector("aside")!);
    expect(sidebar.getByText(`v${tauriConfig.version}`)).toBeInTheDocument();
  });
});
