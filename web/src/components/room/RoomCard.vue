<script setup>
/* 房间卡 —— `#room-modal`。旧界面 1400 行 `openRoomCard()` + 一堆 `renderRoom*`。
 *
 * 三条约束（都是为了不破坏 39 个回归脚本的 DOM 契约）：
 *
 * 1. **id / class 逐字沿用**：`#room-modal` `.room-card` `#rm-title` `#rm-sub`
 *    `#rm-canvas` `#rm-stage` `#rm-exits` `#rm-legend` `#rm-zoom` `[data-rmexit]`
 *    `[data-rzoom]` `#rm-climb-toggle` …… 改一个字母就有脚本静默失败。
 *
 * 2. **点击后立刻读 DOM 的地方必须同步**。旧实现是 innerHTML 同步重绘，Vue 是异步 patch。
 *    `check_room` 有两处「点一下 → 同一次 evaluate_js 里读结果」：图例开关的 `on` class、
 *    以及 `#rp-modal` 的 `hidden`。前者在这里同步 `classList.toggle`，后者在配色组件里
 *    用原生 DOM 生成内容（见 `RoomPalette.vue` 的注释）。
 *
 * 3. **画布绘制不在模板里**。`canvas` 的尺寸、DPR、CSS 变量都只有运行时才知道，
 *    所以绘制走 `domain/roomDraw.js`，由 `drawRev` 计数驱动重画。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useRoom } from '../../stores/room.js'
import { useSession } from '../../stores/session.js'
import { useMap } from '../../stores/map.js'
import { useGraph } from '../../stores/graph.js'
import { useUi } from '../../stores/ui.js'
import { drawRoom } from '../../domain/roomDraw.js'
import RoomPalette from './RoomPalette.vue'

const room = useRoom()
const session = useSession()
const map = useMap()
const ui = useUi()

const modalRef = ref(null)
const stageRef = ref(null)
const canvasRef = ref(null)
const palRef = ref(null)
const dragging = ref(false)

let drag = null
let ro = null

const markCur = computed(() => {
  void session.rev
  return room.markOf()
})

const exitCur = computed(() => {
  void session.rev
  return room.excludedNow()
})

/* ---------------- 画布 ---------------- */

function sizeCanvas() {
  const st = stageRef.value
  const cv = canvasRef.value
  if (!st || !cv) return false
  const dpr = window.devicePixelRatio || 1
  const w = Math.max(80, st.clientWidth)
  const h = Math.max(80, st.clientHeight)
  cv.width = Math.round(w * dpr)
  cv.height = Math.round(h * dpr)
  cv.style.width = w + 'px'
  cv.style.height = h + 'px'
  room.measure(w, h, dpr)
  return true
}

/* 弹窗刚取消 hidden 时元素尺寸可能还没算出来（clientWidth = 0），
   下一帧再量一次；仍然为 0 就按 30ms 轮询几轮（旧实现同此）。 */
function ensureSize(tries) {
  const st = stageRef.value
  if (!st || !room.data) return
  if (st.clientWidth <= 1 || st.clientHeight <= 1) {
    if ((tries || 0) < 10) setTimeout(() => ensureSize((tries || 0) + 1), 30)
    return
  }
  sizeCanvas()
}

function paint() {
  const cv = canvasRef.value
  const st = stageRef.value
  if (!cv || !st || !room.data) return
  const ctx = cv.getContext('2d')
  if (!ctx) return
  drawRoom(ctx, {
    data: room.data,
    runs: room.runs,
    marks: room.marks,
    view: room.view,
    show: room.show,
    style: room.style,
    live: room.live,
    liveFade: room.liveFade,
    hi: room.hi,
    hover: room.hover,
    links: room.links,
    stage: st
  })
}

/* 后端按子区域提取的底色写到 `.rm-stage` 的行内变量上（绘制代码读它的 computed style）。
   旧实现也是这么做的 —— 不用改绘制逻辑，也不会污染全局 :root。 */
function paintStageColors() {
  const el = stageRef.value
  if (!el) return
  const c = room.stageColors
  if (c && c.air) {
    el.style.setProperty('--rm-air', c.air)
    if (c.climb) el.style.setProperty('--rm-climb', c.climb)
    else el.style.removeProperty('--rm-climb')
  } else {
    el.style.removeProperty('--rm-air')
    el.style.removeProperty('--rm-climb')
  }
}

