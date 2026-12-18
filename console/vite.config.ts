/// <reference types="vitest" />
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Local development: the console calls the control plane on :8080. Deployed, the control plane serves the console.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3100,
    proxy: { '/api': 'http://localhost:8080', '/console': 'http://localhost:8080' },
  },
  test: { environment: 'jsdom' },
});
