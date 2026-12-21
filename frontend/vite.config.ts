import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    // Let the proxy deny OPTIONS too, instead of Vite answering it with 204.
    cors: { preflightContinue: true },
    proxy: {
      '/api': {
        target: 'http://localhost:8081',
        changeOrigin: true,
      },
      '/cctv': {
        target: 'http://127.0.0.1:8010',
        changeOrigin: true,
        bypass(req) {
          const snapshot = /^\/cctv\/cameras\/(?!\.{1,2}\/)[^/?#%\\\s]+\/snapshot\.jpg(?:\?.*)?$/
          if (req.method !== 'GET' || !snapshot.test(req.url ?? '')) return false
        },
        rewrite: (path) => path.slice('/cctv'.length),
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: false,
  },
})
