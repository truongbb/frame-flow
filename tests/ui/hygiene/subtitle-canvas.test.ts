import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";

// patches/jassub@*.patch: a "desynchronized" canvas can be shown as an opaque black layer over the video in WebView2.
// A jassub update that drops the patch must fail here, not on a Windows machine.
it("the installed subtitle renderer never asks for a desynchronized canvas", () => {
  const dir = resolve(process.cwd(), "node_modules/jassub/dist");
  const files = readdirSync(dir, { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".js"));
  expect(files.length).toBeGreaterThan(0);
  expect(files.filter((f) => /desynchronized:\s*(true|!0)/.test(readFileSync(resolve(dir, f), "utf8")))).toEqual([]);
});
