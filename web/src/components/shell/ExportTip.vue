<script setup>
/* 导出成功后的浮卡。id / class 与旧界面逐字一致（`#export-tip` / `.et-*` / `[data-et]`），
 * 回归脚本按这些选择器找按钮。
 *
 * 为什么内容用 `v-html` + 一个 **flush:'sync' 的 watcher** 双写：
 *   `check_export.py` 在同一次 `evaluate_js` 里「调 `__rwTest.exportTip(...)` → 立刻读
 *   `#export-tip` 的 class 与 textContent」。Vue 的普通 patch 排在微任务里，同步读只能
 *   拿到上一帧的空壳（旧实现是 innerHTML 同步重绘，所以没这个问题）。
 *   sync watcher 在状态一变的瞬间就把同样的 HTML 写进去；随后 Vue 用同一份内容再写一次，
 *   两者完全一致 —— 这是 `#rp-modal` 那条结论的延续。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useExportTip } from '../../stores/exportTip.js'

const tip = useExportTip()
const root = ref(null)

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const html = computed(() => {
  const sub = [tip.size, tip.extra].filter(Boolean).join(' · ')
  return '<div class="et-head">' + esc(tip.label + ' · ' + tip.name) + '</div>' +
    '<div class="et-sub">' + esc(sub) + ' · 保存在：</div>' +
    '<div class="et-path">' + esc(tip.path) + '</div>' +
    '<div class="et-row">' +
    '<button class="btn ghost" type="button" data-et="open">打开所在文件夹</button>' +
    '<button class="btn ghost" type="button" data-et="close">知道了</button>' +
    '</div>'
})

function flushNow() {
  const el = root.value
  if (!el) return
  el.classList.toggle('on', !!tip.on)
  el.innerHTML = html.value
}

/* flush:'sync'：状态一变立刻写 DOM，不等微任务 */
watch([() => tip.on, html], flushNow, { flush: 'sync' })
onMounted(flushNow)

function onClick(ev) {
  const t = ev.target
  const btn = t && t.closest ? t.closest('[data-et]') : null
  if (btn) {
    const act = btn.getAttribute('data-et')
    if (act === 'open') { tip.openFolder(); return }
    if (act === 'close') { tip.hide(); return }
  }
  /* 点卡片空白处也关掉（旧实现整张卡绑了 hide） */
  tip.hide()
}
</script>

<template>
  <div id="export-tip" ref="root" role="status" aria-live="polite" v-html="html" @click="onClick"></div>
</template>
