import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        // Docker-compose keeps containers on the `backend` service name;
        // local E2E runs override with VITE_PROXY_TARGET=https://localhost:8000
        // (uvicorn runs with the local TLS cert — see .agents/memory/user.md).
        // secure:false skips cert verification for the self-signed local cert.
        target: process.env.VITE_PROXY_TARGET ?? "http://backend:8000",
        changeOrigin: true,
        secure: false,
      },
      // WebSocket hub — proxied so the browser stays same-origin (wss via
      // the TLS backend is handled here with secure:false).
      "/ws": {
        target: process.env.VITE_PROXY_TARGET ?? "http://backend:8000",
        changeOrigin: true,
        secure: false,
        ws: true,
      },
    },
  },
});
