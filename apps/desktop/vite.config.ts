import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath, URL } from "node:url";

export default defineConfig({
  plugins: [tailwindcss(), react()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  worker: { format: "es" },
  // Browser preview against a local engine (see src/lib/dev-engine.ts) serves project media via /@fs.
  server: { port: 1420, strictPort: true, fs: process.env.VITE_FRAMEFLOW_DEV_ENGINE_URL ? { strict: false } : undefined },
  clearScreen: false,
});
