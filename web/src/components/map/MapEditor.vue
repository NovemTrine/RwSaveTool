<script setup>
/* 区域地图人工编辑器（P2）—— 全屏盖在区域地图上的一层。
 *
 * 交互分工（与 `stores/editmap.js` 的注释配套读）：
 *   · store 管"数据与落盘"，这里管"手感"：平移、缩放、选中、拖动预览、吸附；
 *   · 拖动过程**只改 `<g transform>`**（SVG 属性，零重排零请求），松手才写盘 + 重画。
 *     不这么做的话，每挪一像素都要后端重画一张 300 KB 的 SVG。
 *
 * 三条硬约定，改代码前先看：
 *
 * 1. **缩放只改 `viewBox`**，不用 CSS transform —— 与 `MapStage` 同一条纪律，
 *    回归脚本也是读 `viewBox` 判断缩放的。
 * 2. **吸附阈值是屏幕像素**（6 px），换算成布局单位要除以 `scale × 屏幕缩放比`；
 *    直接拿布局单位当阈值，放大后吸不到、缩小后到处乱吸。
 * 3. **右键平移、左键选/拖**。左键必须能选房间——这是"点一下选中、拖一下摆位"的前提，
 *    所以平移只能落在右键上（中键一并支持）。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import { useEditMap } from '../../stores/editmap.js'
import { useMap } from '../../stores/map.js'
import { useSession } from '../../stores/session.js'
import { useUi } from '../../stores/ui.js'
import { useConfig } from '../../stores/config.js'
import { ctrlPoints, cubicD } from '../../domain/linkGeom.js'
import { locateAll, baseOf } from '../../domain/itemGeom.js'
import { useSideWidth } from '../../domain/sideWidth.js'
import MapSrcBar from './MapSrcBar.vue'
import EditImportModal from './EditImportModal.vue'
import MapColors from './MapColors.vue'

const emit = defineEmits(['close'])

const ed = useEditMap()
const map = useMap()
const session = useSession()
const ui = useUi()
const config = useConfig()

const stage = ref(null)
const svgHost = ref(null)
const colorsRef = ref(null)
const sideRef = ref(null)
const query = ref('')
const gridInput = ref(1)
/* 「颜色和连线」抽屉（B3）：配色 / 线宽 / 背景取色从地图页的「设置」迁到这里。
   默认收起 —— 展开后它比房间清单还高，摆位时挡住清单更烦。 */
const colorsOpen = ref(false)
/* 网格只进会话：它是"看一眼尺度"的辅助，不是区域数据的一部分，
   所以不写 `config.ui`（`grid` 步长才落盘）。 */
const showGrid = ref(true)

/* ---- 非响应式的手感状态（每次 mousemove 都写，别让它进响应式系统） ---- */
let svgEl = null
let W = 0
let H = 0
/* 缩放基准（V1.41.1）：`data-zw/zh` = 自排布局的外接框。与 MapStage 同一口径——
   百分比的分母不再跟着"选中哪个候选"变，同一 40× 下房间大小恒定。 */
let ZW = 0
let ZH = 0
let baseW = 0
let vb = { x: 0, y: 0, w: 1, h: 1 }
let pan = null
let drag = null
let marq = null
let roomEls = new Map()
/* 拖动中的目标位置（布局单位）：`房号 → {x, y}`。
   连线 / 门点都要按它算偏移，所以单间与批量共用同一张表。 */
let dragPos = new Map()
/* 房号 → 与它相连的连线元素（拖动时要重算这些 path 的 `d`）。
   每条边可能被切成多段（室内/室外），所以是数组；`primary` 是带端点的第一段。 */
let linkIndex = new Map()
/* 文本框 / 地名（P3）：`id → <g class="it">` 与 `id → 落点`（布局坐标）。
   落点用 `itemGeom.locateAll` 现算而不是读 DOM —— 拖动要的是 layout 坐标，
   从 SVG 反推要再减 pad 除 scale，多一次舍入就多一分"拖完跳一下"。 */
let itemEls = new Map()
let itemSpots = new Map()
let itemDrag = null
const pctText = ref('100%')
const dragging = ref('')

/* 右栏宽度（B4）：与地图页同一套逻辑，但**分开存**（`editSideW`）——
   这边是"工具 + 房间清单"，那边是"图例 + 统计"，最优宽度本来就不一样。 */
const {
  w: sideW,
  style: sideStyle,
  dragging: sideDrag,
  onDown: onSideDown,
  onKey: onSideKey,
  reset: onSideReset
} = useSideWidth(config, 'editSideW', { sideEl: sideRef })

const SNAP_PX = 6
const DRAG_MIN = 3

/* ---- 功能区（B2）：左缘竖排工具条 ---- */
const TOOLS = [
  { id: 'move', key: 'V', label: '移动', hint: '左键选房间并拖动摆位（V）' },
  { id: 'marquee', key: 'M', label: '选框', hint: '框选房间（M）· 相交即选中 · Shift 追加 / Alt 减选' },
  { id: 'text', key: 'T', label: '文本框', hint: '点空白放文本框，点房间则绑在它边上（T）· 双击改字' },
  { id: 'hand', key: 'H', label: '抓手', hint: '左键拖动画布（H）· 右键随时都能平移' }
]
/* 工具状态在 store 里（`ed.tool`）：回归脚本要同步读它，读 DOM class 会慢一帧。 */
const tool = computed(() => ed.tool)
/* 「框选手感」：框完一次，下一次左键落在**选区矩形内**就当拖动（不用先点房间）；
   落到框外则退回框选。Esc / 切工具 / 选区清空都会把它放下。 */
const armed = ref(false)

/* 六向对齐（批量操作条用）。`label` 是按钮上的字，`hint` 是 title —— 
   三个"中"必须靠 title 分清，所以别省。 */
const ALIGN = [
  { id: 'left', label: '左', hint: '左对齐（贴选区包围盒左边）' },
  { id: 'hcenter', label: '中', hint: '水平居中' },
  { id: 'right', label: '右', hint: '右对齐' },
  { id: 'top', label: '上', hint: '顶对齐' },
  { id: 'vcenter', label: '中', hint: '垂直居中' },
  { id: 'bottom', label: '下', hint: '底对齐' }
]
const toolHint = computed(() => {
  const t = TOOLS.find((x) => x.id === tool.value)
  return (t && t.hint) || ''
})

function pickTool(id) {
  const t = TOOLS.find((x) => x.id === id)
  if (!t || t.soon) return false
  if (!ed.setTool(id)) return false
  if (id !== 'marquee' && marq) endMarquee()
  if (id !== 'marquee') { armed.value = false; syncArm() }
  return true
}

const roleName = computed(() => {
  const list = (session && session.campaigns) || []
  const hit = list.find((c) => c && c.slugcat === ed.role)
  return (hit && (hit.name || hit.title || hit.label)) || ed.role || '未知'
})

const editedCount = computed(() => Object.keys(ed.userRooms || {}).length)
const hiddenCount = computed(() => (ed.hiddenList || []).length)
const selNode = computed(() => ed.nodeMap[ed.selected] || null)

const rows = computed(() => {
  const q = String(query.value || '').trim().toUpperCase()
  const out = []
  ed.nodes.forEach((n) => {
    if (q && n.name.indexOf(q) < 0) return
    out.push(n)
  })
  return out
})

const selText = computed(() => (ed.selCount > 1 ? '已选 ' + ed.selCount + ' 间' : ''))

/* 门**不能**隐藏：后端 `model.py` 的第四类筛选写明"门不参与"——
   藏掉它「大门 N 座」就对不上了。所以界面上直接禁掉，别给一个点了没反应的勾。 */
function isGate(nm) {
  return String(nm || '').toUpperCase().indexOf('GATE_') === 0
}

const hintText = computed(() => {
  if (ed.error) return ed.error.split('\n')[0]
  if (ed.loading) return '正在算布局…'
  if (ed.busy) return ed.busy
  if (armed.value) return '框选完成：框内左键可整组拖动，点框外重新框选（Esc 取消）'
  return toolHint.value
})

/* ---------------- 视图（viewBox / 缩放 / 平移） ---------------- */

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

function layoutPerScreen() {
  /* 屏幕 1 px = 多少布局单位。吸附阈值要用它换算。 */
  const s = stageSize()
  if (!ed.scale || !vb.w) return 1
  return vb.w / s.w / ed.scale
}

function applyVB() {
  if (!svgEl) return
  svgEl.setAttribute('viewBox',
    vb.x.toFixed(2) + ' ' + vb.y.toFixed(2) + ' ' + vb.w.toFixed(2) + ' ' + vb.h.toFixed(2))
  if (baseW) pctText.value = Math.round(baseW / vb.w * 100) + '%'
  syncGrid()
}

/* ---------------- SVG 覆盖层：网格 + 参考线 ----------------
 *
 * 这两样都画进 SVG（用户坐标系），不用 HTML 覆盖层了。
 * 原来错位的根因：`.ed-stage` 有 1px 边框，SVG 是 `inset:0` 只占**内边距盒**，
 * 而覆盖层换算用的是 `getBoundingClientRect()` 的**边框盒**宽 → 0.25% 比例误差
 * 随坐标放大（右缘约 6px），再加 left 的 1px 偏移与"1px 线左边缘当中心"的 0.5px。
 * 画进 SVG 之后位置只有一条式子：`pad + (layout - origin) * scale`，没有像素反推。
 */
const SVGNS = 'http://www.w3.org/2000/svg'
let ov = null

function svgX(v) { return ed.pad + (v - (ed.origin[0] || 0)) * ed.scale }
function svgY(v) { return ed.pad + (v - (ed.origin[1] || 0)) * ed.scale }
/* 屏幕 1px = 多少 SVG 单位。线宽、虚线周期、网格分级都要按它换算，
   否则放大后格子糊、缩小后网格变成一块灰。 */
function screenPerSvg() {
  const s = stageSize()
  return vb.w / Math.max(1e-9, s.w)
}

