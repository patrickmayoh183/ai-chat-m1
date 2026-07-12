import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 通过 /api 代理到 FastAPI，避免跨域并方便切换后端地址
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        // M4 起，前端只跟 Spring Boot 网关(8080)对话；它再转发给 FastAPI(8000)
        target: 'http://localhost:8080',
        changeOrigin: true,
      },
    },
  },
})
