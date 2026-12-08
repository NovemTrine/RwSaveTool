<script setup>
/* 地图舞台 —— `#geo-stage`：一块只装 `<svg>` 的画布，外加缩放条。
 *
 * 三条来自旧实现、必须原样保留的行为：
 *
 * 1. **缩放改的是 `viewBox`，不是 CSS transform。** 改 transform 会把矢量图整体拉糊，
 *    而且 `<text>` 的字也会被拉成不等比。回归脚本正是读 `viewBox` 判断缩放的。
 * 2. **拖拽阈值 3 px。** 小于 3 px 不算拖动，否则点房间时手抖一下就会被当成平移，
 *    点击被吃掉、房间卡打不开。
 * 3. **点房间 = 开房间卡**，不是选中。点清单里的房号才会"定位 + 开卡"。
 *
 * 双击空白复原整图；滚轮以指针为中心缩放（不是以舞台中心）。
 */
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useMap } from '../../stores/map.js'

const props = defineProps({
  svg: { type: String, default: '' },
  w: { type: Number, default: 0 },
  h: { type: Number, default: 0 },
  seq: { type: Number, default: 0 },
  keepView: { type: Boolean, default: false },
  filter: { type: String, default: 'unseen' },
  loading: { type: Boolean, default: true },
  error: { type: String, default: '' },
  classes: { type: Object, default: () => ({}) },
  visSeq: { type: Number, default: 0 },
  rev: { type: Number, default: 0 }
})

const emit = defineEmits(['room', 'ready', 'stage-click'])
const map = useMap()

const stage = ref(null)
const pctText = ref('100%')

let svgEl = null
let W = 0
let H = 0
/* 缩放基准（V1.41.1）：`data-zw/zh` = **自排布局**的外接框。
   百分比是 `baseW / vb.w`，而 baseW 来自"适应窗口"——图一变宽，同一个 40× 下
   每单位占的像素就变少（换到作者图后外接框宽中位 ×1.28，FR 1.64 倍），房间看着就小了。
   有了基准就与"选中哪个候选"解耦：老图（zq / legacy）没有这对属性，退回 W/H，行为不变。 */
let ZW = 0
let ZH = 0
let baseW = 0
let vb = { x: 0, y: 0, w: 1, h: 1 }
let drag = null
let hiTimer = 0
let focusTimer = 0

function stageSize() {
  const b = stage.value ? stage.value.getBoundingClientRect() : { width: 1, height: 1 }
  return { w: Math.max(1, b.width), h: Math.max(1, b.height) }
}

/* "基准布局铺满窗口"时的视口宽度：百分比的分母。 */
function refBaseW() {
  const s = stageSize()
  const rw = ZW || W
  const rh = ZH || H
  if (!rw || !rh) return 0
  return s.w / Math.min(s.w / rw, s.h / rh)
}

function applyVB() {
  if (!svgEl) return
  svgEl.setAttribute(
    'viewBox',
    vb.x.toFixed(2) + ' ' + vb.y.toFixed(2) + ' ' + vb.w.toFixed(2) + ' ' + vb.h.toFixed(2)
  )
  if (baseW) pctText.value = Math.round(baseW / vb.w * 100) + '%'
  /* 放大够了才值得换高清：等滚轮停下来再问，免得一路拖一路请求 */
  if (hiTimer) clearTimeout(hiTimer)
  hiTimer = setTimeout(() => {
    hiTimer = 0
    if (!baseW) return
    map.maybeHiRes(baseW / vb.w)
  }, 420)
}

function fit() {
  if (!svgEl) return
  const s = stageSize()
  const k = Math.min(s.w / W, s.h / H)
  const w = s.w / k
  const h = s.h / k
  baseW = refBaseW() || w
  vb = { x: (W - w) / 2, y: (H - h) / 2, w, h }
  applyVB()
}

function zoomAt(px, py, f) {
  if (!svgEl) return
  const s = stageSize()
  const ux = vb.x + px / s.w * vb.w
  const uy = vb.y + py / s.h * vb.h
  const w2 = Math.max(W / 40, Math.min(W * 1.8, vb.w / f))
  const h2 = w2 * (s.h / s.w)
  vb = { x: ux - px / s.w * w2, y: uy - py / s.h * h2, w: w2, h: h2 }
  applyVB()
}

function onZoomBtn(act) {
  if (act === 'fit') {
    fit()
    return
  }
  const s = stageSize()
  zoomAt(s.w / 2, s.h / 2, act === 'in' ? 1.45 : 1 / 1.45)
}

/* 把 seen / unreach / struct 贴到 SVG 上。
   不从 DOM 反读分数：`classes` 由 store 按模型算，双缓冲期间也不会数两遍。 */
