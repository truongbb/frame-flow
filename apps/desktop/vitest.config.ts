import { defineConfig } from "vitest/config";
import { fileURLToPath, URL } from "node:url";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
    // Test files live outside the package (tests/ui); resolve app dependencies from the package.
    dedupe: ["react", "react-dom", "react-router", "zustand", "tailwindcss", "eslint", "typescript-eslint", "@tauri-apps/plugin-dialog"],
  },
  test: { environment: "jsdom", include: ["../../tests/ui/**/*.test.{ts,tsx}"], restoreMocks: true, setupFiles: ["../../tests/ui/setup.ts"] },
});
