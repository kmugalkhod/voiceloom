import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      input: 'index.html',
    },
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:7860',
    },
  },
  test: {
    environment: 'jsdom',
    globals: false,
    setupFiles: ['./src/test/setup.ts'],
    // Let tests read app.css as text (`?raw`) to check rules jsdom can't lay out.
    css: { include: [/app\.css/] },
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
