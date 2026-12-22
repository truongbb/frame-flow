import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";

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

  it("lets Settings expand independently and opens the selected section", async () => {
    const api = createMockApi().on("GET", "/projects", []);
    const app = renderApp({ route: "/", api });
    const nav = within(screen.getByRole("navigation", { name: "Main navigation" }));
    expect(nav.queryByRole("link", { name: "About" })).toBeNull();
    await app.user.click(nav.getByRole("button", { name: "Expand Settings menu" }));
    expect(app.location()).toBe("/");
    expect(nav.getByRole("link", { name: "Recents" })).toBeVisible();
    expect(nav.getByRole("link", { name: "AI Connections" })).toBeVisible();
    await app.user.click(nav.getByRole("link", { name: "About" }));
    expect(app.location()).toBe("/settings?section=about");
    expect(nav.getByRole("link", { name: "About" })).toHaveAttribute("aria-current", "page");
    await app.user.click(nav.getByRole("button", { name: "Collapse Settings menu" }));
    expect(nav.queryByRole("link", { name: "About" })).toBeNull();
    expect(app.location()).toBe("/settings?section=about");
    await app.user.click(nav.getByRole("link", { name: "Settings" }));
    expect(nav.getByRole("link", { name: "Providers" })).toBeVisible();
  });
});
