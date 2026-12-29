import { describe, expect, it } from "vitest";
import { createRecapStore } from "@/features/recap/recap-store";
import { createMockApi } from "../../support/mock-api";

describe("recap store", () => {
  it("keeps recap state isolated and reorders items", async () => {
    const api = createMockApi()
      .on("GET", "/projects/p1/recap/r1", { id: "r1", project_id: "p1", name: "Recap", language: "vi", status: "draft", revision: 1 })
      .on("GET", "/projects/p1/recap/r1/items", [
        { id: "i1", recap_project_id: "r1", ordinal: 1, status: "queued", revision: 1 },
        { id: "i2", recap_project_id: "r1", ordinal: 2, status: "queued", revision: 1 },
      ]);
    const store = createRecapStore("p1", "r1");
    await store.getState().load(api);
    store.getState().reorder(0, 1);
    store.getState().setMix("i2", { ducking: false });
    expect(store.getState().items.map((item) => item.id)).toEqual(["i2", "i1"]);
    expect(store.getState().mix.i2?.ducking).toBe(false);
  });
});

it("polls a recap job and publishes completed artifact state", async () => {
  const api = createMockApi()
    .on("GET", "/projects/p1/recap/r1/jobs/j1", { id: "j1", project_id: "p1", recap_project_id: "r1", item_id: null, stage: "assemble", input_revision: 1, status: "completed", checkpoint_artifact_id: "artifact-1" });
  const store = createRecapStore("p1", "r1");
  store.getState().setItemState("__project__", { progress: 15, job: { id: "j1", project_id: "p1", recap_project_id: "r1", stage: "assemble", input_revision: 1, status: "running" } });
  store.getState().watchJob(api, "__project__", store.getState().itemState.__project__!.job!);
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(store.getState().finalArtifactId).toBe("artifact-1");
  expect(store.getState().itemState.__project__?.progress).toBe(100);
});

it("keeps only the newest job per item when reopening", async () => {
  const api = createMockApi()
    .on("GET", "/projects/p1/recap/r1", { id: "r1", project_id: "p1", name: "Recap", language: "vi", status: "draft", revision: 1 })
    .on("GET", "/projects/p1/recap/r1/items", [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "narrated", revision: 1 }])
    .on("GET", "/projects/p1/recap/r1/timeline", null)
    .on("GET", "/projects/p1/recap/r1/jobs", [
      { id: "new", item_id: "i1", stage: "narration", status: "running", project_id: "p1", recap_project_id: "r1", input_revision: 1 },
      { id: "old", item_id: "i1", stage: "understand", status: "completed", project_id: "p1", recap_project_id: "r1", input_revision: 1 },
    ]);
  const store = createRecapStore("p1", "r1");
  await store.getState().load(api);
  expect(store.getState().itemState.i1?.job?.id).toBe("new");
});


it("keeps hydrated narration while exposing the newest running job", async () => {
  const api = createMockApi()
    .on("GET", "/projects/p1/recap/r1", { id: "r1", project_id: "p1", name: "Recap", language: "vi", status: "draft", revision: 1 })
    .on("GET", "/projects/p1/recap/r1/items", [{ id: "i1", recap_project_id: "r1", ordinal: 1, status: "narrated", revision: 1 }])
    .on("GET", "/projects/p1/recap/r1/timeline", null)
    .on("GET", "/projects/p1/recap/r1/jobs", [{ id: "new", item_id: "i1", stage: "narration", status: "running", project_id: "p1", recap_project_id: "r1", input_revision: 1 }])
    .on("GET", "/projects/p1/recap/r1/items/i1/script", { id: "s1", recap_item_id: "i1", version: 1, language: "vi", style: "recap", text: "Xin chào", scene_segments: [], status: "approved" })
    .on("GET", "/projects/p1/recap/r1/items/i1/mix", { original_volume: 1, narration_volume: 1, original_muted: false, ducking: true })
    .on("GET", "/projects/p1/recap/r1/items/i1/narration", { id: "n1", recap_item_id: "i1", script_id: "s1", voice_id: "v1", status: "ready" });
  const store = createRecapStore("p1", "r1");
  await store.getState().load(api);
  expect(store.getState().scripts.i1?.id).toBe("s1");
  expect(store.getState().itemState.i1?.narration?.id).toBe("n1");
  expect(store.getState().itemState.i1?.job?.id).toBe("new");
  expect(store.getState().itemState.i1?.progress).toBe(50);
});