function buildOverlay() {
  if (!svgEl) return
  svgEl.querySelectorAll('.ed-overlay, .ed-guides').forEach((el) => el.remove())
  const defs = document.createElementNS(SVGNS, 'defs')
  const mkPat = (id, cls) => {
    const p = document.createElementNS(SVGNS, 'pattern')
    p.setAttribute('id', id)
    p.setAttribute('patternUnits', 'userSpaceOnUse')
    const path = document.createElementNS(SVGNS, 'path')
    path.setAttribute('class', 'ed-gridline ' + cls)
    path.setAttribute('fill', 'none')
    p.appendChild(path)
    defs.appendChild(p)
    return { p, path }
  }
  const fine = mkPat('ed-grid-f', 'fine')
  const bold = mkPat('ed-grid-b', 'bold')

  const root = document.createElementNS(SVGNS, 'g')
  root.setAttribute('class', 'ed-overlay')
  root.setAttribute('pointer-events', 'none')
  const mkRect = (fill) => {
    const r = document.createElementNS(SVGNS, 'rect')
    r.setAttribute('fill', fill)
    r.setAttribute('x', '-20000')
    r.setAttribute('y', '-20000')
    r.setAttribute('width', '40000')
    r.setAttribute('height', '40000')
    return r
  }
  root.appendChild(mkRect('url(#ed-grid-f)'))
  root.appendChild(mkRect('url(#ed-grid-b)'))

  const gl = document.createElementNS(SVGNS, 'g')
  gl.setAttribute('class', 'ed-guides')
  gl.setAttribute('pointer-events', 'none')
  /* 框选之后保留的"可拖动区域"：虚线框，纯提示（`pointer-events:none`）。
     它的几何由 `syncArm()` 按**当前选区包围盒**现算，所以拖动后自动跟着走。 */
  const armRect = document.createElementNS(SVGNS, 'rect')
  armRect.setAttribute('class', 'ed-arm')
  armRect.setAttribute('display', 'none')
  gl.appendChild(armRect)
  const mkLine = () => {
    const l = document.createElementNS(SVGNS, 'line')
    l.setAttribute('class', 'ed-guide')
    l.setAttribute('display', 'none')
    gl.appendChild(l)
    return l
  }
  const vLine = mkLine()
  const hLine = mkLine()

  svgEl.insertBefore(defs, svgEl.firstChild)
  /* 网格压在房间下面、参考线在最上层：背景 rect 是 svg 的第一个 rect。 */
  const bg = svgEl.querySelector('rect')
  if (bg && bg.parentNode === svgEl) bg.insertAdjacentElement('afterend', root)
  else svgEl.insertBefore(root, svgEl.firstChild)
  svgEl.appendChild(gl)

  ov = { root, fine, bold, vLine, hLine, armRect }
  syncGrid()
  syncArm()
}

/* 选区包围盒（SVG 坐标）。没有选区或没在"框选后拖动"状态时返回 null。
 *
 * 取位置时**先看 `dragPos`**（拖动中的目标位置），再退回 `nodeMap`（已落盘的）。
 * 只读 `nodeMap` 的话拖动过程中框会留在原地 —— 房间跟着 `<g transform>` 走了，
 * 框的几何却还是松手前的旧值（拖动只用 transform，不动 nodeMap，这是刻意的）。
 * `dragPos` 是同一张"房号 → 目标位置"表，连线 / 门点都按它算，框也照抄。 */
function selBoxSvg() {
  if (!ed.selection.length || !ed.scale) return null
  let x0 = Infinity
  let y0 = Infinity
  let x1 = -Infinity
  let y1 = -Infinity
  ed.selection.forEach((nm) => {
    const n = ed.nodeMap[nm]
    if (!n) return
    const p = dragPos.get(nm) || dragPos.get(String(nm).toUpperCase()) || n
    x0 = Math.min(x0, p.x)
    y0 = Math.min(y0, p.y)
    x1 = Math.max(x1, p.x + n.w)
    y1 = Math.max(y1, p.y + n.h)
  })
  if (!Number.isFinite(x0)) return null
  return { x: svgX(x0), y: svgY(y0), w: (x1 - x0) * ed.scale, h: (y1 - y0) * ed.scale }
}

/* 框选完把"下一次拖动"的手臂举起来：框内左键 = 继续整组拖动，框外 = 重新框选。 */
function syncArm() {
  if (!ov || !ov.armRect) return
  const b = armed.value ? selBoxSvg() : null
  if (!b) { ov.armRect.setAttribute('display', 'none'); return }
  const pad = 3
  ov.armRect.setAttribute('display', '')
  ov.armRect.setAttribute('x', (b.x - pad).toFixed(2))
  ov.armRect.setAttribute('y', (b.y - pad).toFixed(2))
  ov.armRect.setAttribute('width', (b.w + pad * 2).toFixed(2))
  ov.armRect.setAttribute('height', (b.h + pad * 2).toFixed(2))
}

function syncGrid() {
  if (!ov || !ed.scale) return
  if (!showGrid.value) { ov.root.style.display = 'none'; return }
  const grid = Number(ed.grid) > 0 ? Number(ed.grid) : 1
  const step = grid * ed.scale            // 1 格 = ? SVG 单位
  const k = screenPerSvg()                // 屏幕 1px = ? SVG 单位
  const stepPx = step / Math.max(1e-9, k) // 1 格 = ? 屏幕像素
  const boldPx = stepPx * 10
  if (boldPx < 4) { ov.root.style.display = 'none'; return }   // 连 10 格都挤不下，整层关掉
  ov.root.style.display = ''

  /* 分级按**屏幕间距**：≥9px 每格一条，4–9px 每 5 格，<4px 只剩 10 格的粗线。 */
  const n = stepPx >= 9 ? 1 : 5
  const fineOn = stepPx >= 4
  ov.fine.p.style.display = fineOn ? '' : 'none'

  /* 原点必须落在**布局坐标 0**（与 `snapToGrid` 的 `round(x/g)*g` 同源），
     否则格线和吸附点会差半格 —— 那种错位看起来像"吸附不准"，其实很挫。 */
  const x0 = ed.pad - (ed.origin[0] || 0) * ed.scale
  const y0 = ed.pad - (ed.origin[1] || 0) * ed.scale
  const put = (node, span, wPx) => {
    node.p.setAttribute('x', x0.toFixed(2))
    node.p.setAttribute('y', y0.toFixed(2))
    node.p.setAttribute('width', span.toFixed(2))
    node.p.setAttribute('height', span.toFixed(2))
    node.path.setAttribute('stroke-width', (wPx * k).toFixed(3))
    node.path.setAttribute('d', 'M' + span.toFixed(2) + ' 0L0 0L0 ' + span.toFixed(2))
  }
  put(ov.fine, step * n, 0.6)
  put(ov.bold, step * 10, 1.2)
}

/* 参考线：黄虚线。虚线周期按**屏幕像素**换算（6/4），所以任何缩放下看起来都一样密；
   也正因为如此，它不会在缩小时退化成"一串点"——真退化的话（线段本身短于 24px）
   才改实线，这条分支留在这里防以后改成"只画两房之间"。 */
function setGuides(bx, by) {
  if (!ov) return
  const k = screenPerSvg()
  const dash = (6 * k).toFixed(2) + ' ' + (4 * k).toFixed(2)
  const put = (ln, vertical, at) => {
    if (!at && at !== 0) { ln.setAttribute('display', 'none'); return }
    ln.removeAttribute('display')
    ln.setAttribute('stroke-dasharray', dash)
    ln.setAttribute('stroke-width', (1.2 * k).toFixed(2))
    if (vertical) {
      const x = svgX(at).toFixed(2)
      ln.setAttribute('x1', x)
      ln.setAttribute('x2', x)
      ln.setAttribute('y1', '-20000')
      ln.setAttribute('y2', '20000')
    } else {
      const y = svgY(at).toFixed(2)
      ln.setAttribute('y1', y)
      ln.setAttribute('y2', y)
      ln.setAttribute('x1', '-20000')
      ln.setAttribute('x2', '20000')
    }
  }
  put(ov.vLine, true, bx ? bx.at : null)
  put(ov.hLine, false, by ? by.at : null)
}

/* ---------------- 拖动时的连线预览 ----------------
 *
 * 后端重画一次 70–110 ms（布局缓存命中），拖动中每帧都请求会掉帧。
 * 但"房间动、线不动"看起来像线断了，所以拖动中前端自己重算相连的那几条（§B1.4）。
 * 公式在 `domain/linkGeom.js`，与 `svg.py` 的 `_ctrl_points` / `_cubic_d` 逐行对应，
 * 由 `web/test/parity/link.test.mjs` 守着（fixture 是后端函数自己算的）。
 *
 * 切段（室内/室外）不重算：拖动是瞬态，把该边的所有段合成"第一段显示整条、其余隐藏"，
 * 松手后端重画就恢复正确切段。代价是室内段的半透明在拖动中不体现。
 */
let touched = new Set()

/* 门点（管道口那些小方块）画在独立的 `<g class="doors">` 里，压在连线与房间之上，
   不是 `.rm` 的子节点 —— 所以 `translate` 房间分组时它不会跟着动。
   以前拖动后"管道口留在原地"就是这个原因。这里按 `data-door` 建索引，拖动时同步位移。 */
let doorIndex = new Map()
let doorsTouched = new Set()

function buildDoorIndex() {
  doorIndex = new Map()
  doorsTouched = new Set()
  if (!svgEl) return
  svgEl.querySelectorAll('rect[data-door]').forEach((el) => {
    const nm = String(el.getAttribute('data-door') || '').toUpperCase()
    if (!nm) return
    let arr = doorIndex.get(nm)
    if (!arr) { arr = []; doorIndex.set(nm, arr) }
    arr.push({
      el,
      x0: Number(el.getAttribute('x')) || 0,
      y0: Number(el.getAttribute('y')) || 0
    })
  })
}

function updateDoors(name) {
  const key = String(name).toUpperCase()
  const list = doorIndex.get(key)
  if (!list || !list.length) return
  const dxy = dxyOf(key)
  if (!dxy[0] && !dxy[1]) return
  list.forEach((d) => {
    d.el.setAttribute('x', (d.x0 + dxy[0]).toFixed(2))
    d.el.setAttribute('y', (d.y0 + dxy[1]).toFixed(2))
    doorsTouched.add(d)
  })
}

