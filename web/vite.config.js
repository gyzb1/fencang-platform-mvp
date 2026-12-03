import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发：npm run dev（5173），接口代理到本机服务 8100；构建产物 dist/ 由 FastAPI 直接提供
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8100" } },
});
