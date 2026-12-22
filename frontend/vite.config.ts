import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

const backend = process.env.BACKEND_URL ?? 'http://localhost:8000';

export default defineConfig({
  plugins: [react()],
  worker: { format: 'es' },
  server: {
    port: 5173,
    proxy: { '/api': backend, '/ws': { target: backend, ws: true } },
  },
  preview: {
    port: 4173,
    proxy: { '/api': backend, '/ws': { target: backend, ws: true } },
  },
  test: { include: ['tests/**/*.test.ts'] },
});