watch(() => room.drawRev, () => {
  paintStageColors()
  paint()
})

watch(() => room.data, (d) => {
  if (!d) return
  nextTick(() => {
    ensureSize(0)
    if (window.requestAnimationFrame) {
      requestAnimationFrame(() => { if (room.data) ensureSize(1) })
    }
  })
})

/* ---------------- 缩放 / 拖拽 ---------------- */

function onWheel(ev) {
  if (!room.data) return
  const cv = canvasRef.value
  const box = cv.getBoundingClientRect()
  room.zoomAt(ev.clientX - box.left, ev.clientY - box.top, Math.pow(1.0016, -ev.deltaY))
}

function onDown(ev) {
  if (ev.button !== 0 || !room.data) return
  ev.preventDefault()
  drag = { sx: ev.clientX, sy: ev.clientY, tx: room.view.tx, ty: room.view.ty }
  dragging.value = true
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
}

function onMove(ev) {
  if (!drag) return
  room.view.tx = drag.tx + (ev.clientX - drag.sx)
  room.view.ty = drag.ty + (ev.clientY - drag.sy)
  room.clampPan()
  room.bump()
}

function onUp() {
  drag = null
  dragging.value = false
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  room.hiSchedule()        /* 拖完了才补裁块，拖拽过程中一帧都不发请求 */
}

function onZoom(act) {
  if (!room.data) return
  if (act === 'reset') { room.resetView(); return }
  room.zoomAt(room.view.cw / 2, room.view.ch / 2, act === 'in' ? 1.4 : 1 / 1.4)
}

/* ---------------- 图例开关 ---------------- */

/* 同步切 class：`check_room` 在同一个 IIFE 里点完立刻读 `classList.contains('on')`。 */
function onToggleShow(ev, k) {
  const next = !room.show[k]
  const el = ev.currentTarget
  if (el && el.classList) el.classList.toggle('on', next)
  room.setShow(k, next)
}

/* 图例项由数据算出来（顺序与旧实现逐字一致：实心 / 空气 / 斜面 / 背景结构 / 杆子 /
   管道口 / 管道 / 通道入口 / 巢穴 / 生物通道 / 提示） */
const legend = computed(() => {
  void room.drawRev
  const d = room.data
  if (!d) return null
  const m = room.marks
  if (!m) return null
  const counts = room.counts
  const beamCount = m.v.length + m.h.length
  const portCount = m.ports.length
  const dotCount = m.dots.length
  const climbCount = m.climb.length
  const byKind = { exit: 0, den: 0, creature: 0 }
  m.marks.forEach((x) => { byKind[x[2]] = (byKind[x[2]] || 0) + 1 })
  return {
    solid: counts.solid,
    air: counts.air,
    slope: counts.slope,
    climb: climbCount,
    beam: beamCount,
    port: portCount,
    pipe: dotCount,
    exit: byKind.exit,
    den: byKind.den,
    creature: byKind.creature
  }
})

/* ---------------- 右栏清单的事件委托 ---------------- */

/* 清单每次换房都重建，所以监听挂在容器上（旧实现也是委托）：
   mouseover 一路冒泡上来，落在行内任一子元素都能定位到 data-rmexit。 */
function rowIndexOf(ev) {
  const box = ev.currentTarget
  let el = ev.target
  while (el && el !== box && !(el.getAttribute && el.getAttribute('data-rmexit') != null)) {
    el = el.parentNode
  }
  if (!el || el === box || !el.getAttribute) return null
  const i = parseInt(el.getAttribute('data-rmexit'), 10)
  return isNaN(i) ? null : i
}

function onExitOver(ev) {
  const i = rowIndexOf(ev)
  room.setHover(i == null ? -1 : i)
}

function onExitClick(ev) {
  const i = rowIndexOf(ev)
  if (i != null) room.followExit(i)
}

/* 键盘焦点也算悬停，免得只能靠鼠标 */
function onExitKey(ev) {
  if (ev.key !== 'Enter' && ev.key !== ' ') return
  const i = rowIndexOf(ev)
  if (i == null) return
  ev.preventDefault()
  room.followExit(i)
}

