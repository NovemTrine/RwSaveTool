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
import MapSrcBar from './MapSrcBar.vue'

const emit = defineEmits(['close'])

const ed = useEditMap()
const map = useMap()
const session = useSession()
const ui = useUi()

const stage = ref(null)
const svgHost = ref(null)
const query = ref('')
const gridInput = ref(1)

/* ---- 非响应式的手感状态（每次 mousemove 都写，别让它进响应式系统） ---- */
let svgEl = null
let W = 0
let H = 0
let baseW = 0
let vb = { x: 0, y: 0, w: 1, h: 1 }
let pan = null
let drag = null
let roomEls = new Map()

const guides = ref([])
const pctText = ref('100%')
const dragging = ref('')

const SNAP_PX = 6
const DRAG_MIN = 3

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

const hintText = computed(() => {
  if (ed.error) return ed.error.split('\n')[0]
  if (ed.loading) return '正在算布局…'
  if (ed.busy) return ed.busy
  return '左键选房间并拖动摆位 · 右键拖动画布 · 滚轮缩放 · 双击空白复原'
})

/* ---------------- 视图（viewBox / 缩放 / 平移） ---------------- */

function stageSize() {
  const b = stage.value ? stage.value.getBoundingClientRect() : { width: 1, height: 1 }
  return { w: Math.max(1, b.width), h: Math.max(1, b.height) }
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
}

function fit() {
  if (!svgEl || !W || !H) return
  const s = stageSize()
  const k = Math.min(s.w / W, s.h / H)
  const w = s.w / k
  const h = s.h / k
  baseW = w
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
  roomEls.forEach((g, nm) => {
    g.classList.toggle('is-hidden', !!hid[nm])
    g.classList.toggle('is-edited', !!ed.userRooms[nm])
    g.classList.toggle('is-sel', nm === ed.selected)
  })
}

function adoptSvg(keep) {
  if (!stage.value) return
  const el = stage.value.querySelector('svg')
  if (!el) return
  el.classList.add('ed-svg')
  svgEl = el
  W = ed.w || Number(el.getAttribute('data-w')) || 1
  H = ed.h || Number(el.getAttribute('data-h')) || 1
  roomEls = new Map()
  const nodes = el.querySelectorAll('.rm[data-room]')
  for (let i = 0; i < nodes.length; i++) {
    roomEls.set(String(nodes[i].getAttribute('data-room') || '').toUpperCase(), nodes[i])
  }
  if (keep && baseW) applyVB()
  else fit()
  paintMarks()
}

watch(() => ed.seq, async () => {
  await nextTick()
  adoptSvg(ed.keepView)
})

watch(() => [ed.selected, ed.hiddenList, ed.userRooms], () => {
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
}, { immediate: true })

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