function paintMarks() {
  if (!svgEl) return
  const nodes = svgEl.querySelectorAll('.rm')
  for (let i = 0; i < nodes.length; i++) {
    const g = nodes[i]
    const nm = String(g.getAttribute('data-room') || '').toUpperCase()
    const c = props.classes[nm]
    if (!c) continue
    g.classList.toggle('seen', c.seen)
    g.classList.toggle('dim', c.dim)
    g.classList.toggle('unreach', c.unreach)
    g.classList.toggle('struct', c.other)
    /* P5：人工重标可达 —— 图上按普通房间画，但加一圈专属虚线框并在提示里说明
       "不计入完成度"（百分比不跟它走，不交代的话看着像算错了）。 */
    g.classList.toggle('reach', !!c.reach)
    /* 悬停提示：用 SVG 原生的 `<title>`，不额外做气泡层（它会跟着缩放一起变位置，
       而且盖在图上点不到房间）。同一条只加一次 —— `paintMarks` 每次开关都会重跑。 */
    const tip = g.querySelector('title.rm-reach-tip')
    if (c.reach) {
      g.setAttribute('data-reach', '1')
      if (!tip) {
        const t = document.createElementNS('http://www.w3.org/2000/svg', 'title')
        t.setAttribute('class', 'rm-reach-tip')
        t.textContent = '人工标记可达：图上按可达画，完成度仍按算法（不计入分母）'
        g.insertBefore(t, g.firstChild)
      }
    } else {
      g.removeAttribute('data-reach')
      if (tip) tip.parentNode.removeChild(tip)
    }
  }
}

function adoptSvg(keep) {
  if (!stage.value) return
  const el = stage.value.querySelector('svg')
  if (!el) return
  el.classList.add('geo-svg')
  svgEl = el
  W = props.w || Number(el.getAttribute('data-w')) || 1
  H = props.h || Number(el.getAttribute('data-h')) || 1
  ZW = Number(el.getAttribute('data-zw')) || W
  ZH = Number(el.getAttribute('data-zh')) || H
  if (keep && baseW) {
    baseW = refBaseW() || baseW      // 只更新百分比的分母，视口保持不动
    applyVB()
  } else fit()
  paintMarks()
  map.applyBgDom(el)
  emit('ready')
}

/* SVG 换了（打开 / 切来源 / 改曲率 / 换高清层）就重挂一次。
   `keepView` 由 store 给：改曲率与换层要保住缩放，否则每拖一下滑杆就被拽回整图。 */
watch(() => props.seq, async () => {
  await nextTick()
  adoptSvg(props.keepView)
})

/* 开关变化只改 class 与 data-filter，不重新取图 */
watch(() => [props.rev, props.filter], async () => {
  await nextTick()
  paintMarks()
})

/* 房间聚焦：居中放大 + 高亮。
   视口至少是房间尺寸的 3.4 倍，上限整图 1/2.4 —— 免得小房间放到只剩一格。 */
function focusRoom(name) {
  if (!stage.value || !svgEl) return
  const want = String(name || '').toUpperCase()
  let g = null
  const nodes = stage.value.querySelectorAll('.rm[data-room]')
  for (let i = 0; i < nodes.length; i++) {
    if (String(nodes[i].getAttribute('data-room')).toUpperCase() === want) {
      g = nodes[i]
      break
    }
  }
  if (!g) return false

  let bb = null
  try { bb = g.getBBox() } catch (e) { bb = null }
  /* 尺寸为 0 就不动视口：宁可只高亮，也不要让整张图跳到一个点 */
  if (bb && (bb.width || bb.height)) {
    const s = stageSize()
    const cx = bb.x + bb.width / 2
    const cy = bb.y + bb.height / 2
    const w2 = Math.min(W / 2.4, Math.max(Math.max(bb.width, bb.height) * 3.4, W / 26))
    const h2 = w2 * (s.h / s.w)
    vb = { x: cx - w2 / 2, y: cy - h2 / 2, w: w2, h: h2 }
    applyVB()
  }
  const prev = stage.value.querySelectorAll('.rm.focus')
  for (let i = 0; i < prev.length; i++) prev[i].classList.remove('focus')
  g.classList.add('focus')
  /* 共用一支定时器：连续点不同的房号时，上一次的清除不能把这次的高亮擦掉 */
  if (focusTimer) clearTimeout(focusTimer)
  focusTimer = setTimeout(() => {
    g.classList.remove('focus')
    focusTimer = 0
  }, 2800)
  return true
}

