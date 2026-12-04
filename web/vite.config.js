import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

/* 产物直接写进 ui/dist：core/uiload.py 以该目录为静态根，路径不进代码。
   P2 起可以正常构建 —— 旧界面已快照到 ui/_legacy/，用 RW_UI_DIR 切回去对拍。 */
export default defineConfig({
  plugins: [vue()],
  base: './',                       // 产物用相对路径，便于 --browser / file 场景排查
  server: {
    /* 分数表 data/creature_score.json 在仓库根，不在 web/ 下。
       dev server 默认只允许 root 内的文件，这里放开一层。 */
    fs: { allow: ['..'] }
  },
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) }
  },
  build: {
    outDir: '../ui/dist',
    emptyOutDir: true,              // 每次构建清干净，避免上一版残留的 hash 文件堆积
    target: 'chrome105',            // WebView2 下限
    sourcemap: false,               // 本机回环，不需要 sourcemap，且会泄漏源码结构
    // 不写 hash：产物提交进 git，带 hash 会让每次构建产生“删一个加一个”的噪声 diff；
    // 回环服务没有长缓存收益，稳定文件名更划算。
    rollupOptions: {
      output: {
        entryFileNames: 'assets/app.js',
        chunkFileNames: 'assets/[name].js',
        assetFileNames: 'assets/[name][extname]'
      }
    }
  }
})
