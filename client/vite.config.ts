import path from 'node:path';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
  // nginx.conf caches /static forever (hashed names) and always revalidates the rest.
  build: { outDir: 'build', assetsDir: 'static' },
  server: {
    port: 5173,
    // Same path as in production, so the client needs no base URL and no CORS.
    proxy: { '/api': { target: 'http://localhost:4000', rewrite: (p) => p.replace(/^\/api/, '') } },
  },
  test: { environment: 'jsdom', setupFiles: './src/test-setup.ts', globals: true },
});