/* 返回 { x, y, guides } —— 坐标是**布局单位**的左上角。 */
function snap(name, x, y, w, h) {
  const tol = SNAP_PX * layoutPerScreen()
  const g = Number(ed.grid) > 0 ? Number(ed.grid) : 0
  const selfX = [x, x + w / 2, x + w]
  const selfY = [y, y + h / 2, y + h]

  let bx = null       /* { d, at } */
  let by = null
  for (let i = 0; i < ed.nodes.length; i++) {
    const o = ed.nodes[i]
    if (o.name === name) continue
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

  const out = []
  const s = stageSize()
  const toScreenX = (v) => ((v * ed.scale) - vb.x) / vb.w * s.w
  const toScreenY = (v) => ((v * ed.scale) - vb.y) / vb.h * s.h
  if (bx) out.push({ v: true, x: toScreenX(bx.at) })
  if (by) out.push({ v: false, y: toScreenY(by.at) })
  return { x: nx, y: ny, guides: out }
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

function onDown(ev) {
  if (!svgEl) return
  const b = stage.value.getBoundingClientRect()
  if (ev.button === 2 || ev.button === 1) {
    ev.preventDefault()
    pan = { sx: ev.clientX, sy: ev.clientY, moved: false }
    return
  }
  if (ev.button !== 0) return

  const nm = roomAt(ev.target)
  if (!nm) {
    /* 点空白：取消选中，**不**开始拖动（拖动只属于房间） */
    if (ed.selected) ed.setSelected('')
    return
  }
  ev.preventDefault()
  ed.setSelected(nm)
  const n = ed.nodeMap[nm]
  if (!n) return
  drag = {
    name: nm,
    sx: ev.clientX,
    sy: ev.clientY,
    bx: b.left,
    by: b.top,
    x0: n.x,
    y0: n.y,
    w: n.w,
    h: n.h,
    moved: false,
    nx: n.x,
    ny: n.y
  }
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
  if (!drag) return

  const dx = ev.clientX - drag.sx
  const dy = ev.clientY - drag.sy
  if (!drag.moved && Math.abs(dx) + Math.abs(dy) < DRAG_MIN) return
  drag.moved = true
  dragging.value = drag.name

  const per = layoutPerScreen()
  const rawX = drag.x0 + dx * per
  const rawY = drag.y0 + dy * per
  const sn = snap(drag.name, rawX, rawY, drag.w, drag.h)
  drag.nx = sn.x
  drag.ny = sn.y

  const g = roomEls.get(drag.name)
  if (g) {
    const tx = (sn.x - drag.x0) * ed.scale
    const ty = (sn.y - drag.y0) * ed.scale
    g.setAttribute('transform', 'translate(' + tx.toFixed(2) + ' ' + ty.toFixed(2) + ')')
  }
  guides.value = sn.guides
}

function onUp() {
  if (stage.value) stage.value.classList.remove('panning')
  guides.value = []
  dragging.value = ''
  const d = drag
  drag = null
  pan = null
  if (d && d.moved) {
    const g = roomEls.get(d.name)
    if (g) g.removeAttribute('transform')
    /* 写盘 + 重画交给 store：写盘是同步文件写，重画约 70 ms（布局缓存命中） */
    ed.moveRoom(d.name, d.nx, d.ny)
  }
}

function onDblClick(ev) {
  if (roomAt(ev.target)) return
  fit()
}

function onResize() {
  if (baseW && Math.abs(vb.w - baseW) < 0.5) fit()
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

function close() {
  const changed = ed.close()
  if (changed) ui.showToast('已退出编辑（改动已即时保存）')
  emit('close')
}

function pickRow(n) {
  ed.setSelected(n.name)
  focusRoom(n.name)
}

onMounted(() => {
  window.addEventListener('resize', onResize)
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  if (srcTimer) clearTimeout(srcTimer)
  if (ed.active) ed.close()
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
      <label class="ed-grid">网格
        <input
          id="ed-grid"
          v-model.number="gridInput"
          type="number"
          min="0.1"
          max="20"
          step="0.1"
          title="拖动时的整格吸附步长（布局单位）。改它不会重排已摆好的房间。"
          @change="applyGrid"
        >
      </label>
      <span class="ed-stat" id="ed-stat">
        {{ editedCount }} 间人工 · {{ hiddenCount }} 间不显示<template v-if="ed.overlaps"> · <i class="warn">{{ ed.overlaps }} 处重叠</i></template>
      </span>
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

        <i v-for="(g, i) in guides" :key="i" class="ed-guide"
           :class="g.v ? 'v' : 'h'"
           :style="g.v ? { left: g.x + 'px' } : { top: g.y + 'px' }"></i>

        <div class="ed-zoom">
          <button type="button" @click.stop="zoomBtn('out')">−</button>
          <span>{{ pctText }}</span>
          <button type="button" @click.stop="zoomBtn('in')">+</button>
          <button type="button" @click.stop="zoomBtn('fit')">适应</button>
        </div>

        <div v-if="dragging" class="ed-dragtag">{{ dragging }}</div>
      </div>

      <div class="ed-side">
        <div class="ed-side-head">
          <span>房间（{{ ed.nodes.length }}）</span>
          <input id="ed-search" v-model="query" type="search" placeholder="筛选房号…">
        </div>
        <div class="ed-tipbar">{{ hintText }}</div>
        <div class="ed-list" id="ed-list">
          <div
            v-for="n in rows"
            :key="n.name"
            class="ed-row"
            :class="{ on: n.name === ed.selected, hid: ed.hiddenSet[n.name], ed: ed.userRooms[n.name] }"
            :data-room="n.name"
            @click="pickRow(n)"
          >
            <input
              type="checkbox"
              :checked="!ed.hiddenSet[n.name]"
              :data-hide="n.name"
              title="取消勾选 = 不画在图上（数据保留，随时可勾回来）"
              @click.stop
              @change="ed.toggleHidden(n.name)"
            >
            <span class="ed-name">{{ n.name }}</span>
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
  </div>
</template>
