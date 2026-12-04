<script setup>
/* 拖放区 + 存档槽位。
 *
 * 两个必须保留的行为：
 *   1. `#slot-list .slot` 是 19 个回归脚本打开存档的唯一入口（baseline.py 也点它），
 *      所以按钮结构、data-slot 属性、冒泡拦截都不能变。
 *   2. 点槽位要 stopPropagation —— 否则会顺带触发外层"选择文件"对话框。
 */
import { onMounted, ref } from 'vue'
import { useSession } from '../../stores/session.js'
import { formatBytes } from '../../stores/session.js'

const session = useSession()
const fileInput = ref(null)
const dragDepth = ref(0)

onMounted(() => {
  session.refreshSlots()
})

function onDrop(e) {
  dragDepth.value = 0
  const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]
  if (file) session.openFile(file)
}

function onPick(e) {
  const file = e.target.files && e.target.files[0]
  if (file) session.openFile(file)
  /* 清空 value，让同一个文件能再次触发 change */
  if (fileInput.value) fileInput.value.value = ''
}

function onSlotClick(ev, slot) {
  ev.stopPropagation()
  session.openByPath(slot.path)
}
</script>

<template>
  <section
    id="drop"
    class="drop"
    :class="{ dragging: dragDepth > 0 }"
    tabindex="0"
    role="button"
    aria-label="拖入或选择存档文件"
    @click="fileInput && fileInput.click()"
    @keydown.enter.prevent="fileInput && fileInput.click()"
    @keydown.space.prevent="fileInput && fileInput.click()"
    @dragenter.prevent="dragDepth++"
    @dragover.prevent
    @dragleave.prevent="dragDepth = Math.max(0, dragDepth - 1)"
    @drop.prevent="onDrop"
  >
    <div class="drop-icon" aria-hidden="true">
      <svg viewBox="0 0 64 64" fill="none">
        <path d="M32 44V16m0 0-10 10m10-10 10 10"
              stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
        <path d="M14 40v6a6 6 0 0 0 6 6h24a6 6 0 0 0 6-6v-6"
              stroke="currentColor" stroke-width="2.2" stroke-linecap="round" />
      </svg>
    </div>
    <div class="drop-title">把存档文件拖到这里</div>
    <div class="drop-hint">或点击选择文件 · 支持 <code>sav</code> / <code>sav2</code> / <code>sav3</code></div>
    <div class="drop-sub">
      {{ session.defaultSaveDir ? '存档目录：' + session.defaultSaveDir : '文件只在你的电脑本地解析，不会上传到任何服务器' }}
    </div>
    <div class="cta">选择存档文件</div>

    <div id="slot-list" class="slot-list" :hidden="!session.slots.length">
      <button
        v-for="s in session.slots"
        :key="s.path"
        class="slot"
        type="button"
        :data-slot="s.path"
        @click="onSlotClick($event, s)"
      >
        <b>{{ s.name }}</b><span>{{ formatBytes(s.size) }} · {{ s.mtimeText }}</span>
      </button>
    </div>

    <input id="file" ref="fileInput" type="file" hidden
           accept=".sav,.txt,application/octet-stream,text/plain" @change="onPick">
  </section>
</template>
