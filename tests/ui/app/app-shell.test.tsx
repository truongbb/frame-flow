import { screen } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); localStorage.removeItem("frameflow.sidebar"); });
const api = () => createMockApi().on("GET", "/projects", []);

it("hides the sidebar on the video workspace and restores the saved preference on leaving", async () => {
  localStorage.setItem("frameflow.sidebar", "collapsed");
  const app = renderApp({ route: "/projects/p1/sources/s1/logs", api: api() });
  expect(screen.queryByRole("navigation", { name: "Main navigation" })).toBeNull();
  expect(screen.queryByRole("button", { name: /sidebar/i })).toBeNull();
  await app.user.click(screen.getByRole("link", { name: "Workspace" }));
  expect(await screen.findByRole("navigation", { name: "Main navigation" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeVisible();
  expect(localStorage.getItem("frameflow.sidebar")).toBe("collapsed");
});
it("renders the shell in Vietnamese", () => {
  renderApp({ route: "/", api: api(), locale: "vi" });
  expect(screen.getByRole("link", { name: "Dự án" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Cài đặt" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Thu gọn thanh bên" })).toBeVisible();
});
it("lists General first in the Settings submenu", async () => {
  const app = renderApp({ route: "/", api: api() });
  await app.user.click(screen.getByRole("button", { name: "Expand Settings menu" }));
  const links = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
  expect(links).toContain("/settings?section=general");
  expect(links.indexOf("/settings?section=general")).toBeLessThan(links.indexOf("/settings?section=providers"));
});
