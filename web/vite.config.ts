import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    // Fail loudly if 5173 is taken, rather than quietly serving on another port.
    port: 5173,
    strictPort: true,
    // The FastAPI dev server (`make run-api`) serves everything under /api.
    proxy: { '/api': process.env.API_URL ?? 'http://127.0.0.1:8000' },
  },
})