function hasRoom(name) {
  if (!stage.value) return false
  const want = String(name || '').toUpperCase()
  const nodes = stage.value.querySelectorAll('.rm[data-room]')
  for (let i = 0; i < nodes.length; i++) {
    if (String(nodes[i].getAttribute('data-room')).toUpperCase() === want) return true
  }
  return false
}

/* ---------------- 鼠标 ---------------- */

const inPop = (el) => !!(el && el.closest && el.closest('.geo-pal-pop'))

function onWheel(ev) {
  if (inPop(ev.target)) return
  if (!svgEl || !ev.deltaY) return
  ev.preventDefault()
  const b = stage.value.getBoundingClientRect()
  zoomAt(ev.clientX - b.left, ev.clientY - b.top, Math.pow(1.0022, -ev.deltaY))
}

function onMove(ev) {
  if (!drag) return
  const dx = ev.clientX - drag.sx
  const dy = ev.clientY - drag.sy
  if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 3) return
  drag.moved = true
  stage.value.classList.add('dragging')
  const s = stageSize()
  vb.x -= dx / s.w * vb.w
  vb.y -= dy / s.h * vb.h
  drag.sx = ev.clientX
  drag.sy = ev.clientY
  applyVB()
}

function onUp() {
  if (stage.value) stage.value.classList.remove('dragging')
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  /* click 比 setTimeout 先到，吃掉这次点击 */
  setTimeout(() => { drag = null }, 0)
}

function onDown(ev) {
  if (ev.button !== 0 || !svgEl) return
  if (inPop(ev.target)) return
  if (ev.target.closest && ev.target.closest('.map-zoom')) return
  ev.preventDefault()
  drag = { sx: ev.clientX, sy: ev.clientY, moved: false }
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
}

function onClick(ev) {
  if (inPop(ev.target)) return
  emit('stage-click')
  if (drag && drag.moved) return /* 拖完不算点击 */
  let t = ev.target
  while (t && t !== stage.value && !(t.getAttribute && t.getAttribute('data-room'))) t = t.parentNode
  if (t && t !== stage.value) emit('room', t.getAttribute('data-room'))
}

function onDblClick(ev) {
  if (inPop(ev.target)) return /* 双击滑杆不要复原视图 */
  fit()
}

function onResize() {
  if (!stage.value) return
  if (baseW && Math.abs(vb.w - baseW) < 0.5) fit() /* 只在"没放大"时重排 */
}

/* 画布**自身**尺寸变化也要重算：拖右栏分隔条不会触发 window.resize，
   不补这一条的话拖宽右栏之后 viewBox 还是按旧尺寸算的 —— 表现为右侧露黑边。 */
let ro = null

onMounted(() => {
  window.addEventListener('resize', onResize)
  if (stage.value && typeof ResizeObserver === 'function') {
    ro = new ResizeObserver(() => onResize())
    ro.observe(stage.value)
  }
  if (props.svg) nextTick(() => adoptSvg(props.keepView))
})

onBeforeUnmount(() => {
  if (ro) { ro.disconnect(); ro = null }
  window.removeEventListener('resize', onResize)
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  if (hiTimer) clearTimeout(hiTimer)
  if (focusTimer) clearTimeout(focusTimer)
})

defineExpose({ fit, zoomAt, focusRoom, hasRoom, svgEl: () => svgEl })

</script>

<template>
  <div
    id="geo-stage"
    ref="stage"
    class="geo-stage"
    :data-filter="filter"
    :data-vis-seq="visSeq"
    @wheel="onWheel"
    @mousedown="onDown"
    @click="onClick"
    @dblclick="onDblClick"
  >
    <div v-if="error" class="geo-hold err">
      {{ error.split('\n')[0] }}<br><span style="opacity:.7">{{ error.split('\n')[1] || '' }}</span>
    </div>
    <!-- 只在"一张图都还没有"时铺占位。切来源时旧图留着，别闪成空白。 -->
    <div v-else-if="!svg" class="geo-hold" id="geo-hold">正在算布局…<br>大区域要几秒</div>

    <!-- 后端出的自包含 SVG。class 由 adoptSvg 补 `geo-svg`（脚本按 `svg.geo-svg` 找）。 -->
    <div v-if="svg" class="geo-svg-host" v-html="svg"></div>

    <div class="map-zoom" id="geo-zoom">
      <button type="button" data-gz="out" title="缩小（滚轮下滚）" @click.stop="onZoomBtn('out')">−</button>
      <span id="geo-pct">{{ pctText }}</span>
      <button type="button" data-gz="in" title="放大（滚轮上滚）" @click.stop="onZoomBtn('in')">+</button>
      <button type="button" data-gz="fit" title="整图铺满" @click.stop="onZoomBtn('fit')">适应</button>
    </div>

    <slot />
  </div>
</template>
