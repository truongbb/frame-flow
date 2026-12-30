import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createAppRouter, type RouteHandle } from "@/app/router";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";

const focus = (path: string) => createAppRouter({ memory: { initialEntries: [path] } }).state.matches
  .some((m) => (m.route.handle as RouteHandle | undefined)?.focus === true);

describe("createAppRouter", () => {
  it.each([["/projects/p1/sources/s1/setup", true], ["/projects/p1/sources/s1/editor", true], ["/projects/p1/sources/s1", true],
    ["/", false], ["/projects/p1", false], ["/projects/p1/batches/new", false], ["/settings", false], ["/diagnostics", false]])(
    "%s focus=%s", (path, expected) => expect(focus(path)).toBe(expected));
  it("matches every project level as a data route (visible to useMatches)", () => {
    const ids = createAppRouter({ memory: { initialEntries: ["/projects/p1/sources/s1/logs"] } }).state.matches.map((m) => m.route.path ?? "(layout)");
    expect(ids).toEqual(expect.arrayContaining(["projects/:projectId", "sources/:sourceId", "logs"]));
  });
  it("routes the library pages (lazy) inside the engine gate, not in focus mode", () => {
    for (const path of ["/watermarks", "/subtitle-styles"]) {
      const router = createAppRouter({ memory: { initialEntries: [path] } });
      expect(router.state.matches.map((m) => m.route.path)).toContain(path.slice(1));
      expect(focus(path)).toBe(false);
    }
  });
  it("renders the translated not-found screen", async () => {
    renderApp({ route: "/nope", api: createMockApi() });
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeVisible();
  });
});
