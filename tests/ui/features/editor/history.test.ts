import { expect, it } from "vitest";
import {
  HISTORY_LIMIT,
  canRedo,
  canUndo,
  createHistory,
  record,
  redo,
  resetHistory,
  undo,
} from "@/features/editor/history";

it("undo/redo walk the stack", () => {
  let h = record(record(createHistory(0), 1), 2);
  h = undo(h);
  expect(h.present).toBe(1);
  h = redo(h);
  expect(h.present).toBe(2);
});
it("undo and redo at the ends are no-ops", () => {
  const h = createHistory(0);
  expect(undo(h)).toBe(h);
  expect(redo(h)).toBe(h);
});
it("a new edit after undo clears redo", () => {
  let h = undo(record(record(createHistory(0), 1), 2));
  h = record(h, 9);
  expect(canRedo(h)).toBe(false);
  expect(h.present).toBe(9);
});
it("coalesces typing within 1000 ms and splits after the window", () => {
  let h = createHistory("");
  h = record(h, "a", { coalesceKey: "text:s1:translated_text", now: 0 });
  h = record(h, "ab", { coalesceKey: "text:s1:translated_text", now: 900 });
  h = record(h, "abc", { coalesceKey: "text:s1:translated_text", now: 2000 });
  expect(h.past).toEqual(["", "ab"]);
});
it("does not coalesce different keys", () => {
  let h = createHistory("");
  h = record(h, "a", { coalesceKey: "text:s1:translated_text", now: 0 });
  h = record(h, "ab", { coalesceKey: "text:s1:source_text", now: 10 });
  expect(h.past).toEqual(["", "a"]);
});
it("coalesces a whole drag gesture regardless of time", () => {
  let h = createHistory(0);
  for (let i = 1; i <= 50; i++)
    h = record(h, i, { coalesceKey: "gesture:7", now: i * 5000 });
  expect(h.past).toEqual([0]);
  expect(h.present).toBe(50);
});
it("undo breaks coalescing", () => {
  let h = record(createHistory(""), "a", { coalesceKey: "k", now: 0 });
  h = record(undo(h), "b", { coalesceKey: "k", now: 10 });
  expect(h.past).toEqual([""]);
});
it("is bounded to 200 past entries", () => {
  let h = createHistory(0);
  for (let i = 1; i <= 250; i++) h = record(h, i);
  expect(h.past.length).toBe(HISTORY_LIMIT);
  expect(h.past[0]).toBe(50);
});
it("recording the present value is a no-op", () => {
  const o = { v: 1 };
  const h = createHistory(o);
  expect(record(h, o)).toBe(h);
});
it("reset drops past and future", () => {
  const h = resetHistory(5);
  expect([canUndo(h), canRedo(h)]).toEqual([false, false]);
});