/* ---------------- 头部动作 ---------------- */

function onMark(val) {
  room.setMark(val)
  if (document.getElementById('geo-stage')) map.open(room.code)
}

function onExclude() {
  room.toggleExclude()
  if (document.getElementById('geo-stage')) map.open(room.code)
}

/* 「在地图上定位」：关卡片 → 地图上把那间房居中放大并高亮。
 * 地图是后端现算的（冷启动 2–4 s），所以不能在 map.open 之后死等一个固定延时：
 * 旧实现等 140 ms 就调一次 focus，图还没画出来就白调了。这里改成轮询式重试，
 * 拿到 `.rm` 之后再 focus（最多 ~2.4 s，与 check_room 的轮询窗口对得上）。 */
function onLocate() {
  const code = room.code
  const nm = room.room
  room.close()
  const attempt = (tries) => {
    const ctx = window.__rwMapCtx
    if (ctx && ctx.code === code) {
      /* 有 `.rm` 才调 focus：图还没画出来时调它只会白弹一句「画不进图」的提示。
         调一次就够 —— 图有了还找不到这间房，说明它本来就没地形（门 / 孤岛）。 */
      if (document.querySelectorAll('#geo-stage .rm[data-room]').length > 0) {
        ctx.focus(nm)
        return
      }
    }
    if (tries < 12) setTimeout(() => attempt(tries + 1), 200)
  }
  const ctx = window.__rwMapCtx
  if (ctx && ctx.code === code) {
    attempt(0)
    return
  }
  map.open(code)
  setTimeout(() => attempt(0), 140)
}

/* 「区域拓扑」：关掉卡片，直接开这个区域的关系图（旧实现 `openGraph(code)`）。
 * 房间卡与关系图是同一个 `#modal` 的两种内容，所以必须先把卡片收掉，
 * 否则关模态时会把两张一起带走（Esc 分层也只认最上面那张）。 */
function onGraph() {
  const code = room.code
  room.close()
  useGraph().openRegion(code)
}

function onPalette() {
  if (palRef.value) palRef.value.open()
}

/* ---------------- Esc / F ---------------- */

function onKey(e) {
  if (!room.isOpen) return
  if (e.key === 'Escape') {
    /* 通道顺序与旧实现一致：配色 → 房间卡 → 地图（地图由 ModalHost 处理） */
    if (palRef.value && palRef.value.isOpen()) {
      palRef.value.close()
      e.stopImmediatePropagation()
      return
    }
    room.close()
    e.stopImmediatePropagation()
    return
  }
  if (e.key !== 'f' && e.key !== 'F') return
  if (e.ctrlKey || e.metaKey || e.altKey) return
  const t = e.target
  if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return
  e.preventDefault()
  room.toggleFull()
}

onMounted(() => {
  document.addEventListener('keydown', onKey, true)
  const st = stageRef.value
  if (st && window.ResizeObserver) {
    ro = new ResizeObserver(() => {
      if (!room.data || !room.isOpen) return
      sizeCanvas()
    })
    ro.observe(st)
  }
  /* 配色变量在挂载时就应用到 :root，否则第一次开卡是 CSS 默认色，
     与用户改过的色板不一致（旧实现 initDesktop 后立刻 applyRoomPalette）。 */
  room.applyPalette()
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKey, true)
  if (ro) { ro.disconnect(); ro = null }
})
</script>

