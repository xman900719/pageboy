import { resolve } from 'node:path'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'


const apiTarget = process.env.API_PROXY_TARGET ?? 'http://localhost:8000'

export default defineConfig(() => ({
  plugins: [vue()],
  server: { proxy: { '/api': apiTarget, '/health': apiTarget } },
  build: {
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        admin: resolve(__dirname, 'admin.html'),
      },
    },
  },
}))
