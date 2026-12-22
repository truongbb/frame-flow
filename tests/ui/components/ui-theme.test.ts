import { readFileSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";

const dir = resolve(process.cwd(), "src/components/ui");
const STOCK = /\b(?:bg|text|border|ring|fill|stroke|outline|from|to)-(?:primary|secondary|destructive|background|foreground|popover|card|input|ring|muted-foreground|accent-foreground|primary-foreground|secondary-foreground|sidebar[\w-]*|chart-\d)\b|\bbg-accent(?![\w-])/;
it.each(readdirSync(dir))("%s uses direction-A tokens only and marks its parts with data-slot", (file) => {
  const src = readFileSync(resolve(dir, file), "utf8");
  expect(src).not.toMatch(STOCK);
  expect(src).toMatch(/data-slot=/);
  expect(src).not.toMatch(/\bz-50\b/);
});
