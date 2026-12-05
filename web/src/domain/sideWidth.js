/* 右栏宽度（B4）：自适应 → 拖动固定 → 双击复原。
 *
 * 三条约定，改之前先看：
 *
 * 1. **配置里 `null` = 自适应**。不要拿 0 当哨兵：0 也是合法像素值，
 *    分不清"没拖过"和"拖到了 0"，后者会让右栏直接消失。
 * 2. **拖动中不写配置**。每像素一次 `patchUi` = 每像素一次落盘 + 一次整个 config
 *    的响应式更新；右栏里挂着一百多个房间 chip，会明显掉帧。松手才写。
 * 3. **宽度夹在 `[240, 容器宽 × 0.6]`**。上限按容器算而不是按窗口：编辑器里左边
 *    还有一条 34px 的工具条，按窗口算会算出"右栏比剩余空间还宽"。
 *
 * 拖动用 `pointerdown/pointermove/pointerup`（不是 mousedown）：触控板/触屏也能用，
 * 而且能 `setPointerCapture` —— 鼠标移出 4px 的分隔条之后事件仍落在它身上，
 * 不会在移到画布上的一瞬间变成"拖房间"（这个坑一定会踩）。
 */
import { computed, onBeforeUnmount, ref } from 'vue'

export const SIDE_DEF = 'clamp(280px, 24%, 380px)'
export const SIDE_MIN = 240

/* `sideEl` 可能绑在**组件**上（地图页的 `<MapSide ref>`），拿到的就是组件实例，
   不是 DOM —— 实例上没有 `getBoundingClientRect`，`onDown` 会直接抛错，
   表现就是"分隔条拖不动"。这里统一取根元素。 */
function domOf(x) {
  if (!x) return null
  if (x.$el) return x.$el
  return x
}

/** 配置值 → 像素宽度；非法/未设置一律当"自适应"（`null`）。 */
export function sideWidthOf(saved) {
  const n = Number(saved)
  return Number.isFinite(n) && n >= SIDE_MIN ? n : null
}

/** 夹到合法区间。容器还没量出来（0）时只夹下界，交给 CSS 的 clamp 兜底。 */
export function clampSide(px, containerW) {
  const hi = containerW > 0 ? Math.max(SIDE_MIN, containerW * 0.6) : Infinity
  return Math.round(Math.min(Math.max(px, SIDE_MIN), hi))
}

/**
 * @param {object} config    `useConfig()`（要 `getUi` / `patchUi`）
 * @param {string} key       `mapSideW` / `editSideW`
 * @param {object} opts      `{ sideEl, after }`：`sideEl` 是被调宽的那个元素（ref）；
 *                           `after(w)` 在宽度变化后叫一声（舞台那边主要靠 ResizeObserver，
 *                           这里只是给"没挂观察者"的兜底）。
 */
export function useSideWidth(config, key, opts) {
  const o = opts || {}
  const w = ref(sideWidthOf(config.getUi(key, null)))
  const dragging = ref(false)
  let drag = null

  const style = computed(() => ({ width: w.value ? w.value + 'px' : SIDE_DEF }))

  function set(px) {
    const next = clampSide(px, drag ? drag.cw : 0)
    w.value = next
    if (o.after) o.after(next)
    return next
  }

  function commit() {
    config.patchUi({ [key]: w.value || null })
  }

  function onDown(ev) {
    if (ev.button !== undefined && ev.button !== 0) return
    const el = ev.currentTarget
    if (!el) return
    ev.preventDefault()
    const side = domOf(o.sideEl && o.sideEl.value)
    const parent = el.parentElement
    drag = {
      x: ev.clientX,
      w0: side ? side.getBoundingClientRect().width : SIDE_MIN,
      cw: parent ? parent.getBoundingClientRect().width : 0
    }
    dragging.value = true
    if (el.setPointerCapture && ev.pointerId !== undefined) {
      try { el.setPointerCapture(ev.pointerId) } catch (err) { /* 老 Chromium 没有，退化成 window 监听 */ }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  function onMove(ev) {
    if (!drag) return
    /* 分隔条在右栏**左边**：往左拖 = 右栏变宽 */
    set(drag.w0 - (ev.clientX - drag.x))
  }

  function onUp() {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onUp)
    if (!drag) return
    drag = null
    dragging.value = false
    commit()
  }

  function reset() {
    w.value = null
    config.patchUi({ [key]: null })
    if (o.after) o.after(null)
  }

  /* 键盘可达：左右方向键 ±8px，Home 复原（没鼠标也能调，也是无障碍的要求）。 */
  function onKey(ev) {
    const k = ev.key
    if (k !== 'ArrowLeft' && k !== 'ArrowRight' && k !== 'Home') return
    ev.preventDefault()
    if (k === 'Home') { reset(); return }
    const sideEl = domOf(o.sideEl && o.sideEl.value)
    const cur = w.value || (sideEl ? sideEl.getBoundingClientRect().width : SIDE_MIN)
    set(cur + (k === 'ArrowLeft' ? 8 : -8))
    commit()
  }

  onBeforeUnmount(() => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    window.removeEventListener('pointercancel', onUp)
  })

  return { w, style, dragging, onDown, onKey, reset }
}
