import { describe, expect, it } from "vitest";
import { createRecapStore } from "@/features/recap/recap-store";
import { createMockApi } from "../../support/mock-api";

describe("recap release vertical slice", () => {
  it("loads a project, observes assembly completion, and exposes the final artifact", async () => {
    const api = createMockApi()
      .on("GET", "/projects/p1/recap/r1", {
        id: "r1", project_id: "p1", name: "Release gate", language: "vi", status: "draft", revision: 1,
      })
      .on("GET", "/projects/p1/recap/r1/items", [
        { id: "i1", recap_project_id: "r1", ordinal: 1, status: "rendered", revision: 1 },
      ])
      .on("GET", "/projects/p1/recap/r1/timeline", {
        recap_project_id: "r1", version: 1, item_order: ["i1"], status: "pending",
      })
      .on("GET", "/projects/p1/recap/r1/jobs", [])
      .on("GET", "/projects/p1/recap/r1/jobs/j-final", {
        id: "j-final", project_id: "p1", recap_project_id: "r1", item_id: null,
        stage: "assemble", input_revision: 1, status: "completed", checkpoint_artifact_id: "a-final",
      });
    const store = createRecapStore("p1", "r1");
    await store.getState().load(api);
    store.getState().watchJob(api, "__project__", {
      id: "j-final", project_id: "p1", recap_project_id: "r1", item_id: null,
      stage: "assemble", input_revision: 1, status: "running",
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(store.getState().items[0]?.status).toBe("rendered");
    expect(store.getState().finalArtifactId).toBe("a-final");
    expect(store.getState().itemState.__project__?.progress).toBe(100);
  });
});