<template>
  <div id="room-modal" ref="modalRef" class="modal room-modal" :class="{ full: room.isFull }"
    :hidden="!room.isOpen" @click.self="room.close()">
    <div class="modal-card room-card" :class="{ full: room.isFull }">
      <div class="modal-head room-head">
        <div class="room-title">
          <h3 id="rm-title">{{ room.title }}</h3>
          <div class="sub" id="rm-sub" :title="room.sub">{{ room.sub }}</div>
        </div>
        <div class="rm-actions">
          <div class="rm-nav" id="rm-nav">
            <button id="rm-prev" class="btn ghost rm-step" type="button"
              title="上一间（顺序＝地图里当前标签的清单）"
              :disabled="room.prevOff" @click="room.step(-1)">‹ 上一间</button>
            <span id="rm-pos" class="rm-pos">{{ room.posText }}</span>
            <button id="rm-next" class="btn ghost rm-step" type="button"
              title="下一间（顺序＝地图里当前标签的清单）"
              :disabled="room.nextOff" @click="room.step(1)">下一间 ›</button>
          </div>
          <div class="rm-mark" id="rm-mark" title="手动标记这间房是否探索过（优先于存档记录）">
            <button type="button" data-rmmark="0" :class="{ on: markCur === 0 }"
              @click="onMark(0)">自动</button>
            <button type="button" data-rmmark="1" :class="{ on: markCur === 1 }"
              @click="onMark(1)">已探索</button>
            <button type="button" data-rmmark="-1" :class="{ on: markCur === -1 }"
              @click="onMark(-1)">未探索</button>
          </div>
          <button id="rm-exclude" class="btn ghost rm-locate" type="button" :class="{ on: exitCur }"
            title="这间房当前角色正常情况下去不了：勾上就把它从完成度分母里剔掉"
            @click="onExclude">{{ exitCur ? '已标记不可达' : '不可达' }}</button>
          <button id="rm-graph" class="btn ghost rm-locate" type="button"
            title="在区域拓扑图里定位这间房" @click="onGraph">拓扑定位</button>
          <div class="rm-mark" id="rm-style" :hidden="!room.styleShown"
            title="画布画法：矢量＝格子示意图（快、能交互）；实机＝按游戏着色器算出的地形渲染图">
            <button type="button" data-rmstyle="vector" :class="{ on: room.style === 'vector' }"
              @click="room.setStyle('vector')">矢量</button>
            <button type="button" data-rmstyle="live" :class="{ on: room.style === 'live' }"
              @click="room.setStyle('live')">实机</button>
          </div>
          <button id="rm-full" class="btn ghost rm-locate" type="button" title="全屏 / 紧凑（F）"
            :class="{ on: room.isFull }" @click="room.toggleFull()">{{ room.isFull ? '紧凑' : '全屏' }}</button>
          <button id="rm-palette" class="btn ghost rm-locate" type="button"
            title="改成自己看得顺眼的颜色" @click="onPalette">配色</button>
          <button id="rm-locate" class="btn ghost rm-locate" type="button"
            @click="onLocate">在地图上定位</button>
        </div>
        <button id="rm-close" class="modal-close" type="button" aria-label="关闭"
          @click="room.close()">×</button>
      </div>
      <div class="modal-body rm-body" id="rm-body">
        <div class="rm-main">
          <div class="rm-stage" id="rm-stage" ref="stageRef" :class="{ dragging }">
            <canvas id="rm-canvas" ref="canvasRef" @wheel.prevent="onWheel"
              @mousedown="onDown" @dblclick="room.resetView()"></canvas>
            <div class="rm-live-flag" id="rm-live-flag" :class="room.flag.kind"
              :title="room.flag.title" v-html="room.flag.html"></div>
            <div class="map-zoom" id="rm-zoom">
              <button type="button" data-rzoom="out" title="缩小" @click="onZoom('out')">−</button>
              <span id="rm-zoom-pct">{{ room.view.fit > 0 ? Math.round(room.view.scale / room.view.fit * 100) + '%' : '100%' }}</span>
              <button type="button" data-rzoom="in" title="放大" @click="onZoom('in')">+</button>
              <button type="button" data-rzoom="reset" title="复位" @click="onZoom('reset')">复位</button>
            </div>
          </div>
          <div class="rm-legend" id="rm-legend"
            @mouseleave="room.setHover(-1)">
            <span><i style="background:var(--rm-solid)"></i>{{ ' 实心 ' + (legend ? legend.solid : 0) }}</span>
            <span><i style="background:var(--rm-air)"></i>{{ ' 空气 ' + (legend ? legend.air : 0) }}</span>
            <span v-if="legend && legend.slope"><i style="background:var(--rm-slope)"></i>{{ ' 斜面 ' + legend.slope }}</span>
            <button v-if="legend && legend.climb" id="rm-climb-toggle" class="rm-toggle"
              type="button" :class="{ on: room.show.climb }"
              title="显示 / 隐藏「背景结构」（计数保留）"
              @click="onToggleShow($event, 'climb')"><i style="background:var(--rm-climb)"></i>{{ '背景结构 ' + legend.climb }}</button>
            <button v-if="legend && legend.beam" data-k="beam" class="rm-toggle" type="button"
              :class="{ on: room.show.beam }" style="color:var(--rm-beam)"
              title="显示 / 隐藏「杆子」（计数保留）"
              @click="onToggleShow($event, 'beam')"><i class="rm-lg-beam"></i>{{ '杆子 ' + legend.beam + ' 段' }}</button>
            <button v-if="legend && legend.port" data-k="port" class="rm-toggle" type="button"
              :class="{ on: room.show.port }" style="color:var(--rm-pipe)"
              title="显示 / 隐藏「管道口」（计数保留）"
              @click="onToggleShow($event, 'port')"><i class="rm-lg-port"></i>{{ '管道口 ' + legend.port }}</button>
            <button v-if="legend && legend.pipe" data-k="pipe" class="rm-toggle" type="button"
              :class="{ on: room.show.pipe }" style="color:var(--rm-pipe)"
              title="显示 / 隐藏「管道」（计数保留）"
              @click="onToggleShow($event, 'pipe')"><i class="rm-lg-pipe"></i>{{ '管道 ' + legend.pipe }}</button>
            <button v-if="legend && legend.exit" data-k="exit" class="rm-toggle" type="button"
              :class="{ on: room.show.exit }" style="color:var(--rm-exit)"
              title="显示 / 隐藏「通道入口」（计数保留）"
              @click="onToggleShow($event, 'exit')"><i class="rm-lg-cross"></i>{{ '通道入口 ' + legend.exit }}</button>
            <button v-if="legend && legend.den" data-k="den" class="rm-toggle" type="button"
              :class="{ on: room.show.den }" style="color:var(--rm-den)"
              title="显示 / 隐藏「巢穴」（计数保留）"
              @click="onToggleShow($event, 'den')"><i class="rm-lg-cross"></i>{{ '巢穴 ' + legend.den }}</button>
            <button v-if="legend && legend.creature" data-k="creature" class="rm-toggle" type="button"
              :class="{ on: room.show.creature }" style="color:var(--rm-creature)"
              title="显示 / 隐藏「生物通道」（计数保留）"
              @click="onToggleShow($event, 'creature')"><i class="rm-lg-cross"></i>{{ '生物通道 ' + legend.creature }}</button>
            <span class="rm-hint">滚轮缩放 · 按住拖动 · 双击复位</span>
          </div>
        </div>
        <aside class="rm-side" id="rm-side">
          <div>
            <div class="rm-side-h">出口 <span class="rm-side-n" id="rm-exit-n">{{ room.exitN }}</span></div>
            <div class="rm-exits" id="rm-exits"
              @mouseover="onExitOver" @mouseleave="room.setHover(-1)"
              @focusin="onExitOver" @focusout="room.setHover(-1)" @click="onExitClick"
              @keydown="onExitKey">
              <div v-if="room.side && room.side.empty" class="rm-side-empty">这间房没有 world 依据（或所有来源都缺连接数据），无法标注管道去向。</div>
              <div v-else-if="!room.data" class="rm-side-empty">正在读取布局…</div>
              <div v-else-if="room.errMsg" class="rm-side-empty"></div>
              <div v-for="e in room.exits" :key="e.i" class="rm-exit-row"
                :class="{ 'is-link': !!e.to, 'is-none': !e.to, 'is-nocell': !e.cellOk, 'is-mark': room.hover === e.i }"
                :data-rmexit="e.i" :title="e.title"
                :role="e.to ? 'button' : null" :tabindex="e.to ? 0 : null">
                <span class="rm-exit-n">{{ e.n }}</span>
                <span class="rm-exit-to">{{ e.to || '（未知）' }}</span>
                <span v-if="e.side" class="rm-exit-dir">{{ e.side }}</span>
              </div>
            </div>
            <div class="rm-side-note" id="rm-exit-note">{{ room.exitNote }}</div>
          </div>
        </aside>
      </div>
    </div>
  </div>

  <RoomPalette ref="palRef" />
</template>
