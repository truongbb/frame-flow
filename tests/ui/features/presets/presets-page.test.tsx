import { beforeEach, describe, expect, it } from "vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { useConnectionStore } from "@/lib/connection-store";
import { useProjectStore } from "@/features/projects/project-store";
import { renderApp } from "../../support/render-app";
import { createMockApi } from "../../support/mock-api";
import { fx } from "../../support/fixtures";

beforeEach(() => { useConnectionStore.getState().reset(); useProjectStore.getState().clear(); });

describe("presets list", () => {
  it("renders presets as clickable cards that open the editor", async () => {
    const api = createMockApi().on("GET", "/presets", [fx.preset({ id: "pr1", name: "Demo" })]);
    const { user, location } = renderApp({ route: "/presets", api });
    const card = await screen.findByRole("link", { name: "Open preset Demo" });
    expect(card).toHaveAttribute("href", "/presets/pr1");
    expect(screen.queryByRole("link", { name: "Edit Demo" })).not.toBeInTheDocument();
    await user.click(card);
    expect(location()).toBe("/presets/pr1");
  });
  it("changes the one default, keeps its revision, and can unset it", async () => {
    const first = fx.preset({ id: "pr1", name: "First", is_default: true, revision: 3 });
    const second = fx.preset({ id: "pr2", name: "Second", revision: 7 });
    const api = createMockApi().on("GET", "/presets", [first, second])
      .on("PUT", "/presets/pr2/default", (body) => ({ ...second, is_default: (body as { is_default: boolean }).is_default }));
    const pending = api.defer("PUT", "/presets/pr2/default");
    const { user, location } = renderApp({ route: "/presets", api });
    const firstCard = (await screen.findByRole("link", { name: "Open preset First" })).closest("li")!;
    const secondCard = screen.getByRole("link", { name: "Open preset Second" }).closest("li")!;
    expect(within(firstCard).getByText("Default")).toBeVisible();
    await user.click(within(secondCard).getByRole("button", { name: "Make Second the default preset" }));
    expect(within(secondCard).getByRole("button", { name: "Make Second the default preset" })).toBeDisabled();
    expect(within(firstCard).getByRole("button", { name: "Unset First as the default preset" })).toBeDisabled();
    expect(location()).toBe("/presets");
    await act(async () => pending.resolve({ ...second, is_default: true }));
    expect(await screen.findByText("Second is now the default preset.")).toHaveAttribute("role", "status");
    expect(within(firstCard).queryByText("Default")).not.toBeInTheDocument();
    expect(within(secondCard).getByText("Default")).toBeVisible();
    expect(within(secondCard).getByText("Revision 7")).toBeVisible();
    expect(api.calls.find((c) => c.path === "/presets/pr2/default")).toMatchObject({ method: "PUT", body: { is_default: true }, projectId: undefined });
    await user.click(within(secondCard).getByRole("button", { name: "Unset Second as the default preset" }));
    await waitFor(() => expect(within(secondCard).queryByText("Default")).not.toBeInTheDocument());
    expect(screen.getByText("Second is no longer the default preset.")).toHaveAttribute("role", "status");
    expect(api.calls.filter((c) => c.path === "/presets/pr2/default").at(-1)?.body).toEqual({ is_default: false });
  });
  it("keeps the current default and re-enables actions when setting the default fails", async () => {
    const api = createMockApi().on("GET", "/presets", [fx.preset({ id: "pr1", name: "Demo", is_default: true })])
      .fail("PUT", "/presets/pr1/default", { status: 500, code: "INTERNAL_ERROR", message: "Could not change default" });
    const { user } = renderApp({ route: "/presets", api });
    const button = await screen.findByRole("button", { name: "Unset Demo as the default preset" });
    await user.click(button);
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes("Could not change default"))).toBe(true));
    expect(button).toBeEnabled();
    expect(screen.getByText("Default")).toBeVisible();
    expect(screen.queryByText("Demo is no longer the default preset.")).not.toBeInTheDocument();
  });
  it("shows the Vietnamese default badge and action", async () => {
    const api = createMockApi().on("GET", "/presets", [fx.preset({ name: "Demo", is_default: true })]);
    renderApp({ route: "/presets", api, locale: "vi" });
    expect(await screen.findByText("Mặc định")).toBeVisible();
    expect(screen.getByRole("button", { name: "Bỏ Demo khỏi preset mặc định" })).toBeEnabled();
  });
});
