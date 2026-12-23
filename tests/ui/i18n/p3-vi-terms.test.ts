import { expect, it } from "vitest";
import { translateIn } from "@/i18n";
import { vi } from "@/i18n/vi";

type Node = string | { [k: string]: Node };
function leaves(node: Node, prefix = ""): [string, string][] {
  if (typeof node === "string") return [[prefix, node]];
  return Object.entries(node).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k));
}
const p3Leaves = leaves(vi as Node).filter(([k]) => /^(library|presets|settings|diagnostics|batch|projects)\./.test(k));

it("uses the app's Vietnamese terms on P3 screens", () => {
  expect(translateIn("vi", "library.table.done")).toBe("Hoàn tất");
  expect(translateIn("vi", "presets.options.autoRun.preview_rendered")).toBe("Xuất bản xem thử");
  // Render is "Xuất"; "kết xuất" is not the app's term.
  expect(p3Leaves.filter(([, v]) => /kết xuất/i.test(v))).toEqual([]);
  // Reinstall is "Cài lại", not "Cài đặt lại".
  expect(p3Leaves.filter(([, v]) => /Cài đặt lại/.test(v))).toEqual([]);
  // One term for an unverified backend wherever it is shown.
  expect(translateIn("vi", "settings.about.availability.unverified")).toBe(translateIn("vi", "diagnostics.probe.unverified"));
  expect(translateIn("vi", "diagnostics.probe.unverified")).toBe("Chưa xác minh");
});
