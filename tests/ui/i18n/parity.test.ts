import { expect, it } from "vitest";
import { vi } from "@/i18n/vi";
import { en } from "@/i18n/en";

type Node = string | { [k: string]: Node };
function leaves(node: Node, prefix = ""): [string, string][] {
  if (typeof node === "string") return [[prefix, node]];
  return Object.entries(node).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k));
}
const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

it("vi and en have identical key sets", () => {
  expect(leaves(en as Node).map(([k]) => k).sort()).toEqual(leaves(vi as Node).map(([k]) => k).sort());
});
it("no message is empty", () => {
  for (const [key, value] of [...leaves(vi as Node), ...leaves(en as Node)]) expect(value.trim(), key).not.toBe("");
});
it("both locales use the same {placeholders} per key", () => {
  const enMap = new Map(leaves(en as Node));
  for (const [key, value] of leaves(vi as Node)) expect(placeholders(enMap.get(key)!), key).toEqual(placeholders(value));
});
