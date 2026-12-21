import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import mockApi from './mock-api.js'

// Dev: `npm run dev` proxies /api to the Python backend. Prod: tools/server.py serves dist/.
// MOCK_API=1 serves fake /api/agents and /api/skills so the views can be built before the backend has them.
export default defineConfig({
  plugins: [react(), ...(process.env.MOCK_API ? [mockApi()] : [])],
  server: { proxy: { '/api': 'http://127.0.0.1:8765' } },
  build: { outDir: 'dist', sourcemap: false },
})
