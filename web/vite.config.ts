import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    host: true,
    port: 5173,
    watch: {
      usePolling: true,
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    // Page-level tests render the whole app and wait on several mock API calls, each with the mock's deliberate
    // 300 ms delay. They take 3 to 5 s on a busy machine, at Vitest's 5 s default, so a slow run fails on time
    // rather than on an assertion. 15 s keeps a genuinely hung test failing quickly.
    testTimeout: 15_000,
  },
});
