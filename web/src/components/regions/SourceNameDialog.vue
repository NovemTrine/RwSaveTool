<script setup>
/* 「来源名称」对话框 —— `askSourceName()` 的组件版。
 *
 * 一个面板干两件事：导入模组前给这份数据起名、以及给已有来源改名。
 * 旧实现就是同一个函数（`askSourceName`）传不同 opt，这里保持同构。
 *
 * 三个细节是回归脚本的定位点，不要改：
 *   · `#src-name` 输入框、`[data-preset]` 快捷标签、`#src-ok` / `#src-cancel`；
 *   · 点快捷标签要把值写进输入框并同步 `.on`（旧实现 `pickPreset`）；
 *   · 输入框里回车 = 点确定（旧实现绑了 keydown）。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRegionData } from '../../stores/regionData.js'
import { useSession } from '../../stores/session.js'

const store = useRegionData()
const session = useSession()

const inputRef = ref(null)
const d = computed(() => store.dialog || { value: '', presets: [] })

const presets = computed(() => {
  const list = (session.sourcePresets && session.sourcePresets.length)
    ? session.sourcePresets
    : ['Original', 'Downpour', 'Watcher', 'Mod']
  return [{ key: '', label: '模组原名' }].concat(list.map((p) => ({ key: p, label: p })))
})

onMounted(() => {
  nextTick(() => {
    if (inputRef.value) {
      inputRef.value.focus()
      inputRef.value.select()
    }
  })
})

function setValue(v) {
  store.dialog.value = v
  nextTick(() => { if (inputRef.value) inputRef.value.focus() })
}

function onInput(ev) {
  store.dialog.value = ev.target.value
}

function onKey(ev) {
  if (ev.key === 'Enter') {
    ev.preventDefault()
    ok()
  }
}

function ok() {
  store.confirmSourceName(store.dialog ? store.dialog.value : '')
}

function cancel() {
  store.closeSourceDialog()
}
</script>

<template>
  <div>
    <div class="format-note">
      同一个区域可能同时有原版 / Downpour / Watcher / 模组好几份地图数据，
      给这次导入起个「来源名称」，之后就能在区域页逐个点亮或熄灭。
      <br><b>留空则用模组原名</b>（推荐）：比如「Shrouded Assembly」「Stormy Coast」，一眼能认出来源。
    </div>
    <div class="sortbar" style="margin:14px 0 10px">
      <button
        v-for="p in presets" :key="p.key"
        class="src-chip" :class="{ on: (d.value || '') === p.key }"
        type="button" :data-preset="p.key" @click="setValue(p.key)"
      >{{ p.label }}</button>
    </div>
    <input
      id="src-name" ref="inputRef" class="text-input" type="text" spellcheck="false"
      placeholder="留空 = 使用模组原名（例如 Coral Caves）"
      :value="d.value || ''" @input="onInput" @keydown="onKey"
    >
    <div class="sortbar" style="margin-top:16px">
      <button class="btn primary" type="button" id="src-ok" @click="ok">{{ d.confirmText || '确定' }}</button>
      <button class="btn ghost" type="button" id="src-cancel" @click="cancel">取消</button>
    </div>
  </div>
</template>
