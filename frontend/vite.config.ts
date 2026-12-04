import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

// Dev server proxy. The native runtime (scripts/dev.py) starts FastAPI on a free
// loopback port and passes it as DEV_BACKEND_URL; plain `npm run dev` uses :8000.
// In Docker, nginx proxies /api and /supplier instead.
const backend = process.env.DEV_BACKEND_URL || process.env.VITE_BACKEND_URL || 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/api': backend,
      '/supplier': backend,
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
});