function restoreDoors() {
  doorsTouched.forEach((d) => {
    d.el.setAttribute('x', d.x0.toFixed(2))
    d.el.setAttribute('y', d.y0.toFixed(2))
  })
  doorsTouched = new Set()
}

function buildLinkIndex() {
  linkIndex = new Map()
  touched = new Set()
  if (!svgEl) return
  const paths = svgEl.querySelectorAll('path.ln[data-a]')
  for (let i = 0; i < paths.length; i++) {
    const el = paths[i]
    const a = String(el.getAttribute('data-a') || '').toUpperCase()
    const b = String(el.getAttribute('data-b') || '').toUpperCase()
    if (!a || !b) continue
    const key = a + '|' + b
    const add = (nm) => {
      let rec = linkIndex.get(nm)
      if (!rec) { rec = new Map(); linkIndex.set(nm, rec) }
      let g = rec.get(key)
      if (!g) {
        g = { a, b, primary: null, extras: [], pa: null, pb: null, d0: '', op0: null }
        rec.set(key, g)
      }
      const ends = el.getAttribute('data-pa')
      if (ends && !g.primary) {
        g.primary = el
        g.pa = String(el.getAttribute('data-pa')).split(',').map(Number)
        g.pb = String(el.getAttribute('data-pb')).split(',').map(Number)
        g.d0 = el.getAttribute('d') || ''
        g.op0 = el.getAttribute('display')
      } else if (el !== g.primary) {
        g.extras.push(el)
      }
    }
    add(a)
    add(b)
  }
}

/* 拖动中的位移（SVG 像素）：只认 `dragPos`，不再由调用方传坐标 ——
   批量拖动时一条边的两端可能都在动，靠参数传单侧会算错。 */
function dxyOf(nm) {
  const n = ed.nodeMap[String(nm).toUpperCase()]
  const p = dragPos.get(String(nm).toUpperCase())
  if (!n || !p) return [0, 0]
  return [(p.x - n.x) * ed.scale, (p.y - n.y) * ed.scale]
}

function rectOf(nm) {
  const key = String(nm).toUpperCase()
  const n = ed.nodeMap[key]
  if (!n) return null
  const p = dragPos.get(key) || n
  return [svgX(p.x), svgY(p.y), n.w * ed.scale, n.h * ed.scale]
}

function updateLinks(name) {
  if (!ed.scale) return
  const key = String(name).toUpperCase()
  const rec = linkIndex.get(key)
  if (!rec) return
  rec.forEach((g) => {
    if (!g.primary) return
    const da = dxyOf(g.a)
    const db = dxyOf(g.b)
    const pa = [g.pa[0] + da[0], g.pa[1] + da[1]]
    const pb = [g.pb[0] + db[0], g.pb[1] + db[1]]
    const ra = rectOf(g.a)
    const rb = rectOf(g.b)
    if (!ra || !rb) return
    g.primary.setAttribute('d', cubicD(ctrlPoints(pa, pb, ra, rb, ed.curve, ed.scale)))
    g.extras.forEach((e) => e.setAttribute('display', 'none'))
    touched.add(g)
  })
}

function restoreLinks() {
  touched.forEach((g) => {
    if (!g.primary) return
    if (g.d0) g.primary.setAttribute('d', g.d0)
    if (g.op0 === null) g.primary.removeAttribute('display')
    else g.primary.setAttribute('display', g.op0)
    g.extras.forEach((e) => e.removeAttribute('display'))
  })
  touched = new Set()
}

function fit() {
  if (!svgEl || !W || !H) return
  const s = stageSize()
  const k = Math.min(s.w / W, s.h / H)
  const w = s.w / k
  const h = s.h / k
  baseW = refBaseW() || w
  vb = { x: (W - w) / 2, y: (H - h) / 2, w, h }
  applyVB()
}

/* 背景取色要打在**编辑器这张** SVG 上：`map.applyBgDom()` 只改每间房 `<g>` 的两个
   CSS 变量，0 请求。传 `currentBg()` 而不是让 store 读配置，是因为面板里可能正在
   拖取色器（还没落盘），读配置会拿到上一版，表现为"拖了没反应"。 */
