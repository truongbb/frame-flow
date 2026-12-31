import { beforeEach, describe, expect, it } from "vitest";
import {
  attentionPath, diffAttention, NOTIFY_ATTENTION_KEY, readNotifyEnabled, readSeen, writeSeen, type AttentionItem,
} from "@/features/jobs/attention-model";

function item(key: string, kind: AttentionItem["kind"] = "failed"): AttentionItem {
  return { project_id: "p 1", project_name: "P", source_id: "s1", title: "Clip", kind, key };
}

beforeEach(() => { localStorage.clear(); });

describe("diffAttention", () => {
  it("only seeds on the first answer", () => {
    const { fresh, next } = diffAttention(null, [item("a"), item("b")]);
    expect(fresh).toEqual([]);
    expect([...next]).toEqual(["a", "b"]);
  });

  it("reports only keys not announced before", () => {
    const { fresh, next } = diffAttention(new Set(["a"]), [item("a"), item("b")]);
    expect(fresh.map((i) => i.key)).toEqual(["b"]);
    expect([...next].sort()).toEqual(["a", "b"]);
  });

  it("forgets keys that are gone, so a new occurrence notifies again", () => {
    const first = diffAttention(new Set(["a"]), []);
    expect([...first.next]).toEqual([]);
    const again = diffAttention(first.next, [item("a")]);
    expect(again.fresh.map((i) => i.key)).toEqual(["a"]);
  });

  it("reports a repeated key once", () => {
    expect(diffAttention(new Set(), [item("a"), item("a")]).fresh).toHaveLength(1);
  });
});

describe("attentionPath", () => {
  it.each([
    ["approve", "/projects/p%201/sources/s1/editor?view=approve"],
    ["needs_review", "/projects/p%201/sources/s1?panel=ai"],
    ["ai_failed", "/projects/p%201/sources/s1?panel=ai"],
    ["failed", "/projects/p%201/sources/s1/setup"],
    ["ai_config", "/settings?section=workflow&show=ai"],
  ] as const)("%s opens %s", (kind, path) => {
    expect(attentionPath(item("k", kind))).toBe(path);
  });
});

describe("storage", () => {
  it("round-trips the announced keys and survives bad data", () => {
    writeSeen(new Set(["a", "b"]));
    expect([...readSeen()].sort()).toEqual(["a", "b"]);
    localStorage.setItem("frameflow.attentionSeen", "{not json");
    expect(readSeen().size).toBe(0);
    localStorage.setItem("frameflow.attentionSeen", JSON.stringify([1, "x"]));
    expect([...readSeen()]).toEqual(["x"]);
  });

  it("falls back when storage throws", () => {
    const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
    expect(readSeen(broken).size).toBe(0);
    expect(() => writeSeen(new Set(["a"]), broken)).not.toThrow();
    expect(readNotifyEnabled(broken)).toBe(true);
  });

  it("notifies by default and stops only when switched off", () => {
    expect(readNotifyEnabled()).toBe(true);
    localStorage.setItem(NOTIFY_ATTENTION_KEY, "off");
    expect(readNotifyEnabled()).toBe(false);
    localStorage.setItem(NOTIFY_ATTENTION_KEY, "on");
    expect(readNotifyEnabled()).toBe(true);
  });
});
