// Every user-visible string goes through the catalogues.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { vi } from "@/i18n/vi";
import { ALLOWED_VIETNAMESE, PROPER_NOUNS, PROTOCOL_LITERALS } from "./allowlist";
import { SRC, findHardcodedUiStrings, findVietnamese, messageKeys, sourceFiles } from "./scan";

const keys = messageKeys(vi);
const isAllowed = (s: string) => keys.has(s) || PROPER_NOUNS.has(s.trim()) || ALLOWED_VIETNAMESE.some((a) => a.literal === s);
const files = sourceFiles(SRC, { exclude: [/^i18n\//, /^lib\/api\//] });

it("has no hard-coded user-visible strings", () => {
  expect(files.flatMap(({ file, code }) => findHardcodedUiStrings(file, code, (literal) =>
    isAllowed(literal) || PROTOCOL_LITERALS.some((entry) => entry.file === file && entry.literal === literal),
  ))).toEqual([]);
});

it("has no Vietnamese outside i18n/vi.ts", () => {
  const found = files.flatMap(({ file, code }) => findVietnamese(file, code))
    .filter((f) => !ALLOWED_VIETNAMESE.some((a) => a.file === f.file && f.text.includes(a.literal)));
  expect(found).toEqual([]);
});

it("no file is exempt from the JSX-literal lint rule", () => {
  expect(readFileSync(resolve(process.cwd(), "eslint.config.js"), "utf8")).toMatch(/export const LEGACY_UNTRANSLATED = \[\s*\];/);
});
