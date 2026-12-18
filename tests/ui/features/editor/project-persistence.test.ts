import { describe, expect, it, vi } from "vitest";
import { createEditorPersistence } from "@/features/editor/project-persistence";
import { draftFromState } from "@/features/editor/model";
import { createMockApi } from "../../support/mock-api";
import { fixtureEditorState } from "./fixtures";

describe("editor draft storage", () => {
  it("does not crash route cleanup when local draft storage is full", () => {
    const storage = { getItem: vi.fn(() => null), setItem: vi.fn(() => { throw new DOMException("Full", "QuotaExceededError"); }), removeItem: vi.fn(), clear: vi.fn(), key: vi.fn(), length: 0 } as Storage;
    const persistence = createEditorPersistence(createMockApi(), "p1", "s1", storage);
    expect(() => persistence.stash(draftFromState(fixtureEditorState()))).not.toThrow();
  });
});
