/* 应用入口。
 *
 * 顺序有讲究：先 import 全局样式，再挂 Vue —— 样式必须在首帧前就位，
 * 否则会看到一瞬间的无样式内容（旧界面把 <style> 放在 <head> 顶部是同样的道理）。
 *
 * 现在已经进入 P2：ui/dist 可以被构建产物覆盖了，旧界面已快照到 ui/_legacy/。
 * 若要对比旧界面：RW_UI_DIR=ui/_legacy python main.py
 */

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import './styles/app.css'
import App from './App.vue'
import { useSession } from './stores/session.js'
import { useConfig } from './stores/config.js'
import { installRwTest } from './compat/rwTest.js'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.mount('#app')

/* 回归钩子必须在挂载之后装：它读的是 store，而 store 的初始化在 App 的 onMounted 里。
   装上之后 `window.__rwTest` 立即可用（但 ready() 要等存档解析完才返回 true），
   与旧界面一致 —— 脚本先轮询 ready，再取值。

   注意显式把 pinia 传进去：在组件外调用 useStore() 依赖"当前活跃 pinia"，
   而那个全局引用在 install 之后就不可靠了（多实例时尤其）。 */
installRwTest(useSession(pinia), useConfig(pinia))
