<script setup>
/* 应用外壳 —— 对应旧界面 body 下那层 <div class="app"> 与四个阶段区块。
 *
 * 阶段互斥由 store.staged 驱动（drop / loading / result / error），
 * 与旧界面的 hidden 切换一一对应。注意所有容器 id 与类名逐字保留：
 * 22 个回归脚本直接 querySelector 它们（C4 硬约束）。
 */
import { onMounted, onBeforeUnmount } from 'vue'
import { useSession, TABS } from './stores/session.js'
import { useConfig } from './stores/config.js'
import { useUi } from './stores/ui.js'

import AppHeader from './components/shell/AppHeader.vue'
import AppToolbar from './components/shell/AppToolbar.vue'
import DropZone from './components/shell/DropZone.vue'
import LoadingCard from './components/shell/LoadingCard.vue'
import ErrorCard from './components/shell/ErrorCard.vue'
import ResultPanel from './components/shell/ResultPanel.vue'
import ThemeFab from './components/shell/ThemeFab.vue'
import ExportTip from './components/shell/ExportTip.vue'
import ModalHost from './components/ui/ModalHost.vue'
import RoomCard from './components/room/RoomCard.vue'

const session = useSession()
const config = useConfig()
const ui = useUi()

/* 快捷键：1–4 切标签、Ctrl/Cmd+O 打开 —— 与旧实现一致。
   导入 / 区域数据 / 译名 / 导出 依赖 P5 的模态，接上时再补对应分支。 */
function onKeydown(e) {
  const tag = (e.target && e.target.tagName || '').toLowerCase()
  const typing = tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable)
  if (!e.ctrlKey && !e.metaKey) {
    if (typing || !session.result) return
    if (e.key >= '1' && e.key <= String(TABS.length)) {
      const idx = parseInt(e.key, 10) - 1
      if (TABS[idx]) {
        e.preventDefault()
        session.setTab(TABS[idx][0])
      }
    }
    return
  }
  if (e.key === 'o' || e.key === 'O') {
    e.preventDefault()
    session.pickSave()
  }
}

onMounted(() => {
  config.applyDom()
  session.init()
  document.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="app">
    <AppHeader />
    <AppToolbar />

    <DropZone v-if="session.staged === 'drop'" />
    <LoadingCard v-else-if="session.staged === 'loading'" />
    <ErrorCard v-else-if="session.staged === 'error'" />
    <ResultPanel v-else-if="session.staged === 'result'" />

    <!-- 全局浮层：tip / toast / 导出提示（P3–P5 逐步接上内容） -->
    <div id="tip" role="tooltip"></div>
    <div id="toast" role="status" aria-live="polite" :class="{ on: !!ui.toast }">{{ ui.toast }}</div>
    <ExportTip />

    <ModalHost />

    <!-- 房间卡是**独立**浮层，不进 #modal：旧界面也是两个并列的 .modal。
         点房间号时地图要留在下面（关掉卡片地图还在原位），塞进 #modal 就做不到。 -->
    <RoomCard />

    <ThemeFab />
  </div>
</template>
