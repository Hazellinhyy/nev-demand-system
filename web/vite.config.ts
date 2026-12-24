import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  base: '/web/',
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': 'http://127.0.0.1:8000', '/legacy': 'http://127.0.0.1:8000', '/static': 'http://127.0.0.1:8000' },
  },
})
