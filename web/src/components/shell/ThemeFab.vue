<script setup>
/* 外观按钮（常驻，未打开存档时也能改主题）。
 *
 * 点它打开「外观与配色」弹窗 —— 与旧界面一致（`#theme-fab` → `openThemeModal()`）。
 * P2 阶段这里曾经直接切明暗，是为了避免和地图/关系图抢 `#modal`；P5 补上弹窗后
 * 恢复成"打开面板"：只用明暗两态切不出 6 个强调色，用户会找不到入口。
 */
import { useConfig } from '../../stores/config.js'
import { useUi } from '../../stores/ui.js'

const config = useConfig()
const ui = useUi()

function open() {
  ui.openModal('theme', { title: '外观与配色', sub: '背景与强调色，立即生效', narrow: true })
}
</script>

<template>
  <button id="theme-fab" class="fab" type="button" aria-label="外观与配色"
          :data-tip="config.theme === 'dark' ? '外观与配色（当前：暗色）' : '外观与配色（当前：亮色）'"
          @click="open">
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="8.2" stroke="currentColor" stroke-width="1.6" />
      <path d="M12 3.8v16.4a8.2 8.2 0 0 0 0-16.4Z" fill="currentColor" opacity=".55" />
    </svg>
  </button>
</template>
