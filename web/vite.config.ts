import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev: npm run dev talks to the Python server on 8799; build: web/dist, served by app/server.py
const api = "http://127.0.0.1:8799";
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(
      ["/api", "/loops", "/edit", "/clear", "/clearall", "/undo", "/redo", "/forget"].map((p) => [p, api]),
    ),
  },
});
