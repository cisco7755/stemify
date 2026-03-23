import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [
    tailwindcss(),
    react(),
  ],
  server: {
    port: 5173,
    proxy: {
      // ── Existing backend (primary job API + stem downloads) ────────────────
      '/api':    { target: 'http://localhost:8000', changeOrigin: true },
      '/health': { target: 'http://localhost:8000', changeOrigin: true },

      // ── Orchestrator REST + WebSocket (job lifecycle, WatchJob WS) ─────────
      '/orch-api': { target: 'http://localhost:8088', changeOrigin: true,
                     rewrite: (p) => p.replace(/^\/orch-api/, '') },
      '/orch-ws':  { target: 'ws://localhost:8088',  changeOrigin: true, ws: true,
                     rewrite: (p) => p.replace(/^\/orch-ws/, '') },

      // ── Exporter REST + SSE (render trigger, progress, download) ──────────
      '/render-api': { target: 'http://localhost:8087', changeOrigin: true,
                       rewrite: (p) => p.replace(/^\/render-api/, '') },

      // ── Player REST + WebSocket (manifest, chunk serve, playback sync) ─────
      '/player-api': { target: 'http://localhost:8086', changeOrigin: true,
                       rewrite: (p) => p.replace(/^\/player-api/, '') },
      '/player-ws':  { target: 'ws://localhost:8086',  changeOrigin: true, ws: true,
                       rewrite: (p) => p.replace(/^\/player-ws/, '') },
    },
  },
})
