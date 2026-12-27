import { act, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { renderApp } from "../support/render-app";
import { createMockApi } from "../support/mock-api";

const gate = vi.hoisted(() => {
  let open = () => {};
  const opened = new Promise<void>((resolve) => { open = resolve; });
  return { opened, open: () => open() };
});
// The test starts before anything was read ahead, on a slow disk.
vi.mock("@/app/router", async (original) => ({ ...(await original<object>()), preloadPages: async () => {} }));
vi.mock("@/features/voices/VoicesPage", async () => {
  await gate.opened;
  return { VoicesPage: () => <h1>Voices are here</h1> };
});

it("says a screen is loading until it is read", async () => {
  renderApp({ route: "/voices", api: createMockApi() });
  expect(await screen.findByText("Loading…")).toBeVisible();
  await act(async () => { gate.open(); });
  expect(await screen.findByRole("heading", { name: "Voices are here" })).toBeVisible();
  expect(screen.queryByText("Loading…")).toBeNull();
});
