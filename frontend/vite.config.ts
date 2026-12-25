// Vite config: dev server on 5173, /api proxy to 8000, bundled Help pages.
import { defineConfig } from 'vite'
import { bundledHelp } from './vite.help.ts'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [bundledHelp(), react(), tailwindcss()],
  server: {
    port: 5173,
    strictPort: true,
    // Serve the app and proxy the API through one origin, so dev matches the
    // single-origin way the built app is served in production.
    proxy: {
      // This computer's camera for devices on the network (src/hubCamera.ts).
      // Only this one picture is forwarded: MICE trusts calls from this computer.
      "^/mice-cam\.jpg$": {
        target: process.env.MICE_HUB || "http://127.0.0.1:8642",
        changeOrigin: true,
        rewrite: () => "/api/dev/cam.jpg?dev=pc%3A",
      },
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
})
