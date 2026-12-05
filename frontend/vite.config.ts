import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const apiPort = process.env.BACKTEST_DEV_API_PORT ?? "8000";
const apiProxy = { "/api": `http://127.0.0.1:${apiPort}` };
const publicUrl = process.env.BACKTEST_DEV_PUBLIC_URL;

export default defineConfig({
  plugins: [react()],
  test: {
    include: ["tests/unit/**/*.test.ts"],
  },
  server: {
    allowedHosts: publicUrl ? [new URL(publicUrl).hostname] : [],
    proxy: apiProxy,
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    proxy: apiProxy,
  },
});
