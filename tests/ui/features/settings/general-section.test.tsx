// tests/ui/features/settings/general-section.test.tsx
import { screen } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { useConnectionStore } from "@/lib/connection-store";

beforeEach(() => useConnectionStore.getState().reset());

it("switches the whole UI to Vietnamese without a restart and remembers it", async () => {
  const app = renderApp({ route: "/settings?section=general", api: createMockApi().on("GET", "/projects", []) });
  const group = await screen.findByRole("radiogroup", { name: "Language" });
  expect(group).toBeVisible();
  await app.user.click(screen.getByRole("radio", { name: "Tiếng Việt" }));
  // The translated shell link ("Dự án") arrives with Task 12's AppShell; until then prove the live switch on this section.
  expect(await screen.findByRole("heading", { name: "Chung" })).toBeVisible();
  expect(screen.getByRole("radiogroup", { name: "Ngôn ngữ" })).toBeVisible();
  expect(localStorage.getItem("frameflow.locale")).toBe("vi");
  expect(document.documentElement.lang).toBe("vi");
});
it("offers the appearance switch in Settings", async () => {
  const app = renderApp({ route: "/settings?section=general", api: createMockApi().on("GET", "/projects", []) });
  const radios = await screen.findAllByRole("radio", { name: "Dark" });
  await app.user.click(radios[radios.length - 1]);
  expect(document.documentElement.dataset.theme).toBe("dark");
});
