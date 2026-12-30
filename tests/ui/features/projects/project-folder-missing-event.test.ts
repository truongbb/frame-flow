import { afterEach, describe, expect, it } from "vitest";
import { PROJECT_FOLDER_MISSING_EVENT } from "@/lib/api/client";
import { useProjectStore } from "@/features/projects/project-store";
import { fx } from "../../support/fixtures";

describe("a project folder that disappears while the project is open", () => {
  afterEach(() => useProjectStore.getState().clear());

  it("switches the open project to its folder-missing state", () => {
    const project = fx.project();
    useProjectStore.setState({ current: project, status: "ready", error: null });
    window.dispatchEvent(new CustomEvent(PROJECT_FOLDER_MISSING_EVENT, { detail: { projectId: project.id } }));
    const state = useProjectStore.getState();
    expect(state.status).toBe("unavailable");
    expect(state.current?.available).toBe(false);
  });

  it("ignores the event for another project", () => {
    const project = fx.project();
    useProjectStore.setState({ current: project, status: "ready", error: null });
    window.dispatchEvent(new CustomEvent(PROJECT_FOLDER_MISSING_EVENT, { detail: { projectId: "other" } }));
    expect(useProjectStore.getState().status).toBe("ready");
  });
});
