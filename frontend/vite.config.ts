import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The app calls the API at the relative path /v1/gpx. In production nginx
// forwards /v1/ to the API container; in development this proxy does the same.
// Point it elsewhere with VITE_API_PROXY_TARGET (e.g. http://api:8000).
const apiTarget = process.env.VITE_API_PROXY_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      "/v1": {
        target: apiTarget,
        changeOrigin: false
      }
    }
  }
});
