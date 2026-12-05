/* 全局浮层状态 —— 模态框与轻提示。
 *
 * 为什么不放在各个视图里：
 *
 * 1. **`#modal` 是文档级单例。** 旧界面也是一个 `<div id="modal">`，用 openModal() 换内容。
 *    地图（P3）、关系图（P4）、来源管理、区域选择、确认框全挤在这一个壳里。
 *    如果每个视图各自渲染一个 modal，就会出现"同时开两个、遮罩叠两层"的问题。
 *
 * 2. **回归脚本按 id/class 找它。** `#modal` / `#modal-card` / `#modal-title` /
 *    `#modal-sub` / `#modal-body` / `#modal-close` 全部沿用旧 id，脚本一行不用改。
 *
 * 3. 内容用 `kind` 而不是传组件实例：这样"谁打开了什么"是可序列化状态，
 *    调试时看一眼就知道，也不必担心组件实例被 store 长期持有导致内存不释放。
 */

import { defineStore } from 'pinia'

let toastTimer = 0

export const useUi = defineStore('ui', {
  state: () => ({
    /* null 或 { kind, title, sub, props, narrow, full } */
    modal: null,
    toast: ''
  }),

  actions: {
    openModal(kind, opts) {
      const o = opts || {}
      this.modal = {
        kind,
        title: o.title || '',
        sub: o.sub || '',
        props: o.props || {},
        narrow: !!o.narrow,
        full: !!o.full
      }
    },

    closeModal() {
      this.modal = null
    },

    /* 二次确认框 —— 旧界面 `confirmBox()` 的等价物。
     *
     * 为什么用原生 DOM 而不是一个 Vue 组件：`#confbox` 会被**同一次 evaluate_js** 里
     * 「点按钮 → 立刻找 `[data-cf="yes"]`」的脚本用到（check_room 的缓存清理、
     * check_graph 的标记还原）。Vue 的渲染在微任务里，同步查会拿到 null。
     * 结构、id、data 属性逐字沿用旧实现，脚本因此一行不用改。
     */
    confirm(opts) {
      const o = opts || {}
      let el = document.getElementById('confbox')
      if (!el) {
        el = document.createElement('div')
        el.id = 'confbox'
        el.className = 'modal confbox'
        el.hidden = true
        el.innerHTML = '<div class="modal-card narrow">' +
          '<div class="modal-head"><h3 id="cf-title"></h3><span class="grow"></span>' +
          '<button class="modal-close" type="button" data-cf="no">×</button></div>' +
          '<div class="modal-body"><div class="cf-text" id="cf-text"></div>' +
          '<div class="cf-actions"><button class="btn ghost" type="button" data-cf="no">取消</button>' +
          // 第三个按钮（P3）：「不保存」。默认隐藏 —— 只有传了 `skipText` 才出现，
          // 老调用方（check_room / check_graph 等）看到的 DOM 与以前完全一样。
          '<button class="btn ghost" type="button" data-cf="skip" hidden></button>' +
          '<button class="btn primary" type="button" data-cf="yes"></button></div></div></div>'
        document.body.appendChild(el)
        el.addEventListener('click', (e) => {
          const act = e.target && e.target.getAttribute ? e.target.getAttribute('data-cf') : null
          if (act === 'no' || e.target === el) {
            el.hidden = true
            el._ok = null
            const no = el._cancel
            el._cancel = null
            if (no) no()
          } else if (act === 'skip') {
            el.hidden = true
            el._ok = null
            el._cancel = null
            const fn = el._skip
            el._skip = null
            if (fn) fn()
          } else if (act === 'yes') {
            el.hidden = true
            const fn = el._ok
            el._ok = null
            if (fn) fn()
          }
        })
      }
      const t = document.getElementById('cf-title')
      const c = document.getElementById('cf-text')
      if (t) t.textContent = o.title || '确认'
      if (c) c.textContent = o.text || ''
      const yes = el.querySelector('[data-cf="yes"]')
      if (yes) yes.textContent = o.okText || '确定'
      const no = el.querySelector('[data-cf="no"]')
      if (no) no.textContent = o.cancelText || '取消'
      const skip = el.querySelector('[data-cf="skip"]')
      if (skip) {
        skip.hidden = !o.skipText
        skip.textContent = o.skipText || ''
      }
      el._ok = o.onOk || null
      el._skip = o.onSkip || null
      el._cancel = o.onCancel || null
      el.hidden = false
      return el
    },

    /* 轻提示。旧实现是 toast(msg)：底部浮出 2.4 秒。
       用自增计时器避免"连续两次提示，第一次的定时器提前关掉第二次"。 */
    showToast(msg) {
      this.toast = String(msg || '')
      const token = ++toastTimer
      setTimeout(() => {
        if (toastTimer === token) this.toast = ''
      }, 2400)
    }
  }
})
