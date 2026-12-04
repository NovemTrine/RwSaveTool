<script setup>
/* 外观与配色（`openThemeModal()` 的组件版）。
 *
 * 三个必须保留的点：
 *   · 点一下就**立即生效并落盘**（旧实现同此，没有「确定」按钮）；
 *   · `data-theme-opt` / `data-accent-opt` 两个属性是 `check_ui.py` 与
 *     `build/shot_theme.py` 的定位依据，2 个背景 + 6 个强调色一个都不能少；
 *   · 主题变了房间卡的 9 个色板要跟着换（旧 applyTheme 里最后一步就是
 *     `applyRoomPalette()`），否则卡片里还是上一套底色。
 */
import { useConfig, THEMES, ACCENTS } from '../../stores/config.js'
import { useRoom } from '../../stores/room.js'

const config = useConfig()

function pickTheme(key) {
  config.applyTheme(key, config.accent, true)
  useRoom().applyPalette()
}

function pickAccent(key) {
  config.applyTheme(config.theme, key, true)
  useRoom().applyPalette()
}
</script>

<template>
  <div>
    <div class="theme-sec">
      <h4>背景</h4>
      <div class="theme-row">
        <button
          v-for="t in THEMES" :key="t.key"
          class="theme-opt" :class="{ on: config.theme === t.key }"
          type="button" :data-theme-opt="t.key" @click="pickTheme(t.key)"
        >{{ (t.key === 'dark' ? '◑ ' : '◐ ') + t.label }}</button>
      </div>
    </div>
    <div class="theme-sec">
      <h4>强调色</h4>
      <div class="theme-row">
        <button
          v-for="a in ACCENTS" :key="a.key"
          class="theme-opt" :class="{ on: config.accent === a.key }"
          type="button" :data-accent-opt="a.key" @click="pickAccent(a.key)"
        ><span class="theme-swatch" :style="{ background: a.color }"></span>{{ a.label }}</button>
      </div>
    </div>
    <div class="theme-note">
      配色只影响界面，不改动任何存档或区域数据。选择会写进 <code>config.json</code>，下次启动保持。
    </div>
  </div>
</template>
