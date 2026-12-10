import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  build: {
    // Into the service's package, which serves it and carries it in its wheel.
    outDir: "../packages/zxanner-service/zxanner_service/web",
    emptyOutDir: true,
    // Everything in files of its own: the service's content policy allows nothing inline.
    assetsInlineLimit: 0,
  },
  server: {
    proxy: { "/api": process.env.ZXANNER_API ?? "http://127.0.0.1:8420" },
  },
  test: {
    environment: "jsdom",
    globals: false,
    setupFiles: ["src/test/setup.ts"],
    include: ["src/**/*.test.*"],
  },
});