function applyEditorBg() {
  if (!svgEl) return
  const ov = colorsRef.value ? colorsRef.value.currentBg() : null
  map.applyBgDom(svgEl, ov)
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

function zoomBtn(act) {
  if (act === 'fit') { fit(); return }
  const s = stageSize()
  zoomAt(s.w / 2, s.h / 2, act === 'in' ? 1.45 : 1 / 1.45)
}

/* 焦点：居中并适度放大（不追求铺满，摆位时上下文很重要） */
function focusRoom(name) {
  const n = ed.nodeMap[String(name || '').toUpperCase()]
  if (!n || !svgEl) return false
  const s = stageSize()
  const cx = (n.x + n.w / 2) * ed.scale
  const cy = (n.y + n.h / 2) * ed.scale
  const cw = Math.max(n.w * ed.scale * 3.2, W / 26)
  const ch = cw * (s.h / s.w)
  vb = { x: cx - cw / 2, y: cy - ch / 2, w: cw, h: ch }
  applyVB()
  return true
}

/* ---------------- 采纳新 SVG ---------------- */

function paintMarks() {
  if (!svgEl) return
  const hid = ed.hiddenSet
  const sel = ed.selSet
  roomEls.forEach((g, nm) => {
    g.classList.toggle('is-hidden', !!hid[nm])
    g.classList.toggle('is-edited', !!ed.userRooms[nm])
    g.classList.toggle('is-sel', !!sel[nm])
  })
  /* 文字选中态走 class（`.it.is-sel .it-hit` 描边）：零额外几何，
     拖动时 `<g transform>` 一动，选中框自然跟着走。 */
  itemEls.forEach((g, id) => {
    g.classList.toggle('is-sel', id === ed.selectedItem)
    g.classList.toggle('is-warn', ed.itemWarn.indexOf(id) >= 0)
    /* 锚房间被勾掉（编辑器里仍画着它，只是淡了）：文字**不删**、也跟着淡。
       为什么不直接不画：编辑器必须能把它点回来；真正的"不画"发生在普通地图上
       —— 那边锚房间根本不在布局里，后端按 `itemsHidden` 计数后跳过。 */
    const it = ed.itemById(id)
    const an = it ? String(it.anchor || '').toUpperCase() : ''
    g.classList.toggle('is-muted', !!an && !!hid[an])
  })
  syncArm()
}

/* 建文字索引：`<g class="it" data-item>` + 落点（layout）。
   落点每张图重算一次（条目数量级是几十，不是几百），拖动时直接用。 */
function buildItemIndex() {
  itemEls = new Map()
  itemSpots = new Map()
  if (!svgEl) return
  svgEl.querySelectorAll('g.it[data-item]').forEach((g) => {
    itemEls.set(String(g.getAttribute('data-item') || ''), g)
  })
  const rects = {}
  ed.nodes.forEach((n) => { rects[n.name] = [n.x, n.y, n.w, n.h] })
  if (!ed.scale) return
  const res = locateAll(ed.items, rects, ed.scale)
  res.spots.forEach((sp) => { itemSpots.set(sp.id, sp) })
}

function adoptSvg(keep) {
  if (!stage.value) return
  const el = stage.value.querySelector('svg')
  if (!el) return
  el.classList.add('ed-svg')
  svgEl = el
  /* 新图已把旧 DOM 整个换掉（拖动残留的 `transform` 随之消失），
     拖动位移表也要作废 —— 否则虚线框会拿上一次拖动的偏移去算 `nodeMap` 里的新坐标。 */
  dragPos = new Map()
  W = ed.w || Number(el.getAttribute('data-w')) || 1
  H = ed.h || Number(el.getAttribute('data-h')) || 1
  ZW = Number(el.getAttribute('data-zw')) || W
  ZH = Number(el.getAttribute('data-zh')) || H
  roomEls = new Map()
  const nodes = el.querySelectorAll('.rm[data-room]')
  for (let i = 0; i < nodes.length; i++) {
    roomEls.set(String(nodes[i].getAttribute('data-room') || '').toUpperCase(), nodes[i])
  }
  if (keep && baseW) {
    baseW = refBaseW() || baseW      // 只更新百分比的分母，视口保持不动
    applyVB()
  } else fit()
  /* 换了一张新 SVG：覆盖层与索引都跟着重建（旧 DOM 已随 v-html 消失）。
     `paintMarks()` **必须**在 `buildItemIndex()` 之后 —— 它给文字打选中/淡出标记，
     而换图之后 `itemEls` 里还指着上一张 DOM 的节点（改它们的 class 没有任何效果）。 */
  buildOverlay()
  buildLinkIndex()
  buildDoorIndex()
  buildItemIndex()
  paintMarks()
  /* 新 SVG 里没有面板上"还没落盘"的背景覆盖（后端只认配置），补一次；
     否则拖完房间一重画，刚调好的底色就跳回自动。 */
  applyEditorBg()
}

watch(() => ed.seq, async () => {
  await nextTick()
  adoptSvg(ed.keepView)
})

watch(() => [ed.selected, ed.selection, ed.selectedItem, ed.hiddenList, ed.userRooms], () => {
  if (armed.value && !ed.selection.length) armed.value = false
  paintMarks()
})

watch(() => ed.active, async (on) => {
  if (on) {
    await nextTick()
    adoptSvg(false)
  }
})

watch(() => ed.grid, (v) => {
  if (Number(v) > 0) gridInput.value = Number(v)
  syncGrid()
}, { immediate: true })

watch(showGrid, () => syncGrid())

/* 编辑器里的「来源条」仍是 `map` 的那一份：切来源会重建房间集并重取普通地图。
   这里跟着重取一次自己的图，否则会出现「来源条变了、编辑器还是旧房间集」。 */
let srcTimer = 0
watch(() => map.svgSeq, () => {
  if (!ed.active || !ed.svg) return
  if (srcTimer) clearTimeout(srcTimer)
  srcTimer = setTimeout(() => {
    srcTimer = 0
    if (ed.active) ed.render(true)
  }, 260)
})

/* ---------------- 吸附 ---------------- */

/* 返回 { x, y, bx, by } —— 坐标是**布局单位**的左上角。
 * `skip` 是要排除的房号集合：单间拖动时是被拖的那间，批量拖动时是**整个选区**
 * （否则组内邻居会互相吸，一松手就粘成一堆）。
 * `w / h` 传的也是被对齐的那块**包围盒**的宽高 —— 批量拖动吸的是选区包围盒，
 * 不是某一间房的边。 */
function snap(skip, x, y, w, h) {
  const tol = SNAP_PX * layoutPerScreen()
  const g = Number(ed.grid) > 0 ? Number(ed.grid) : 0
  const selfX = [x, x + w / 2, x + w]
  const selfY = [y, y + h / 2, y + h]
  const skipSet = skip || null

  let bx = null       /* { d, at } */
  let by = null
  for (let i = 0; i < ed.nodes.length; i++) {
    const o = ed.nodes[i]
    if (skipSet && skipSet[o.name]) continue
    const ox = [o.x, o.x + o.w / 2, o.x + o.w]
    const oy = [o.y, o.y + o.h / 2, o.y + o.h]
    for (let a = 0; a < selfX.length; a++) {
      for (let b = 0; b < ox.length; b++) {
        const d = ox[b] - selfX[a]
        if (Math.abs(d) <= tol && (!bx || Math.abs(d) < Math.abs(bx.d))) bx = { d, at: ox[b] }
      }
    }
    for (let a = 0; a < selfY.length; a++) {
      for (let b = 0; b < oy.length; b++) {
        const d = oy[b] - selfY[a]
        if (Math.abs(d) <= tol && (!by || Math.abs(d) < Math.abs(by.d))) by = { d, at: oy[b] }
      }
    }
  }

  /* 整格吸附：对齐左上角。与对象吸附都给位移时，取绝对值更小的那个
     （为了对齐邻居而跳一整格，手感会很糟）。 */
  let gx = null
  let gy = null
  if (g > 0) {
    gx = { d: Math.round(x / g) * g - x, at: Math.round(x / g) * g }
    gy = { d: Math.round(y / g) * g - y, at: Math.round(y / g) * g }
  }

  const pick = (a, b) => {
    if (!a) return b
    if (!b) return a
    return Math.abs(a.d) <= Math.abs(b.d) ? a : b
  }
  const cx = pick(bx, gx)
  const cy = pick(by, gy)
  const nx = x + (cx ? cx.d : 0)
  const ny = y + (cy ? cy.d : 0)

  /* 参考线只回**布局单位**的目标坐标，屏幕换算交给 `setGuides`（画进 SVG）。
     以前这里做了一次 `getBoundingClientRect()` 反推，正是错位的来源。 */
  return { x: nx, y: ny, bx: bx || null, by: by || null }
}

/* ---------------- 鼠标 ---------------- */

function onWheel(ev) {
  if (!svgEl || !ev.deltaY) return
  ev.preventDefault()
  const b = stage.value.getBoundingClientRect()
  zoomAt(ev.clientX - b.left, ev.clientY - b.top, Math.pow(1.0022, -ev.deltaY))
}

function roomAt(target) {
  let t = target
  while (t && t !== stage.value) {
    if (t.getAttribute && t.getAttribute('data-room')) {
      return String(t.getAttribute('data-room')).toUpperCase()
    }
    t = t.parentNode
  }
  return ''
}

/* ---------------- 文本框 / 地名（P3） ----------------
 *
 * 三条分工，与后端 `regmap/items.py` 对齐（公式在 `domain/itemGeom.js`，有对拍）：
 *   · **落点**由 store 里的数据算（`itemSpots`），不读 DOM；
 *   · **拖动**只改 `<g transform>`（零请求），松手才写成显式的 `dx/dy`；
 *   · 写成显式之后后端就**不再避让**，所以"还原成自动落位"是一个独立动作（`autoItem`）。
 */

function itemAt(target) {
  let t = target
  while (t && t !== stage.value) {
    if (t.getAttribute && t.getAttribute('data-item')) {
      return String(t.getAttribute('data-item'))
    }
    t = t.parentNode
  }
  return ''
}

/* 点在哪条边外面最近 —— 新建"绑房间的注释"时用它定 side（人不会想再选一次）。 */
function nearestSide(n, lx, ly) {
  const d = [
    ['top', Math.abs(ly - n.y)],
    ['bottom', Math.abs(ly - (n.y + n.h))],
    ['left', Math.abs(lx - n.x)],
    ['right', Math.abs(lx - (n.x + n.w))]
  ]
  d.sort((a, b) => a[1] - b[1])
  return d[0][0]
}

/* 屏幕点 → 布局坐标（与 `svgX/svgY` 互为逆运算）。 */
function layoutPoint(ev) {
  const p = svgPoint(ev)
  return {
    x: (p.x - ed.pad) / Math.max(1e-9, ed.scale) + (ed.origin[0] || 0),
    y: (p.y - ed.pad) / Math.max(1e-9, ed.scale) + (ed.origin[1] || 0)
  }
}

function startItemDrag(ev, id) {
  const it = ed.itemById(id)
  if (!it) return
  const sp = itemSpots.get(id)
  const anchor = String(it.anchor || '').trim().toUpperCase()
  const rect = anchor ? ed.nodeMap[anchor] : null
  const base = rect ? baseOf([rect.x, rect.y, rect.w, rect.h], it.side || 'top') : null
  itemDrag = {
    id,
    el: itemEls.get(id),
    sx: ev.clientX,
    sy: ev.clientY,
    /* 起点位置：自动落位的条目**没有** dx/dy，但它现在确实画在某处（扫出来的空位）。
       拿 `sp.x/sp.y` 当起点，松手时反解成显式偏移 —— 直接按 dx=0 起算会跳一下。 */
    x0: sp ? sp.x : (Number(it.dx) || 0),
    y0: sp ? sp.y : (Number(it.dy) || 0),
    base,
    dx: 0,
    dy: 0,
    moved: false
  }
}

function moveItemDrag(ev) {
  const d = itemDrag
  if (!d) return
  const dx = ev.clientX - d.sx
  const dy = ev.clientY - d.sy
  if (!d.moved && Math.abs(dx) + Math.abs(dy) < DRAG_MIN) return
  d.moved = true
  const per = layoutPerScreen()
  d.dx = dx * per
  d.dy = dy * per
  const it = ed.itemById(d.id)
  dragging.value = it ? String(it.text || '').slice(0, 24) : d.id
  if (d.el) {
    d.el.setAttribute('transform',
      'translate(' + (d.dx * ed.scale).toFixed(2) + ' ' + (d.dy * ed.scale).toFixed(2) + ')')
  }
}

function endItemDrag() {
  const d = itemDrag
  itemDrag = null
  dragging.value = ''
  if (!d) return
  if (!d.moved || (Math.abs(d.dx) < 1e-6 && Math.abs(d.dy) < 1e-6)) {
    if (d.el) d.el.removeAttribute('transform')
    return
  }
  const nx = d.x0 + d.dx
  const ny = d.y0 + d.dy
  /* 有锚点就存**相对锚房间**的偏移；自由文本存绝对坐标。
     这里算出来的 dx/dy 与后端 `place()` 的读法必须一致（对拍守着）。 */
  const ndx = d.base ? nx - d.base.x : nx
  const ndy = d.base ? ny - d.base.y : ny
  /* 与房间拖动同一条纪律：**不**先摘 transform，等新图替换 DOM（否则会弹回原位再跳过来）。 */
  const job = ed.moveItem(d.id, ndx, ndy)
  Promise.resolve(job).then((ok) => {
    if (ok !== false) return
    if (d.el) d.el.removeAttribute('transform')
  })
}

const itemTextEl = ref(null)

/* 新建：点在房间上就绑房间（自动挑最近的边），点空白就是自由文本框。 */
async function createItemAt(ev) {
  const p = layoutPoint(ev)
  const nm = roomAt(ev.target)
  let id = ''
  if (nm && ed.nodeMap[nm]) {
    const n = ed.nodeMap[nm]
    id = await ed.addItem({
      kind: 'text', text: '文字', anchor: nm, side: nearestSide(n, p.x, p.y)
    })
  } else {
    id = await ed.addItem({ kind: 'text', text: '文字', anchor: null, dx: p.x, dy: p.y })
  }
  await nextTick()
  if (itemTextEl.value) {
    itemTextEl.value.focus()
    itemTextEl.value.select()
  }
  return id
}

/* ---------------- 选区 / 拖动（B2：工具 + 多选） ---------------- */

function dragSet(names) {
  const s = {}
  ;(names || []).forEach((n) => { s[n] = true })
  return s
}

/* client → SVG 用户坐标。viewBox 的宽高比**始终**等于舞台宽高比
   （`fit()` 与 `zoomAt()` 都按 stage 的 s.h/s.w 算），所以线性映射就够，
   不需要 `getScreenCTM()`，也不碰 CSS 变换。 */
function svgPoint(ev) {
  const r = svgEl.getBoundingClientRect()
  const kx = r.width ? (ev.clientX - r.left) / r.width : 0
  const ky = r.height ? (ev.clientY - r.top) / r.height : 0
  return { x: vb.x + kx * vb.w, y: vb.y + ky * vb.h }
}

function startMarquee(ev, mode) {
  const p = svgPoint(ev)
  const el = document.createElementNS(SVGNS, 'rect')
  el.setAttribute('class', 'ed-marquee')
  el.setAttribute('x', p.x.toFixed(2))
  el.setAttribute('y', p.y.toFixed(2))
  el.setAttribute('width', '0')
  el.setAttribute('height', '0')
  /* 挂在 SVG 最后，压在所有房间与连线上；换图时随旧 DOM 一起消失 */
  svgEl.appendChild(el)
  marq = { x0: p.x, y0: p.y, el, mode: mode || '' }
}

function moveMarquee(ev) {
  if (!marq) return
  const p = svgPoint(ev)
  const x = Math.min(marq.x0, p.x)
  const y = Math.min(marq.y0, p.y)
  marq.el.setAttribute('x', x.toFixed(2))
  marq.el.setAttribute('y', y.toFixed(2))
  marq.el.setAttribute('width', Math.abs(p.x - marq.x0).toFixed(2))
  marq.el.setAttribute('height', Math.abs(p.y - marq.y0).toFixed(2))
}

/* 松手结算：**相交即选中**（严格不等，擦边 0 面积不算）。
   返回命中的房号，给回归脚本读。 */
function endMarquee() {
  if (!marq) return []
  const m = marq
  marq = null
  const x = Number(m.el.getAttribute('x'))
  const y = Number(m.el.getAttribute('y'))
  const w = Number(m.el.getAttribute('width'))
  const h = Number(m.el.getAttribute('height'))
  if (m.el.parentNode) m.el.parentNode.removeChild(m.el)
  if (w < 0.4 && h < 0.4) {          /* 点了一下没拖动：等同点空白 */
    if (!m.mode) ed.setSelected('')
    armed.value = false
    syncArm()
    return []
  }
  /* 框是**SVG 坐标**，房间是**布局单位** —— 先换算再比，别直接拿两组数比
     （第一版就是直接比的，结果永远选不中任何东西）。 */
  const lx = (x - ed.pad) / ed.scale + (ed.origin[0] || 0)
  const ly = (y - ed.pad) / ed.scale + (ed.origin[1] || 0)
  const lw = w / ed.scale
  const lh = h / ed.scale
  const hits = []
  ed.nodes.forEach((n) => {
    if (n.x < lx + lw && lx < n.x + n.w && n.y < ly + lh && ly < n.y + n.h) hits.push(n.name)
  })
  if (hits.length || !m.mode) ed.selectMany(hits, m.mode)
  /* 框到东西才"举手"：下一次左键在框内直接拖动。空框等于取消。 */
  armed.value = hits.length > 0
  syncArm()
  return hits
}

/* 这次按下是否落在"举手"的框内（含 3 SVG 单位的余量，与虚线框一致）。 */
function insideArm(ev) {
  const b = selBoxSvg()
  if (!b) return false
  const p = svgPoint(ev)
  return p.x >= b.x - 3 && p.x <= b.x + b.w + 3 &&
         p.y >= b.y - 3 && p.y <= b.y + b.h + 3
}

function startDrag(ev, nm, group) {
  /* 拖的是"已在选区里的一间"就整组走；`group` 由调用方显式给（框内直接拖）时优先。 */
  const names = group && group.length
    ? group.slice()
    : ((ed.selection.length > 1 && ed.selSet[nm]) ? ed.selection.slice() : [nm])
  const start = new Map()
  let x0 = Infinity
  let y0 = Infinity
  let x1 = -Infinity
  let y1 = -Infinity
  names.forEach((k) => {
    const n = ed.nodeMap[k]
    if (!n) return
    start.set(k, { x: n.x, y: n.y })
    x0 = Math.min(x0, n.x)
    y0 = Math.min(y0, n.y)
    x1 = Math.max(x1, n.x + n.w)
    y1 = Math.max(y1, n.y + n.h)
  })
  if (!start.size) return
  dragPos = new Map()
  const b = stage.value.getBoundingClientRect()
  drag = {
    names,
    main: nm,
    start,
    skip: dragSet(names),
    bbox: { x: x0, y: y0, w: x1 - x0, h: y1 - y0 },
    sx: ev.clientX,
    sy: ev.clientY,
    bx: b.left,
    by: b.top,
    dx: 0,
    dy: 0,
    moved: false
  }
}

function onDown(ev) {
  if (!svgEl) return
  /* 覆盖层（批量条 / 缩放条）上的按下**不能**当画板处理：
     批量条的按钮在 `.ed-stage` 里边，mousedown 会冒泡上来，
     于是点「上对齐」先把选区清空了，click 时已经没东西可对齐（实测：点了没反应）。 */
  const t = ev.target
  if (t && t.closest && t.closest('.ed-batch, .ed-zoom')) return
  /* 右键 / 中键**永远**是平移，与当前工具无关（这条是硬约定，别改） */
  if (ev.button === 2 || ev.button === 1) {
    ev.preventDefault()
    pan = { sx: ev.clientX, sy: ev.clientY, moved: false }
    return
  }
  if (ev.button !== 0) return

  const mode = ev.shiftKey ? 'add' : (ev.altKey ? 'sub' : '')
  if (tool.value === 'hand') {
    ev.preventDefault()
    pan = { sx: ev.clientX, sy: ev.clientY, moved: false }
    return
  }

  /* 文字优先于房间：一条地名常常压在房间边缘上，先判房间就永远拖不动它。 */
  const iid = itemAt(ev.target)
  if (iid) {
    ev.preventDefault()
    ed.selectItem(iid)
    startItemDrag(ev, iid)
    return
  }
  if (tool.value === 'text') {
    ev.preventDefault()
    createItemAt(ev)
    return
  }

  const nm = roomAt(ev.target)

  if (tool.value === 'marquee') {
    ev.preventDefault()
    /* 框完之后"手臂还举着"：落在框内（选区包围盒）就是**继续拖这组**，
       落在框外才退回框选 —— 这是作者要的手感，不需要先点中某一间房。 */
    if (armed.value && !mode && insideArm(ev)) {
      if (ed.selection.length) {
        startDrag(ev, ed.selection[0], ed.selection)
      }
      return
    }
    armed.value = false
    syncArm()
    /* 选框工具：在任何地方按下都开始框选（包括按在房间上）——
       移动是「移动工具」的职责，混在一起会让人不敢下笔。 */
    if (!mode) ed.setSelected('')
    startMarquee(ev, mode)
    return
  }

  if (!nm) {
    if (!mode && ed.selection.length) ed.setSelected('')
    return
  }
  ev.preventDefault()
  if (mode) {
    ed.setSelected(nm, mode)
    return
  }
  if (!ed.selSet[nm]) ed.setSelected(nm)
  const n = ed.nodeMap[nm]
  if (n) startDrag(ev, nm)
}

function onMove(ev) {
  if (pan) {
    const dx = ev.clientX - pan.sx
    const dy = ev.clientY - pan.sy
    if (!pan.moved && Math.abs(dx) + Math.abs(dy) < DRAG_MIN) return
    pan.moved = true
    if (stage.value) stage.value.classList.add('panning')
    const s = stageSize()
    vb.x -= dx / s.w * vb.w
    vb.y -= dy / s.h * vb.h
    pan.sx = ev.clientX
    pan.sy = ev.clientY
    applyVB()
    return
  }
  if (marq) { moveMarquee(ev); return }
  if (itemDrag) { moveItemDrag(ev); return }
  if (!drag) return

  const dx = ev.clientX - drag.sx
  const dy = ev.clientY - drag.sy
  if (!drag.moved && Math.abs(dx) + Math.abs(dy) < DRAG_MIN) return
  drag.moved = true
  dragging.value = drag.names.length > 1 ? ('拖动 ' + drag.names.length + ' 间') : drag.main

  const per = layoutPerScreen()
  /* 吸附的对象是**选区包围盒**（单间时就是它自己） */
  const rawX = drag.bbox.x + dx * per
  const rawY = drag.bbox.y + dy * per
  const sn = snap(drag.skip, rawX, rawY, drag.bbox.w, drag.bbox.h)
  drag.dx = sn.x - drag.bbox.x
  drag.dy = sn.y - drag.bbox.y

  dragPos = new Map()
  drag.names.forEach((k) => {
    const s = drag.start.get(k)
    if (!s) return
    const px = s.x + drag.dx
    const py = s.y + drag.dy
    dragPos.set(k, { x: px, y: py })
    const g = roomEls.get(k)
    if (!g) return
    const tx = (px - s.x) * ed.scale
    const ty = (py - s.y) * ed.scale
    g.setAttribute('transform', 'translate(' + tx.toFixed(2) + ' ' + ty.toFixed(2) + ')')
  })
  setGuides(sn.bx, sn.by)
  /* 虚框跟着选区走：`dragPos` 刚在这一帧更新完，这里同步一次包围盒。
     与黄虚线不同，它不需要吸附信息，纯几何 —— 但同样**每帧**都要重算。 */
  syncArm()
  drag.names.forEach((k) => {
    updateLinks(k)
    updateDoors(k)
  })
}

function clearPreview(d) {
  const g0 = d || drag
  if (!g0) return
  g0.names.forEach((k) => {
    const g = roomEls.get(k)
    if (g) g.removeAttribute('transform')
  })
  dragPos = new Map()
  restoreLinks()
  restoreDoors()
}

function onUp() {
  if (stage.value) stage.value.classList.remove('panning')
  if (marq) { endMarquee(); return }
  if (itemDrag) { endItemDrag(); pan = null; return }
  setGuides(null, null)
  dragging.value = ''
  const d = drag
  drag = null
  pan = null
  if (!d || !d.moved) { clearPreview(d); return }

  /* 吸附把它拉回原点：没真动，别写盘 */
  if (Math.abs(d.dx) < 1e-6 && Math.abs(d.dy) < 1e-6) { clearPreview(d); return }

  const pos = {}
  d.names.forEach((k) => {
    const s = d.start.get(k)
    if (s) pos[k] = { x: s.x + d.dx, y: s.y + d.dy }
  })

  /* ⚠️ 这里**不能**先把 `transform` 摘掉再等后端重画：
     摘掉的那一瞬间房间会弹回原位，而新图要 70–110 ms 才到 ——
     中间这段就是"拖完闪一下、从原位置跳到新位置"。
     正确做法是**让预览状态一直保持**，直到新 SVG 把整个 DOM 替换掉（那一帧就是终态）。
     只有写盘失败时才退回原位（图不能骗人）。 */
  const job = d.names.length === 1
    ? ed.moveRoom(d.names[0], pos[d.names[0]].x, pos[d.names[0]].y)
    : ed.applyPositions(pos)      /* 多条记录、一次写盘、一次重画 */
  job.then((ok) => {
    if (ok !== false) return
    d.names.forEach((k) => {
      const g = roomEls.get(k)
      if (g) g.removeAttribute('transform')
    })
    dragPos = new Map()
    restoreLinks()
    restoreDoors()
    /* 写盘失败退回原位时，虚线框也得一起退 —— 它读的是 `dragPos`，
       这里刚清空，不补一次 `syncArm()` 的话框会停在拖动中的位置（图不能骗人）。 */
    syncArm()
  })
}

async function onDblClick(ev) {
  const t = ev.target
  if (t && t.closest && t.closest('.ed-batch, .ed-zoom')) return
  const iid = itemAt(ev.target)
  if (iid) {
    ed.selectItem(iid)
    await nextTick()
    if (itemTextEl.value) {
      itemTextEl.value.focus()
      itemTextEl.value.select()
    }
    return
  }
  if (roomAt(ev.target)) return
  fit()
}

function onResize() {
  if (baseW && Math.abs(vb.w - baseW) < 0.5) fit()
}

/* 拖右栏分隔条不触发 window.resize —— 画布变窄后 viewBox 必须跟着重算，
   否则右侧会露一条黑边（与 MapStage 同一个理由）。 */
let ro = null

/* ---------------- 文本框 / 地名：侧栏（P3） ---------------- */

const itemsOpen = ref(false)
const itemSel = computed(() => (ed.selectedItem ? ed.itemById(ed.selectedItem) : null))
/* 子区域下拉：从房间的 `sub` 去重（`render()` 里保留了这个字段，见 store 注释）。 */
const subOptions = computed(() => {
  const seen = {}
  const out = []
  ed.nodes.forEach((x) => {
    const sub = String(x.sub || '')
    if (sub && !seen[sub]) { seen[sub] = 1; out.push(sub) }
  })
  return out.sort((a, b) => a.localeCompare(b))
})
const itemHasOffset = computed(() => {
  const it = itemSel.value
  return !!it && (('dx' in it) || ('dy' in it))
})
const itemSizeVal = computed(() => {
  const it = itemSel.value
  if (!it) return 0
  return Number(it.size) || (it.kind === 'subLabel' ? 13 : 12)
})

function pickItem(id) {
  itemsOpen.value = true
  ed.selectItem(id)
}

/* 表单改动一律走这里：`undefined` 表示"删掉这个字段"（回到缺省语义）。 */
function applyItem(patch) {
  if (!itemSel.value) return false
  return ed.updateItem(itemSel.value.id, patch)
}

/* 换锚房间：切到自由位置时要**带上当前落点**，否则文字会跳到画布原点。
   切回绑房间则顺手清掉偏移 —— 回到自动落位是最符合直觉的起点。 */
function applyAnchor(name) {
  const it = itemSel.value
  if (!it) return
  const nm = String(name || '').trim().toUpperCase()
  if (!nm) {
    const sp = itemSpots.get(it.id)
    return ed.updateItem(it.id, {
      anchor: undefined, dx: sp ? sp.x : (Number(it.dx) || 0),
      dy: sp ? sp.y : (Number(it.dy) || 0)
    })
  }
  return ed.updateItem(it.id, { anchor: nm, dx: undefined, dy: undefined })
}

async function addFreeItem(kind) {
  itemsOpen.value = true
  if (kind === 'subLabel') return addSubLabel()
  /* 放在当前视口中心：放画布原点多半在屏幕外，人会以为"没加上"。 */
  const s = stageSize()
  const lx = (vb.x + vb.w / 2 - ed.pad) / Math.max(1e-9, ed.scale) + (ed.origin[0] || 0)
  const ly = (vb.y + vb.h / 2 - ed.pad) / Math.max(1e-9, ed.scale) + (ed.origin[1] || 0)
  const id = await ed.addItem({ kind: 'text', text: '文字', anchor: null, dx: lx, dy: ly })
  await nextTick()
  if (itemTextEl.value) { itemTextEl.value.focus(); itemTextEl.value.select() }
  return id
}

/* 地名：子区域名 + 锚到该子区域的第一间房（`side: top`）。
   数据里有子区域才知道锚谁；没有就直说，别造一个空地名。 */
async function addSubLabel() {
  const subs = subOptions.value
  if (!subs.length) {
    ui.showToast('这个区域没有子区域数据，先用「+ 文本框」')
    return ''
  }
  const sub = (itemSel.value && itemSel.value.sub) || subs[0]
  const host = ed.nodes.find((x) => String(x.sub || '') === sub)
  if (!host) {
    ui.showToast('没找到属于「' + sub + '」的房间')
    return ''
  }
  const id = await ed.addItem({
    kind: 'subLabel', sub, text: sub, anchor: host.name, side: 'top'
  })
  await nextTick()
  if (itemTextEl.value) { itemTextEl.value.focus(); itemTextEl.value.select() }
  return id
}

/* ---------------- 侧栏动作 ---------------- */

function applyGrid() {
  const v = Number(gridInput.value)
  if (!ed.setGrid(v)) {
    ui.showToast('网格要在 0.1–20 之间')
    gridInput.value = ed.grid
    return
  }
  ed.commit()
}

async function doUndo() { await ed.undoStep() }
async function doRedo() { await ed.redoStep() }

/* ---------------- 批量操作（B2：选中 ≥2 间时可用） ----------------
 * 几何算在 store 里（`alignSelection` / `distributeSelection`），
 * 这里只负责确认与调用 —— 同一套逻辑不写两遍，回归脚本也能直接打 store。
 */

function doAlign(kind) {
  return ed.alignSelection(kind)
}

function doDistribute(axis) {
  return ed.distributeSelection(axis)
}

function doBatchHidden(on) {
  const list = ed.selection.slice()
  const keep = list.filter((nm) => !isGate(nm))
  const skip = list.length - keep.length
  if (skip) ui.showToast('门始终显示（清单里单列），已跳过 ' + skip + ' 座')
  if (!keep.length) return false
  return ed.setHiddenMany(keep, on)
}

function doBatchReset() {
  ui.confirm({
    title: '还原这 ' + ed.selection.length + ' 间',
    text: '把这些房间的人工位置 / 显隐丢掉，回到算法或随包层的状态？',
    okText: '还原',
    onOk: () => ed.resetMany(ed.selection)
  })
}

/* 批量「标可达 / 取消可达」（P5）。只改显示，不动分母 —— 界面上必须让人看得见
   这句话，否则"标了可达百分比没变"会被当成 bug 报上来。 */
function doBatchReach(on) {
  const list = ed.selection.slice()
  return ed.setReachMany(list, !!on)
}

/* ---------------- 快捷键 ---------------- */

const KEY_TOOL = { v: 'move', m: 'marquee', h: 'hand', t: 'text' }

function onKey(ev) {
  if (!ed.active) return
  const tag = String((ev.target && ev.target.tagName) || '').toLowerCase()
  const inField = tag === 'input' || tag === 'textarea' || tag === 'select'
  const mod = ev.ctrlKey || ev.metaKey
  const k = String(ev.key || '').toLowerCase()

  /* Ctrl/Cmd + Z / Y / S。
     `S` 在输入框里也要拦（浏览器另存为对话框会盖住整个编辑器）；
     `Z/Y` 在输入框里**不拦** —— 那里用户要撤的是刚打的字，交给浏览器原生撤销。 */
  if (mod && !ev.altKey) {
    if (k === 's') { ev.preventDefault(); doSave(); return }
    if (inField) return
    if (k === 'z' && !ev.shiftKey) { ev.preventDefault(); doUndo(); return }
    if (k === 'y' || (k === 'z' && ev.shiftKey)) { ev.preventDefault(); doRedo(); return }
    return
  }
  if (ev.altKey || mod) return
  if (inField) return
  if (KEY_TOOL[k]) {
    ev.preventDefault()
    pickTool(KEY_TOOL[k])
    return
  }
  /* 只删文字，不删房间：房间的"消失"是勾显隐，Delete 删房间会让人以为数据没了。 */
  if ((k === 'delete' || k === 'backspace') && ed.selectedItem) {
    ev.preventDefault()
    ed.removeItem(ed.selectedItem)
    return
  }
  if (k === 'escape') {
    ev.preventDefault()
    if (ed.imp) { ed.closeImport(); return }     /* 导入预览先关（它盖在最上面） */
    if (marq) endMarquee()
    armed.value = false
    syncArm()
    ed.selectItem('')
    ed.setSelected('')
  }
}

function doResetRoom() {
  if (!ed.selected) return
  const nm = ed.selected
  ui.confirm({
    title: '还原这间房',
    text: '把 ' + nm + ' 的人工位置 / 显隐丢掉，回到算法或随包层的状态？',
    okText: '还原',
    onOk: () => ed.resetRoom(nm)
  })
}

function doResetAll() {
  ui.confirm({
    title: '还原整区',
    text: '把这一个区域的全部人工编辑（位置与显隐）都丢掉？随包层也会一起被覆盖掉。',
    okText: '全部还原',
    onOk: () => ed.resetAll()
  })
}

async function doSave() {
  await ed.save()
}

/* 退出：先问"保存吗"（三选：保存 / 不保存 / 继续编辑）。
   `ed.exit()` 返回 false = 用户选了"继续编辑"，这时**不能**关掉编辑器。 */
async function close() {
  const ok = await ed.exit()
  if (ok) emit('close')
}

function pickRow(n, ev) {
  const mode = ev && ev.shiftKey ? 'add' : (ev && ev.altKey ? 'sub' : '')
  ed.setSelected(n.name, mode)
  armed.value = false
  syncArm()
  focusRoom(n.name)
}

/* ---------------- 分享与迁移（P6） ----------------
 * 导出走"本机有效值"（用户层 + 草稿），所以编辑到一半也能导出，
 * 导出的就是屏幕上看到的。导入走"挑文件 → 预览冲突 → 应用"，
 * 应用后重新 `load()` + `render()`，把新数据画出来。
 */
const shareOpen = ref(false)

const shareHint = computed(() => {
  if (ed.exBusy === 'import') return '正在读文件…'
  if (ed.exBusy === 'zip') return '正在打包…'
  if (ed.exBusy === 'json') return '正在导出…'
  const last = ed.lastExport
  if (last && last.name) {
    return (last.kind === 'zip' ? '上次导出整包：' : '上次导出：') + last.name
  }
  return ed.hasDraft
    ? '导出的是本机改动，含未保存的草稿'
    : '导出的是本机改动（不含随包层）'
})

function doExport(kind) {
  if (ed.exBusy) return
  ed.exportAs(kind)
}

function doImportPick() {
  if (ed.exBusy) return
  ed.openImport('')
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  if (stage.value && typeof ResizeObserver === 'function') {
    ro = new ResizeObserver(() => onResize())
    ro.observe(stage.value)
  }
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
  window.addEventListener('keydown', onKey)
})

