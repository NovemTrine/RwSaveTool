<script setup>
/* 「打开模组文件夹」浮层（V1.3.3 W-02）。
 *
 * 为什么是清单而不是一个目录：一个区域常被多个来源同时改写（官方本体 + Downpour +
 * Watcher + 若干工坊模组），只回第一个命中的目录，用户点开看到的往往不是他要找的。
 * 实测 119 个区域里 52 个是多来源，CC 一个区就有 8 层。
 *
 * 路径只显示末两段：工坊模组前半段人人相同（…\steamapps\workshop\content\312520\），
 * 从左边截断等于把唯一能区分它们的数字截掉了；完整路径留在 title 里。
 */
import { ref } from 'vue'
import { useUi } from '../../stores/ui.js'
import { openModDir } from '../../api/regmap.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  code: { type: String, default: '' }
})
const emit = defineEmits(['close'])

const ui = useUi()
const items = ref([])

function shortPath(p) {
  const raw = String(p || '')
  if (!raw) return '这台机器上没有这个目录'
  const parts = raw.split(/[\\/]+/).filter((s) => s)
  if (parts.length <= 2) return raw
  return '…\\' + parts.slice(-2).join('\\')
}

function subOf(it) {
  return it.rooms
    ? ('贡献 ' + it.rooms + ' 间房' + (it.multi ? '（' + it.layers.length + ' 层叠加）' : ''))
    : '兜底目录（没有层来源时用）'
}

async function openRow(it, ev) {
  if (!it.exists) return
  const btn = ev && ev.currentTarget
  if (btn) btn.disabled = true
  try {
    const res = await openModDir(props.code, it.key)
    if (!res || !res.ok) {
      ui.showToast((res && res.error) || '打开目录失败')
      return
    }
    emit('close')
    ui.showToast('已打开 ' + (res.label || '模组') + ' 目录')
  } catch (err) {
    ui.showToast('打开目录失败')
  } finally {
    if (btn) btn.disabled = false
  }
}

/* 回归专用：把后端清单直接灌进浮层（不点按钮，免得弹资源管理器） */
function fill(list) {
  items.value = Array.isArray(list) ? list : []
}

defineExpose({ fill })
</script>

<template>
  <div class="geo-pal-pop geo-mod-pop" id="geo-mod-pop" :hidden="!open" @click.stop>
    <div class="geo-pal-head">
      <span>这张图来自哪些模组</span>
      <button class="btn ghost" id="geo-mod-close" type="button" @click="emit('close')">关闭</button>
    </div>
    <div id="geo-mod-list">
      <button
        v-for="it in items"
        :key="it.key"
        class="gm-row"
        type="button"
        :data-modkey="it.key || ''"
        :disabled="!it.exists"
        @click="openRow(it, $event)"
      >
        <span class="gm-top">
          <span class="gm-name" :title="it.label || ''">{{ it.label || '（未知来源）' }}</span>
          <span class="gm-tag" :class="{ major: it.major }">{{ it.tag || '' }}</span>
        </span>
        <span class="gm-sub">{{ subOf(it) }}</span>
        <span class="gm-path" :title="it.path || ''">{{ shortPath(it.path) }}</span>
      </button>
    </div>
    <div class="geo-pal-note" id="geo-mod-note"></div>
  </div>
</template>
