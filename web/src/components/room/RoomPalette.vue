<script setup>
/* 房间卡配色 —— `#rp-modal`。
 *
 * 这一块**故意不用 Vue 模板渲染**，理由只有一个：
 * `check_room` 在同一个 `evaluate_js` 里「点 `#rm-palette` → 立刻读 `#rp-modal.hidden`
 * 和 `[data-rp-k]` 数量」。Vue 的 DOM 更新是异步的（nextTick 之后才 patch），
 * 同步读会拿到旧值 —— 这不是断言写得不对，而是旧实现（innerHTML）的时序，
 * 属于回归契约的一部分。所以这里 `open()` 里同步改 `hidden`、同步 `innerHTML` 生成内容。
 *
 * 其余部分（配色求值、写配置、应用到 :root）仍然走 `domain/roomPalette.js` 与 config store，
 * 与房间卡的绘制共用一个真源。
 */
import { onMounted, ref, onBeforeUnmount } from 'vue'

import { useConfig } from '../../stores/config.js'
import { useRoom } from '../../stores/room.js'
import { ROOM_PALETTE_ITEMS, roomPaletteOf, applyRoomPalette } from '../../domain/roomPalette.js'

const config = useConfig()
const room = useRoom()

const modalRef = ref(null)
const rpTheme = ref('dark')

function isOpen() {
  return !!(modalRef.value && !modalRef.value.hidden)
}

function currentCustom() {
  const v = config.getUi('roomPalette', {})
  return {
    dark: (v && v.dark && typeof v.dark === 'object') ? v.dark : {},
    light: (v && v.light && typeof v.light === 'object') ? v.light : {}
  }
}

function save() {
  config.patchUi({ roomPalette: currentCustom() })
}

/* 同步生成内容：tabs 两个、grid 九项。`onclick` 赋值而不是 addEventListener ——
   每次 render 都重建节点，用 addEventListener 会在同一节点上越挂越多。 */
function render() {
  const el = modalRef.value
  if (!el) return
  const custom = currentCustom()
  const pal = roomPaletteOf(custom, rpTheme.value)
  const own = custom[rpTheme.value] || {}

  const tabs = el.querySelector('#rp-tabs')
  if (tabs) {
    tabs.innerHTML = ['dark', 'light'].map((t) =>
      '<button type="button" data-rp-t="' + t + '"' +
      (rpTheme.value === t ? ' class="on"' : '') + '>' +
      (t === 'dark' ? '暗色主题' : '亮色主题') + '</button>').join('')
    Array.prototype.forEach.call(tabs.querySelectorAll('[data-rp-t]'), (btn) => {
      btn.onclick = () => {
        rpTheme.value = btn.getAttribute('data-rp-t')
        render()
      }
    })
  }

  const grid = el.querySelector('#rp-grid')
  if (grid) {
    grid.innerHTML = ROOM_PALETTE_ITEMS.map((it) => {
      const v = pal[it.key]
      return '<label class="rp-item"><input type="color" data-rp-k="' + it.key +
        '" value="' + v + '"><span>' + it.label + '</span>' +
        (own[it.key] ? '<span class="rp-off">改</span>' : '') +
        '<span class="rp-hex">' + v + '</span></label>'
    }).join('')
    Array.prototype.forEach.call(grid.querySelectorAll('[data-rp-k]'), (inp) => {
      /* input 阶段立刻生效（拖动取色器就能看到画布变化），但**不写盘**：
         拖动过程会狂写配置。change（松手 / 关掉取色器）时才落盘。 */
      inp.oninput = () => {
        const k = inp.getAttribute('data-rp-k')
        const table = currentCustom()
        if (!table[rpTheme.value]) table[rpTheme.value] = {}
        table[rpTheme.value][k] = inp.value
        config.ui.roomPalette = table
        applyRoomPalette(table, config.theme)
        room.bump()
        const hex = inp.parentNode.querySelector('.rp-hex')
        if (hex) hex.textContent = inp.value
      }
      inp.onchange = () => { save(); render() }
    })
  }
}

function open() {
  const el = modalRef.value
  if (!el) return
  rpTheme.value = config.theme === 'light' ? 'light' : 'dark'
  /* 先渲染再显示：顺序反过来的话，第一帧是空壳（脚本同一 IIFE 里读 [data-rp-k] 会是 0）。 */
  render()
  el.hidden = false
}

function close() {
  if (modalRef.value) modalRef.value.hidden = true
}

function resetTheme() {
  const table = currentCustom()
  table[rpTheme.value] = {}
  config.ui.roomPalette = table
  applyRoomPalette(table, config.theme)
  room.bump()
  save()
  render()
}

function resetAll() {
  const table = { dark: {}, light: {} }
  config.ui.roomPalette = table
  applyRoomPalette(table, config.theme)
  room.bump()
  save()
  render()
}

/* 主题切换时按新主题重算（旧实现 applyRoomPalette 在 applyTheme 之后被调用）。 */
let themeWatch = 0
onMounted(() => {
  const el = modalRef.value
  if (el) {
    el.addEventListener('click', (ev) => { if (ev.target === el) close() })
  }
  const closeBtn = el && el.querySelector('#rp-close')
  if (closeBtn) closeBtn.addEventListener('click', close)
  const r1 = el && el.querySelector('#rp-reset')
  if (r1) r1.addEventListener('click', resetTheme)
  const r2 = el && el.querySelector('#rp-reset-all')
  if (r2) r2.addEventListener('click', resetAll)
  themeWatch = 1
})

onBeforeUnmount(() => { themeWatch = 0 })

defineExpose({ open, close, isOpen })
</script>

<template>
  <div id="rp-modal" ref="modalRef" class="modal rp-modal" hidden>
    <div class="modal-card rp-card">
      <div class="modal-head">
        <div>
          <h3>房间卡配色</h3>
          <div class="sub" id="rp-sub">暗色 / 亮色各存一套，改完立刻生效</div>
        </div>
        <span class="grow"></span>
        <button id="rp-close" class="modal-close" type="button" aria-label="关闭">×</button>
      </div>
      <div class="modal-body">
        <div class="rp-tabs" id="rp-tabs"></div>
        <div class="rp-grid" id="rp-grid"></div>
        <div class="rp-foot">
          <button class="btn ghost" type="button" id="rp-reset">恢复本主题默认</button>
          <button class="btn ghost" type="button" id="rp-reset-all">两套都恢复</button>
          <span class="rp-note">改完立刻生效，写进 config.json</span>
        </div>
      </div>
    </div>
  </div>
</template>
