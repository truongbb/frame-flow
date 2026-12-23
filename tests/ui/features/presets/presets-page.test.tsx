import { beforeEach, describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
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
});
