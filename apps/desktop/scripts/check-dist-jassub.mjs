// Fails the build unless each JASSUB wasm ships exactly once in dist.
// Usage: node scripts/check-dist-jassub.mjs [--dist <dir>] [--wasm <dir>]
// Defaults (dist, node_modules/jassub/dist/wasm) are relative to apps/desktop.
// A dist file counts as a copy when its SHA-256 matches a source wasm,
// whatever its (hashed) name.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const pkg = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const args = process.argv.slice(2);
function flag(name, fallback) {
  const i = args.indexOf(name);
  if (i === -1) return { shown: fallback, path: join(pkg, fallback) };
  const value = args[i + 1];
  if (!value || value.startsWith("--")) {
    console.error(`${name} needs a directory`);
    process.exit(2);
  }
  return { shown: value, path: resolve(value) };
}
const dist = flag("--dist", "dist");
const wasm = flag("--wasm", "node_modules/jassub/dist/wasm");

const sha256 = (path) => createHash("sha256").update(readFileSync(path)).digest("hex");

const sources = readdirSync(wasm.path)
  .filter((name) => name.endsWith(".wasm"))
  .map((name) => {
    const path = join(wasm.path, name);
    return { name, size: statSync(path).size, hash: sha256(path), found: [] };
  });
if (sources.length === 0) {
  console.error(`No .wasm files in ${wasm.shown}`);
  process.exit(1);
}
const sizes = new Set(sources.map((s) => s.size));

function walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) walk(path);
    else if (entry.isFile() && sizes.has(statSync(path).size)) {
      const hash = sha256(path);
      for (const s of sources) if (s.hash === hash) s.found.push(path);
    }
  }
}
walk(dist.path);

const bad = sources.filter((s) => s.found.length !== 1);
for (const s of bad) console.error(`${s.name} found ${s.found.length} times in ${dist.shown}: ${s.found.join(" ")}`);
if (bad.length > 0) process.exitCode = 1;
else console.log(`JASSUB wasm: each file appears once in ${dist.shown}`);
