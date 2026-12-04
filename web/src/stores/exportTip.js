/* 导出提示卡（W5b）—— 导出成功后把**真实路径**写在界面上，不能只弹个"已导出"。
 *
 * 为什么单独一个 store：JSON / Markdown / PNG 三条导出链都会用到它，
 * 而它同时要能被回归脚本通过 `__rwTest.exportTip()` 直接驱动（不真的弹另存为）。
 */

import { defineStore } from 'pinia'
import { call, hasBridge } from '../api/bridge.js'

let timer = 0

function humanSize(bytes) {
  const b = bytes || 0
  return b >= 1048576
    ? (b / 1048576).toFixed(2) + ' MB'
    : Math.max(1, Math.round(b / 1024)) + ' KB'
}

export const useExportTip = defineStore('exportTip', {
  state: () => ({
    on: false,
    label: '',
    name: '',
    size: '',
    extra: '',
    path: ''
  }),

  actions: {
    show(res, label, extra) {
      if (!res || !res.ok) return false
      this.label = label || '已导出'
      this.name = res.name || ''
      this.size = humanSize(res.bytes)
      this.extra = extra || ''
      this.path = res.path || ''
      this.on = true
      if (timer) clearTimeout(timer)
      /* 够看清路径，也不至于一直挡着 */
      timer = setTimeout(() => { this.on = false }, 15000)
      return true
    },

    hide() {
      this.on = false
      if (timer) clearTimeout(timer)
      timer = 0
    },

    openFolder() {
      if (!this.path || !hasBridge()) return
      call('open_export_path', this.path).catch(() => {})
      this.hide()
    }
  }
})
