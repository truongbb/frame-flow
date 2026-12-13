import { mkdir, copyFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
const root = dirname(fileURLToPath(import.meta.url));
const src = join(root, "../node_modules/jassub/dist");
const out = join(root, "../public/jassub");
await mkdir(out, { recursive: true });
for (const [from, to] of [
  ["worker/worker.js", "jassub-worker.js"],
  ["wasm/jassub-worker.wasm", "jassub-worker.wasm"],
  ["wasm/jassub-worker-modern.wasm", "jassub-worker-modern.wasm"],
]) {
  await copyFile(join(src, from), join(out, to));
}
