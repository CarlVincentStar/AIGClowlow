import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发时把 /api 代理到后端 FastAPI（默认 8000 端口）。
// 前端默认走内置 Mock，无需后端即可运行；把 .env 中 VITE_USE_MOCK 设为 false 即走真实后端。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_API_TARGET || "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