onBeforeUnmount(() => {
  if (ro) { ro.disconnect(); ro = null }
  window.removeEventListener('resize', onResize)
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  window.removeEventListener('keydown', onKey)
  if (srcTimer) clearTimeout(srcTimer)
  /* 卸载时不弹窗（来不及交互），草稿留在磁盘上，下次打开自动恢复。 */
  if (ed.active) ed._closeNow()
})

defineExpose({ fit, focusRoom, svgEl: () => svgEl })
</script>

<template>
  <div class="ed-wrap" id="geo-edit">
    <div class="ed-top">
      <span class="ed-tag">编辑地图</span>
      <b class="ed-code">{{ ed.code }}</b>
      <span class="ed-role" id="ed-role">角色 · {{ roleName }}</span>
      <span class="ed-line"></span>
      <label class="ed-grid" title="拖动时的整格吸附步长（布局单位）。改它不会重排已摆好的房间。">
        网格
        <input
          id="ed-grid"
          v-model.number="gridInput"
          type="number"
          min="0.1"
          max="20"
          step="0.1"
          @change="applyGrid"
        >
      </label>
      <label class="ed-gridshow" title="显示背景网格（只影响本会话，不写配置）">
        <input id="ed-grid-show" v-model="showGrid" type="checkbox">
        显示
      </label>
      <span class="ed-stat" id="ed-stat">
        {{ editedCount }} 间人工 · {{ hiddenCount }} 间不显示<template v-if="ed.reachList.length"> · {{ ed.reachList.length }} 间人工可达</template><template v-if="ed.items.length"> · {{ ed.items.length }} 条文字</template><template v-if="ed.overlaps"> · <i class="warn">{{ ed.overlaps }} 处重叠</i></template>
      </span>
      <!-- 编辑期间只写草稿，退出时才落正式文件。这个标记就是为了让人**知道**这件事，
           而不是以为"点过保存了"（顶栏右侧的「保存」按钮才是真落盘）。 -->
      <span v-if="ed.hasDraft" class="ed-stat ed-draft" id="ed-draft" title="改动已存在草稿里，退出时会问你要不要保存到编辑文件">
        未保存
      </span>
      <span v-if="ed.selCount > 1" class="ed-stat ed-selcount" id="ed-selcount">已选 {{ ed.selCount }} 间</span>
      <span class="ed-line"></span>
      <button class="btn ghost" id="ed-undo" type="button" :disabled="!ed.canUndo" @click="doUndo">撤销</button>
      <button class="btn ghost" id="ed-redo" type="button" :disabled="!ed.canRedo" @click="doRedo">重做</button>
      <button class="btn ghost" id="ed-reset-room" type="button" :disabled="!selNode" @click="doResetRoom">还原选中</button>
      <button class="btn ghost" id="ed-reset-all" type="button" @click="doResetAll">还原整区</button>
      <button class="btn" id="ed-save" type="button" :disabled="ed.saving" @click="doSave">{{ ed.saving ? '保存中…' : '保存' }}</button>
      <button class="btn ghost" id="ed-exit" type="button" @click="close">退出编辑</button>
    </div>

    <MapSrcBar />

    <div class="ed-body">
      <div class="ed-tools" id="ed-tools">
        <button
          v-for="t in TOOLS"
          :id="'ed-tool-' + t.id"
          :key="t.id"
          class="ed-tool"
          :class="{ on: tool === t.id }"
          type="button"
          :title="t.hint"
          :aria-pressed="tool === t.id ? 'true' : 'false'"
          :data-tool="t.id"
          @click="pickTool(t.id)"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path v-if="t.id === 'move'" d="M12 3v18M3 12h18M12 3l-3 3M12 3l3 3M12 21l-3-3M12 21l3-3M3 12l3-3M3 12l3 3M21 12l-3-3M21 12l-3 3" />
            <rect v-else-if="t.id === 'marquee'" x="4" y="4" width="16" height="16" rx="1.5" stroke-dasharray="3 2.6" />
            <path v-else-if="t.id === 'text'" d="M5 6.5V5h14v1.5M12 5v14M9 19h6" />
            <path v-else d="M9 12V6.2a1.4 1.4 0 012.8 0V11m0 0V5.4a1.4 1.4 0 012.8 0V11m0 0V7a1.4 1.4 0 012.8 0v6.5c0 2.8-2.2 5-5 5h-1.4a4 4 0 01-3.1-1.5L7.9 14" />
          </svg>
          <i class="ed-tool-key">{{ t.key }}</i>
        </button>
      </div>

      <div
        class="ed-stage"
        id="geo-edit-stage"
        ref="stage"
        :data-edit-seq="ed.seq"
        @wheel="onWheel"
        @mousedown="onDown"
        @dblclick="onDblClick"
        @contextmenu.prevent
      >
        <div v-if="ed.error" class="ed-hold err">{{ ed.error }}</div>
        <div v-else-if="!ed.svg" class="ed-hold">正在算布局…<br>大区域要几秒</div>
        <div v-if="ed.svg" class="ed-svg-host" ref="svgHost" v-html="ed.svg"></div>

        <div v-if="ed.selCount > 1" class="ed-batch" id="ed-batch">
          <b class="ed-batch-n">已选 {{ ed.selCount }} 间</b>
          <button id="ed-batch-hide" type="button" @click="doBatchHidden(true)">不显示</button>
          <button id="ed-batch-show" type="button" @click="doBatchHidden(false)">显示</button>
          <button id="ed-batch-reset" type="button" @click="doBatchReset">还原</button>
          <i class="ed-vline"></i>
          <!-- P5：只改显示，不改分母。按钮标题写清楚，免得有人以为标了就能改百分比 -->
          <button
            id="ed-batch-reach"
            type="button"
            class="ed-reach-btn"
            title="标成「人工可达」：图上按普通房间画（带虚线框），完成度仍按算法算"
            @click="doBatchReach(true)"
          >标可达</button>
          <button
            id="ed-batch-unreach"
            type="button"
            class="ed-reach-btn"
            title="取消人工可达标记（随包层标过的取消不了）"
            @click="doBatchReach(false)"
          >取消可达</button>
          <i class="ed-vline"></i>
          <button
            v-for="a in ALIGN"
            :id="'ed-align-' + a.id"
            :key="a.id"
            class="ed-mono"
            type="button"
            :title="a.hint"
            @click="doAlign(a.id)"
          >{{ a.label }}</button>
          <i class="ed-vline"></i>
          <button id="ed-dist-h" type="button" title="横向等距（≥3 间，两端不动）" @click="doDistribute('h')">横等距</button>
          <button id="ed-dist-v" type="button" title="纵向等距（≥3 间，两端不动）" @click="doDistribute('v')">竖等距</button>
        </div>

        <div class="ed-zoom">
          <button type="button" @click.stop="zoomBtn('out')">−</button>
          <span>{{ pctText }}</span>
          <button type="button" @click.stop="zoomBtn('in')">+</button>
          <button type="button" @click.stop="zoomBtn('fit')">适应</button>
        </div>

        <div v-if="dragging" class="ed-dragtag">{{ dragging }}</div>
      </div>

      <div
        class="side-split ed-split"
        id="ed-split"
        role="separator"
        aria-orientation="vertical"
        :aria-valuenow="sideW || 0"
        :aria-valuemin="240"
        tabindex="0"
        title="拖动调整右栏宽度（双击复原 · 方向键微调）"
        :class="{ on: sideDrag }"
        @pointerdown="onSideDown"
        @dblclick="onSideReset"
        @keydown="onSideKey"
      ></div>

      <div class="ed-side" ref="sideRef" :style="sideStyle">
        <div class="ed-side-head">
          <span>房间（{{ ed.nodes.length }}）</span>
          <input id="ed-search" v-model="query" type="search" placeholder="筛选房号…">
        </div>

        <!-- B3：「颜色和连线」—— 配色 / 线宽 / 背景取色从地图页「设置」迁过来。
             收起时只剩一行标题，不抢房间清单的高度。 -->
        <div class="ed-colors" id="ed-colors" :class="{ open: colorsOpen }">
          <button
            class="ed-colors-head"
            id="ed-colors-toggle"
            type="button"
            :aria-expanded="colorsOpen ? 'true' : 'false'"
            @click="colorsOpen = !colorsOpen"
          >
            <i class="ed-caret">▸</i>
            <span>颜色和连线</span>
            <i class="ed-colors-hint">{{ colorsOpen ? '收起' : '配色 · 线宽 · 背景取色' }}</i>
          </button>
          <MapColors
            v-show="colorsOpen"
            ref="colorsRef"
            :open="colorsOpen"
            :apply-bg="applyEditorBg"
          />
        </div>

        <!-- P3：「文本与地名」。与「颜色和连线」同款折叠条 —— 两者都是"选了才占地方"，
             房间清单必须一直露着（摆位要对照清单点房间）。 -->
        <div class="ed-items" id="ed-items" :class="{ open: itemsOpen }">
          <button
            class="ed-colors-head"
            id="ed-items-toggle"
            type="button"
            :aria-expanded="itemsOpen ? 'true' : 'false'"
            @click="itemsOpen = !itemsOpen"
          >
            <i class="ed-caret">▸</i>
            <span>文本与地名</span>
            <i class="ed-colors-hint">
              {{ ed.items.length }} 条<template v-if="ed.itemsHidden"> · {{ ed.itemsHidden }} 条锚房间不显示</template>
            </i>
          </button>
          <div v-show="itemsOpen" class="ed-items-body" id="ed-items-body">
            <div class="ed-items-bar">
              <button id="ed-item-add-text" type="button" title="在当前视口中央放一个自由文本框" @click="addFreeItem('text')">+ 文本框</button>
              <button id="ed-item-add-sub" type="button" title="给子区域加一个人工地名（锚在该子区域的第一间房）" @click="addFreeItem('subLabel')">+ 地名</button>
            </div>
            <div class="ed-items-list" id="ed-items-list">
              <div
                v-for="it in ed.items"
                :key="it.id"
                class="ed-item-row"
                :class="{ on: it.id === ed.selectedItem, warn: ed.itemWarn.indexOf(it.id) >= 0 }"
                :data-item-row="it.id"
                @click="pickItem(it.id)"
              >
                <i class="ed-item-kind" :class="it.kind">{{ it.kind === 'subLabel' ? '名' : '文' }}</i>
                <span class="ed-item-text">{{ it.text || '（空）' }}</span>
                <i v-if="it.anchor" class="ed-item-anchor">{{ it.anchor }}</i>
                <i
                  v-if="ed.itemWarn.indexOf(it.id) >= 0"
                  class="ed-item-warn"
                  title="自动落位没找到空位，先放在房间边上（不阻止保存）"
                >!</i>
              </div>
              <div v-if="!ed.items.length" class="ed-empty">还没有文本框或地名</div>
            </div>

            <div v-if="itemSel" class="ed-item-form" id="ed-item-form">
              <label class="ed-fi">
                <span>类型</span>
                <select id="ed-item-kind" :value="itemSel.kind" @change="applyItem({ kind: $event.target.value })">
                  <option value="text">文本框</option>
                  <option value="subLabel">子区域地名</option>
                </select>
              </label>
              <label v-if="itemSel.kind === 'subLabel'" class="ed-fi">
                <span>子区域</span>
                <select id="ed-item-sub" :value="itemSel.sub || ''" @change="applyItem({ sub: $event.target.value })">
                  <option value="">（未指定）</option>
                  <option v-for="g in subOptions" :key="g" :value="g">{{ g }}</option>
                </select>
              </label>
              <label class="ed-fi">
                <span>字号</span>
                <input
                  id="ed-item-size"
                  type="number"
                  min="4"
                  max="96"
                  step="1"
                  :value="itemSizeVal"
                  @change="applyItem({ size: Number($event.target.value) })"
                >
              </label>
              <label class="ed-fi">
                <span>字体</span>
                <select id="ed-item-font" :value="itemSel.font || ''" @change="applyItem({ font: $event.target.value || undefined })">
                  <option value="">默认</option>
                  <option value="Rodondo">Rodondo</option>
                </select>
              </label>
              <label class="ed-fi ed-fi-wide">
                <span>文字</span>
                <textarea
                  id="ed-item-text"
                  ref="itemTextEl"
                  rows="2"
                  :value="itemSel.text"
                  placeholder="写点什么（回车确认）"
                  @change="applyItem({ text: $event.target.value })"
                  @keydown.enter.prevent="$event.target.blur()"
                ></textarea>
              </label>
              <label class="ed-fi ed-fi-wide">
                <span>锚房间</span>
                <select id="ed-item-anchor" :value="itemSel.anchor || ''" @change="applyAnchor($event.target.value)">
                  <option value="">（自由位置）</option>
                  <option v-for="nm in ed.nodes" :key="nm.name" :value="nm.name">{{ nm.name }}</option>
                </select>
              </label>
              <label v-if="itemSel.anchor" class="ed-fi">
                <span>方位</span>
                <select id="ed-item-side" :value="itemSel.side || 'top'" @change="applyItem({ side: $event.target.value })">
                  <option value="top">上</option>
                  <option value="bottom">下</option>
                  <option value="left">左</option>
                  <option value="right">右</option>
                </select>
              </label>
              <div class="ed-item-acts">
                <button
                  id="ed-item-auto"
                  type="button"
                  :disabled="!itemHasOffset || !itemSel.anchor"
                  title="删掉手动偏移，回到「房间边上自动找空位」"
                  @click="ed.autoItem(itemSel.id)"
                >自动落位</button>
                <button
                  id="ed-item-del"
                  type="button"
                  :disabled="ed.isBundledItem(itemSel.id)"
                  :title="ed.isBundledItem(itemSel.id)
                    ? '这条来自随包层，只能改或隐藏，删不掉'
                    : '删掉这条（Delete）'"
                  @click="ed.removeItem(itemSel.id)"
                >删除</button>
              </div>
              <div v-if="itemSel.anchor && ed.hiddenSet[itemSel.anchor]" class="ed-item-note">
                锚房间「{{ itemSel.anchor }}」当前不显示，所以这条也暂时不画 —— 文字本身没丢。
              </div>
            </div>
          </div>
        </div>

        <!-- P6：「分享与迁移」。导出单区 / 整包，导入别人的文件（先看冲突再决定）。
             与上面两个抽屉同款折叠条 —— 平时收起，摆位时别占清单高度。 -->
        <div class="ed-share" id="ed-share" :class="{ open: shareOpen }">
          <button
            class="ed-colors-head"
            id="ed-share-toggle"
            type="button"
            :aria-expanded="shareOpen ? 'true' : 'false'"
            @click="shareOpen = !shareOpen"
          >
            <i class="ed-caret">▸</i>
            <span>分享与迁移</span>
            <i class="ed-colors-hint">导出 · 导入 · 冲突预览</i>
          </button>
          <div v-show="shareOpen" class="ed-share-body" id="ed-share-body">
            <div class="ed-share-bar">
              <button
                id="ed-export-json"
                type="button"
                :disabled="!!ed.exBusy"
                title="导出这一区的编辑（`.editmap.json`）。分享给朋友，或提 PR 到 data/editmaps/"
                @click="doExport('json')"
              >导出这一区…</button>
              <button
                id="ed-export-zip"
                type="button"
                :disabled="!!ed.exBusy"
                title="把本机所有区域的编辑打成一个 zip（备份 / 换机迁移）"
                @click="doExport('zip')"
              >导出整包…</button>
            </div>
            <div class="ed-share-bar">
              <button
                id="ed-import-open"
                type="button"
                :disabled="!!ed.exBusy"
                title="读一个人的编辑文件（.json 单区 / .zip 整包），先看冲突再决定要不要用"
                @click="doImportPick"
              >导入文件…</button>
            </div>
            <div class="ed-share-hint" id="ed-share-hint">{{ shareHint }}</div>
          </div>
        </div>

        <div class="ed-tipbar">{{ hintText }}</div>
        <div class="ed-list" id="ed-list">
          <div
            v-for="n in rows"
            :key="n.name"
            class="ed-row"
            :class="{ on: n.name === ed.selected, sel: !!ed.selSet[n.name], hid: ed.hiddenSet[n.name], ed: ed.userRooms[n.name] }"
            :data-room="n.name"
            @click="pickRow(n, $event)"
          >
            <input
              type="checkbox"
              :checked="!ed.hiddenSet[n.name]"
              :data-hide="n.name"
              :disabled="isGate(n.name)"
              :title="isGate(n.name)
                ? '门始终显示（清单里单列，也要从大门进房间卡看门槛）'
                : '取消勾选 = 不画在图上（数据保留，随时可勾回来）'"
              @click.stop
              @change="ed.toggleHidden(n.name)"
            >
            <span class="ed-name">{{ n.name }}</span>
            <!-- P5：人工重标可达。做成常驻小按钮而不是悬停才出现 —— 悬停态在回归里
                 点得到（`.click()` 不看透明度），但真人找不到；而且"哪几间已标"要**扫一眼**
                 就知道，不该靠鼠标一行行划过。 -->
            <button
              class="ed-rm-reach"
              :class="{ on: ed.reachSet[n.name], lock: ed.isBundledReach(n.name) }"
              type="button"
              :data-ed-reach="n.name"
              :disabled="isGate(n.name)"
              :title="isGate(n.name)
                ? '门不参与完成度，标可达没有意义'
                : (ed.isBundledReach(n.name)
                  ? '这间的可达标记来自随包层，本机取消不了'
                  : (ed.reachSet[n.name]
                    ? '人工可达：图上按可达画，完成度仍按算法（不计入分母）· 再点一次取消'
                    : '标成人工可达（只改显示，不动完成度百分比）'))"
              @click.stop="ed.toggleReach(n.name)"
            >可</button>
            <i v-if="ed.userRooms[n.name]" class="ed-badge" title="本机改过">改</i>
            <i v-if="ed.hiddenSet[n.name]" class="ed-badge hid" title="不显示">隐</i>
          </div>
          <div v-if="!rows.length" class="ed-empty">没有匹配的房间</div>
        </div>
        <div class="ed-foot">
          <div v-if="ed.orphans.length" class="ed-orphan">
            {{ ed.orphans.length }} 个房号在本机数据里找不到（不删，保留着）
          </div>
          <div class="ed-note">
            改动即时写入 <code>region_data/_editmaps/{{ ed.code }}.json</code>；
            随包层 <code>data/editmaps/</code> 不从这里改。
          </div>
        </div>
      </div>
    </div>

    <!-- P6：导入预览。**必须是编辑器自己的一层**，不能走 `#modal` ——
         编辑器本身就住在 `#modal` 里，再 openModal 一次会把整片编辑器卸载掉。 -->
    <div v-if="ed.imp" class="ed-imp" id="ed-imp" @click.self="ed.closeImport()">
      <div class="ed-imp-card">
        <div class="ed-imp-head">
          <b id="ed-imp-title">
            {{ (ed.imp.regions || []).length > 1
              ? '导入 ' + (ed.imp.regions || []).length + ' 个区域'
              : '导入编辑文件' }}
          </b>
          <span class="ed-imp-name" id="ed-imp-name">{{ ed.imp.name }}</span>
          <span class="grow"></span>
          <button id="ed-imp-close" class="modal-close" type="button" aria-label="关闭"
                  @click="ed.closeImport()">×</button>
        </div>
        <div class="ed-imp-body">
          <EditImportModal />
        </div>
      </div>
    </div>
  </div>
</template>
