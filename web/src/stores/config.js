/* 配置 store —— 主题、强调色、以及 config.json 的 ui 白名单。
 *
 * 一条必须记住的约束：**`ui` 下的键必须在 core/paths.py 的 DEFAULT_UI 里登记过**，
 * 否则 save_config 会把它裁掉（写了等于没写）。所以这里不做"随便塞一个键"的写法，
 * 所有 ui 键集中列在 UI_KEYS 里，新增时必须同步后端。
 *
 * 另一条：localStorage 只能当"本次会话的首屏提示"，不能当持久化 ——
 * 回环端口每次不同 → origin 不同 → 上次写的值读不到（方案 §7.2）。
 * 真值是 config.json，localStorage 只在 config 到达前充当占位。
 */

import { defineStore } from 'pinia'
import { call, hasBridge } from '../api/bridge.js'

export const THEMES = [
  { key: 'dark', label: '暗色' },
  { key: 'light', label: '亮色' }
]

export const ACCENTS = [
  { key: 'amber', label: '琥珀', color: '#e8b04a' },
  { key: 'teal', label: '青瓷', color: '#3ec9b8' },
  { key: 'violet', label: '紫罗兰', color: '#9b7fe8' },
  { key: 'rose', label: '玫红', color: '#e0709a' },
  { key: 'blue', label: '天蓝', color: '#4f9de0' },
  { key: 'green', label: '苔绿', color: '#6fbf7c' }
]

/* 与 core/paths.py:DEFAULT_UI 对齐的键（P2 只用到前几个，其余随视图补齐） */
export const UI_KEYS = [
  'tab', 'regionSort', 'regionSortDir', 'killsTopN', 'killsExpanded',
  'regionPick', 'graph', 'graphColors', 'roomMarks', 'regmapColors',
  'regmapCurve', 'regmapEngine', 'regmapAnno', 'regmapBgOverride',
  'roomExcluded', 'roomStrict', 'hideDupSources', 'roomCardFull',
  'roomCardMarks', 'roomCardStyle', 'roomPalette', 'exportDir'
]

function readBootTheme() {
  /* index.html 里的内联脚本已经把 ?theme= 落到 <html data-theme>，
     这里读回来当作初始值，避免 Vue 挂载瞬间把主题重置。 */
  const el = document.documentElement
  return {
    theme: el.getAttribute('data-theme') === 'light' ? 'light' : 'dark',
    accent: el.getAttribute('data-accent') || 'amber'
  }
}

export const useConfig = defineStore('config', {
  state: () => ({
    loaded: false,
    theme: readBootTheme().theme,
    accent: readBootTheme().accent,
    /* 整份 ui 配置原样保留：视图各自读自己那一份，不在 store 里逐个拆字段，
       否则每加一个界面选项都要改 store。 */
    ui: {}
  }),

  actions: {
    applyDom() {
      document.documentElement.setAttribute('data-theme', this.theme)
      document.documentElement.setAttribute('data-accent', this.accent)
    },

    /* 应用主题。persist=true 时写回 config.json。
     * 注意不要写 localStorage 当"持久化"：见文件头。 */
    applyTheme(theme, accent, persist = false) {
      this.theme = theme === 'light' ? 'light' : 'dark'
      this.accent = ACCENTS.some((a) => a.key === accent) ? accent : 'amber'
      this.applyDom()
      if (persist && hasBridge()) {
        call('save_config', { theme: this.theme, accent: this.accent }).catch(() => {})
      }
    },

    async load() {
      if (!hasBridge()) {
        this.loaded = true
        this.applyDom()
        return
      }
      try {
        const cfg = await call('config')
        if (cfg && (cfg.theme || cfg.accent)) {
          this.theme = cfg.theme === 'light' ? 'light' : 'dark'
          this.accent = ACCENTS.some((a) => a.key === cfg.accent) ? cfg.accent : 'amber'
        }
        if (cfg && cfg.ui && typeof cfg.ui === 'object') this.ui = cfg.ui
        this.applyDom()
      } catch (err) {
        /* 配置读不到不该挡住界面：用默认值继续，用户改一次就会写回。 */
        this.applyDom()
      } finally {
        this.loaded = true
      }
    },

    /* 写回一组 ui 选项。调用方负责只传白名单内的键。 */
    patchUi(patch) {
      Object.assign(this.ui, patch)
      if (hasBridge()) {
        call('save_config', { ui: patch }).catch(() => {})
      }
    },

    getUi(key, fallback) {
      const v = this.ui[key]
      return v === undefined || v === null ? fallback : v
    }
  }
})
