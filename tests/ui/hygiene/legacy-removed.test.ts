// The files the redesign replaced stay gone.
import { existsSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { SRC, sourceFiles } from "./scan";

const TESTS = resolve(process.cwd(), "../../tests/ui");
const FILES = [...sourceFiles(SRC), ...sourceFiles(TESTS).map((f) => ({ ...f, file: `tests/ui/${f.file}` }))];

/** Files that import a module whose specifier matches `spec`. A relative import is resolved, so `./Icon` in `lib/ui` reads `lib/ui/Icon`. */
function importers(spec: RegExp): string[] {
  return FILES.filter(({ file, code }) =>
    [...code.matchAll(/\b(?:from|import)\s*\(?\s*["']([^"']+)["']/g)].some(([, name]) => {
      const path = name.startsWith(".") ? resolve("/", file, "..", name) : name.replace(/^@\//, "/");
      return spec.test(path);
    })).map(({ file }) => file);
}

it("lib/format.ts is gone and nothing imports it", () => {
  expect(existsSync(resolve(SRC, "lib/format.ts"))).toBe(false);
  expect(importers(/(^|\/)lib\/format$/)).toEqual([]);
});

const SUPERSEDED = ["Icon.tsx", "Modal.tsx", "ConfirmDialog.tsx", "Tooltip.tsx", "FieldErrors.tsx"];
it.each(SUPERSEDED)("lib/ui/%s is gone", (f) => expect(existsSync(resolve(SRC, "lib/ui", f))).toBe(false));

it("every lib/ui module is imported from outside lib/ui", () => {
  const orphans = readdirSync(resolve(SRC, "lib/ui")).filter((f) => {
    const name = f.replace(/\.tsx?$/, "");
    return importers(new RegExp(`lib/ui/${name}$`)).filter((p) => !p.startsWith("lib/ui/") && !p.startsWith("tests/")).length === 0;
  });
  expect(orphans).toEqual([]);
});

it("features take icons from the Icons map only", () => {
  const direct = sourceFiles(SRC).filter(({ file, code }) =>
    /(from\s+|import\s*\(\s*)["']lucide-react["']/.test(code) && !file.startsWith("components/ui/") && file !== "components/app/icons.ts");
  expect(direct.map((f) => f.file)).toEqual([]);
});
