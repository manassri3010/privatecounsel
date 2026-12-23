/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The API serves the built app under /app/ (decision 024), so its client-side routes can never
// collide with API paths such as /matters.
const API = process.env.API_URL ?? "http://localhost:8080";
const apiPaths = ["/login", "/logout", "/me", "/health", "/matters", "/ask", "/admin"];

export default defineConfig({
  base: "/app/",
  plugins: [react()],
  server: {
    // In development the browser talks only to Vite, which passes API calls on: same origin, so the
    // session cookie and CSRF header work as in production. Run the API with DEV_INSECURE_COOKIES=1.
    proxy: Object.fromEntries(apiPaths.map((p) => [p, { target: API }])),
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["src/test-setup.ts"],
  },
});
