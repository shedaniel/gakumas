import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const gateway = process.env.GK_GATEWAY ?? "http://127.0.0.1:7000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "./src") } },
  server: {
    host: "0.0.0.0",
    proxy: {
      "/ws": { target: gateway.replace(/^http/, "ws"), ws: true },
      "/api": gateway,
      "/zukan": gateway,
      "/status": gateway,
    },
  },
});
