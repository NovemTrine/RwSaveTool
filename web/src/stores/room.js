/* 房间卡的状态 —— 旧界面 `openRoomCard()` 那 1400 行里的"状态与流程"部分。
 *
 * 拆法与地图（P3）一致：
 *   · **纯逻辑**（游程 / 标记 / 出口对应 / 生效层）在 `domain/roomModel.js`，可对拍；
 *   · **绘制**在 `domain/roomDraw.js`，只吃 ctx + 数据；
 *   · **本文件**管数据、序号、缓存、以及"什么时候该重绘"；
 *   · **DOM** 在 `components/room/RoomCard.vue`。
 *
 * 四条必须守住的约定：
 *
 * 1. **`markRaw`**：`data`（cells 字符串 + 几千条 objects）与 `marks` / `runs` 都是
 *    大对象，深度代理会让拖拽时每帧都走 Proxy。它们整体替换，靠 `drawRev` 通知重绘。
 *
 * 2. **序号作废**：用户可能已经切到另一间房，迟到的 `room_geometry` / `room_render`
 *    回包不能插进新卡片（旧实现用 `token !== rmToken` 判断，这里用 `seq` / `liveSeq`）。
 *
 * 3. **开卡路径不许 await 实机图**：`room_render` 冷渲染 0.4–3.7 s，等它等于开卡卡住。
 *    所以「发出去就不管」，回来再贴；期间矢量图始终在，绝不空屏。
 *
 * 4. **开关是会话态**：图例的 7 个开关跨房间保留（旧 `rmShow` 也是模块级），
 *    每次开卡按 config 刷新一次，改了才写回。做成"每次开卡重置"会让
 *    `baseline` / `check_room` 里"先关一类再换房间"的用例读不到预期。
 */

import { defineStore } from 'pinia'
import { markRaw } from 'vue'

import { useSession } from './session.js'
import { useConfig } from './config.js'
import { useUi } from './ui.js'
import { hasBridge } from '../api/bridge.js'
import { roomGeometry, roomRender, roomRenderInfo, roomPrefetch } from '../api/room.js'
import {
  buildRuns, buildMarks, exitLinks, exitSide, effectiveRoom, roomMetaOf,
  roomCampaignInfo, buildNameIndex, roomSubBits, countCells
} from '../domain/roomModel.js'
import { applyRoomPalette } from '../domain/roomPalette.js'

const RM_SHOW_DEF = { climb: 1, beam: 1, port: 1, pipe: 1, exit: 1, den: 1, creature: 1 }
const RM_LIVE_BYTES_MAX = 48 * 1024 * 1024
const RM_HI_PX_MAX = 20
const RM_HI_SIDE_MAX = 4096

/* 实机图的三级缓存里，L1（内存）在模块级而不是 store：
 * Image 对象是大对象，进响应式会拖慢每一帧；而且缓存语义是"跨房间保留"，
 * 不该因为关卡片就被清掉（旧实现也放在闭包里）。 */
const liveCache = {}
let liveOrder = []
let liveBytes = 0

/* B 档：放大后的视口裁块缓存。只进内存、不落盘 —— 别把 200 MB 的盘上预算挤掉。 */
const hiCache = {}
let hiOrder = []
let hiBytes = 0
let hiTimer = 0
let hiSeq = 0
let hiKey = ''
let prefetchTimer = 0

/* 房间名 → 区域码的索引。区域数据换了（重导 / 删区域）就重建。 */
let nameIndex = null
let nameIndexFor = null

export function roomLiveBytes() { return liveBytes }
export function roomPrefetchPending() { return !!prefetchTimer }
export function roomHiPending() { return !!hiTimer }
export function roomLiveCount() { return liveOrder.length }
export function roomCacheClearL1() {
  Object.keys(liveCache).forEach((k) => delete liveCache[k])
  liveOrder = []
  liveBytes = 0
  hiDropLocal()
  return true
}

function hiDropLocal() {
  if (hiTimer) { clearTimeout(hiTimer); hiTimer = 0 }
  hiSeq++
  hiKey = ''
  Object.keys(hiCache).forEach((k) => delete hiCache[k])
  hiOrder = []
  hiBytes = 0
}

function liveRemember(key, rec) {
  /* 按字节算账而不只是按张数：密度一提上来，一张 2200×700 解码后就是 6 MB，
     12 张能吃掉 70 MB。两个上限取严的那个。 */
  rec.bytes = (rec.w || 0) * (rec.h || 0) * 4
  const old = liveCache[key]
  if (old && old.bytes) liveBytes -= old.bytes
  liveCache[key] = rec
  liveBytes += rec.bytes
  const i = liveOrder.indexOf(key)
  if (i >= 0) liveOrder.splice(i, 1)
  liveOrder.push(key)
  while (liveOrder.length > 12 || (liveBytes > RM_LIVE_BYTES_MAX && liveOrder.length > 1)) {
    const dead = liveOrder.shift()
    const gone = liveCache[dead]
    if (gone && gone.bytes) liveBytes -= gone.bytes
    delete liveCache[dead]
  }
}

export const useRoom = defineStore('room', {
  state: () => ({
    /* **不能叫 `open`**：会和 action `open()` 撞名（P3 地图踩过：
       赋值把 action 覆盖成布尔值，第二次打开就永远开不了）。 */
    isOpen: false,
    isFull: true,

    code: '',
    room: '',
    layerId: null,
    from: null,

    title: '房间布局',
    sub: '',
    errMsg: '',

    data: null,
    runs: null,
    marks: null,
    counts: { air: 0, solid: 0, slope: 0 },

    exits: [],
    exitN: '',
    exitNote: '',
    side: { rows: 0, layer: null, truncated: false, noCell: 0 },
    links: [],
    targets: [],
    hover: -1,

    order: [],
    index: -1,

    view: { scale: 1, fit: 1, tx: 0, ty: 0, cw: 0, ch: 0, dpr: 1 },

    show: { climb: true, beam: true, port: true, pipe: true, exit: true, den: true, creature: true },
    style: 'vector',
    styleShown: false,
    capable: {},

    live: null,
    liveFade: 1,
    flag: { kind: '', html: '', title: '' },
    hi: null,

    /* 后端按子区域提取的底色（写到 .rm-stage 的行内变量上，绘制代码读 computed style） */
    stageColors: null,

    /* 重绘信号：改了这个就说明"该重画了" */
    drawRev: 0,

    seq: 0,
    liveSeq: 0,
    busy: false
  }),

  getters: {
    /* 「3 / 22」这种位次。只有一间房时留空（旧实现也是空字符串）。 */
    posText(state) {
      const many = state.order.length > 1
      return many && state.index >= 0 ? (state.index + 1) + ' / ' + state.order.length : ''
    },
    prevOff(state) {
      return !(state.order.length > 1) || state.index <= 0
    },
    nextOff(state) {
      return !(state.order.length > 1) || state.index < 0 || state.index >= state.order.length - 1
    },
    subText(state) {
      return state.sub || ''
    }
  },

  actions: {
    /* ---------------- 打开 / 关闭 ---------------- */

    open(code, room, layerId, from) {
      const session = useSession()
      const key = String(code || '').toUpperCase()
      const name = String(room || '')
      if (!key || !name) return false

      const token = ++this.seq
      this.code = key
      this.room = name
      this.layerId = layerId || null
      this.from = from || null

      /* 换房间就把实机图状态清掉：旧图属于上一间房，留着会先闪一下再被换掉。
         序号 +1 让在途的渲染回包自动作废（它已经在算的那间房用户已经不要了）。 */
      this.liveSeq++
      this.live = null
      this.liveFade = 1
      hiDropLocal()
      if (prefetchTimer) { clearTimeout(prefetchTimer); prefetchTimer = 0 }

      this.data = null
      this.runs = null
      this.marks = null
      this.counts = { air: 0, solid: 0, slope: 0 }
      this.exits = []
      this.links = []
      this.targets = []
      this.hover = -1
      this.exitN = ''
      this.exitNote = ''
      this.side = { rows: 0, layer: null, truncated: false, noCell: 0 }
      this.errMsg = ''
      this.stageColors = null
      this.hi = null
      this.flag = { kind: '', html: '', title: '' }

      this.title = name
      this.sub = '正在读取布局…'
      this.isOpen = true

      this.adoptOrder(key, name)
      this.applyFull(this.isFull, true)
      this.showApply()
      this.bump()

      if (!hasBridge()) {
        this.sub = '无法显示'
        this.errMsg = '需要在桌面版里运行才能读取房间布局。'
        this.bump()
        return true
      }

      this.busy = true
      roomGeometry(key, name, this.layerId).then((res) => {
        if (token !== this.seq) return
        this.busy = false
        if (!res || !res.ok) {
          this.cardError(res)
          return
        }
        this.renderCard(res)
      }).catch((err) => {
        if (token !== this.seq) return
        this.busy = false
        this.cardError({ error: 'bridge', detail: String((err && err.message) || err) })
      })
      return true
    },

    close() {
      if (!this.isOpen) return
      this.isOpen = false
      if (prefetchTimer) { clearTimeout(prefetchTimer); prefetchTimer = 0 }
      this.data = null
      this.runs = null
      this.marks = null
      this.hover = -1
      this.links = []
      this.targets = []
      this.bump()
    },

    /* 顺序取自地图弹窗「当前标签」的那份清单（全部 / 未探索 / 已探索），
       所以卡片里的顺序和清单里看到的是同一个；不在清单里的房间单独成表。 */
    adoptOrder(code, name) {
      const ctx = window.__rwMapCtx
      const ctxCode = ctx && ctx.code
      const list = (ctx && ctx.order) || []
      this.order = (ctxCode === code && list && list.length) ? list.slice() : [name]
      let at = this.order.indexOf(name)
      if (at < 0) {
        this.order.unshift(name)
        at = 0
      }
      this.index = at
    },

    step(delta) {
      const target = this.order[this.index + delta]
      if (!target) return false
      this.open(this.code, target)
      return true
    },

    /* ---------------- 卡片内容 ---------------- */

    renderCard(res) {
      const session = useSession()
      const data = res
      this.data = markRaw(data)
      this.runs = markRaw(buildRuns(data))
      this.marks = markRaw(buildMarks(data))
      this.counts = countCells(data.cells)

      /* 底色跟区域地图同源（V1.15 №4）：后端把该房所在子区域的提取色算好放在
         `res.colors`，组件把它写到 `.rm-stage` 的行内变量上 —— 绘制代码读的就是
         它的 computed style，所以不用改绘制逻辑，也不会污染全局 :root。 */
      this.stageColors = (data.colors && data.colors.air)
        ? { air: data.colors.air, climb: data.colors.struct || '' }
        : null

      const meta = roomMetaOf(session.regions[this.code], this.room)
      const info = roomCampaignInfo(session.currentCampaign, this.code, this.room)
      this.sub = roomSubBits(data, meta, info, this.from).join(' · ')
      this.title = this.room
      this.errMsg = ''

      this.renderSide()
      this.bump()

      this.stylePaint()
      this.probeStyle()
      if (this.style === 'live') this.requestLive()
      this.schedulePrefetch()
    },

    cardError(res) {
      const kind = (res && res.error) || 'unknown'
      const known = {
        no_file: '这间房没有布局文件：该来源可能只导入了地图、没有房间数据。',
        missing_dir: '找不到房间目录。区域数据来自别的机器时会这样，重新导入一次区域数据即可。',
        no_region: '这个区域没有导入数据。',
        bridge: '需要在桌面版里运行才能读取房间布局。'
      }
      const msg = known[kind] || ('布局解析失败：' + ((res && res.detail) || kind))
      this.sub = '无法显示'
      this.errMsg = msg
      this.bump()
    },

    /* 右栏出口清单：行 → 画布格子的对应在这里一次算完，
       悬停 / 点击只查数组，不再重算。 */
    renderSide() {
      const session = useSession()
      if (!this.data) return
      const eff = effectiveRoom(session.regions[this.code], this.room)
      if (!eff) {
        this.exits = []
        this.links = []
        this.targets = []
        this.exitN = ''
        this.exitNote = ''
        this.side = { rows: 0, layer: null, truncated: false, noCell: 0, empty: true }
        this.bump()
        return
      }
      const ex = (eff.room && eff.room.exits) || []
      const truncated = eff.room.exitNumbering === 'truncated'
      this.links = exitLinks(ex, this.marks)
      this.targets = ex.map((e) => ((e && e.to) ? String(e.to) : null))

      const w = this.data.w
      const h = this.data.h
      let noCell = 0
      const rows = []
      for (let i = 0; i < ex.length; i++) {
        const to = ex[i].to || null
        const cellOk = !!(this.links[i] && this.links[i].ok)
        if (!cellOk) noCell++
        rows.push({
          i,
          n: i + 1,
          to,
          side: exitSide(ex[i], w, h),
          cellOk,
          title: '第 ' + (i + 1) + ' 号出口' +
            (to ? ' → ' + to + '（点击过去）' : '（没有连接）') +
            (cellOk ? '（悬停看画布高亮）' : '（本层画布没有对应出口格）')
        })
      }
      this.exits = rows
      this.exitN = ex.length + ' 个' + (truncated ? ' · 编号不全' : '')
      this.exitNote = (truncated
        ? '出口数与连接数不等：尾部编号没有去向（标「未知」），编号仍按位置保留。'
        : '') +
        (noCell ? '其中 ' + noCell + ' 个出口在本层画布上没有对应格子，悬停不会高亮。' : '') +
        '来源：' + eff.layerName
      this.side = { rows: ex.length, layer: eff.layerId, truncated, noCell }
      this.hover = -1
      this.bump()
    },

    /* ---------------- 全屏 / 紧凑 ---------------- */

    applyFull(on, silent) {
      this.isFull = !!on
      if (!silent) {
        useConfig().patchUi({ roomCardFull: !!on })
      }
      /* 切回紧凑时右栏整块隐藏，残留的悬停高亮必须一起收掉，
         否则画布上会留一个没人对应的徽章 */
      if (!on) this.hover = -1
      this.bump()
    },

    toggleFull() {
      this.applyFull(!this.isFull)
    },

    /* ---------------- 尺寸与视口 ---------------- */

    measure(cw, ch, dpr) {
      this.view.cw = Math.max(80, cw || 80)
      this.view.ch = Math.max(80, ch || 80)
      if (dpr) this.view.dpr = dpr
      this.resetView()
    },

    resetView() {
      if (!this.data) return
      const px = this.data.w
      const py = this.data.h
      const fit = Math.min(this.view.cw / px, this.view.ch / py)
      this.view.fit = fit
      this.view.scale = fit
      this.view.tx = (this.view.cw - px * fit) / 2
      this.view.ty = (this.view.ch - py * fit) / 2
      this.bump()
    },

    clampPan() {
      if (!this.data) return
      const v = this.view
      const px = this.data.w * v.scale
      const py = this.data.h * v.scale
      const m = 48
      v.tx = px <= v.cw ? (v.cw - px) / 2
        : Math.min(m, Math.max(v.cw - px - m, v.tx))
      v.ty = py <= v.ch ? (v.ch - py) / 2
        : Math.min(m, Math.max(v.ch - py - m, v.ty))
    },

    zoomAt(px, py, factor) {
      if (!this.data) return
      const v = this.view
      const min = v.fit * 0.9
      const max = v.fit * 16
      const next = Math.max(min, Math.min(max, v.scale * factor))
      if (Math.abs(next - v.scale) < 1e-5) return
      const k = next / v.scale
      v.tx = px - k * (px - v.tx)
      v.ty = py - k * (py - v.ty)
      v.scale = next
      this.clampPan()
      this.bump()
      this.hiSchedule()
    },

    zoomTo(mult) {
      if (!this.data) return false
      const v = this.view
      v.scale = Math.max(v.fit * 0.9, Math.min(v.fit * 16, (mult || 2) * v.fit))
      this.clampPan()
      this.bump()
      this.hiSchedule()
      return true
    },

    panBy(dx, dy) {
      this.view.tx += dx
      this.view.ty += dy
      this.clampPan()
      this.bump()
    },

    /* ---------------- 图例开关 ---------------- */

    showApply() {
      const off = useConfig().getUi('roomCardMarks', {}) || {}
      const next = {}
      Object.keys(RM_SHOW_DEF).forEach((k) => { next[k] = off[k] !== 0 })
      this.show = next
    },

    setShow(k, on) {
      if (!(k in this.show)) return false
      this.show = { ...this.show, [k]: !!on }
      const off = {}
      Object.keys(RM_SHOW_DEF).forEach((key) => { if (!this.show[key]) off[key] = 0 })
      useConfig().patchUi({ roomCardMarks: off })
      this.bump()
      return true
    },

    toggleShow(k) {
      return this.setShow(k, !this.show[k])
    },

    /* ---------------- 悬停 ---------------- */

    setHover(i) {
      const next = (i >= 0 && i < this.links.length) ? i : -1
      if (next === this.hover) return
      this.hover = next
      this.bump()
    },

    /* ---------------- 手动标记 / 不可达 ---------------- */

    markOf() {
      const table = useConfig().getUi('roomMarks', {}) || {}
      const bucket = table[this.code] || {}
      const v = bucket[String(this.room).toUpperCase()]
      return (v === 1 || v === -1) ? v : 0
    },

    setMark(val) {
      const config = useConfig()
      const table = JSON.parse(JSON.stringify(config.getUi('roomMarks', {}) || {}))
      const key = String(this.code).toUpperCase()
      const nm = String(this.room).toUpperCase()
      if (!table[key]) table[key] = {}
      if (val === 1 || val === -1) table[key][nm] = val
      else delete table[key][nm]
      if (!Object.keys(table[key]).length) delete table[key]
      config.patchUi({ roomMarks: table })
      this.bump()
      return true
    },

    excludedNow() {
      const session = useSession()
      const config = useConfig()
      const cat = String((session.currentCampaign || {}).slugcat || '').toUpperCase()
      const table = config.getUi('roomExcluded', {}) || {}
      const list = ((table[cat] || {})[this.code]) || []
      return list.indexOf(String(this.room).toUpperCase()) >= 0
    },

    toggleExclude() {
      const session = useSession()
      const config = useConfig()
      const cat = String((session.currentCampaign || {}).slugcat || '').toUpperCase()
      const table = JSON.parse(JSON.stringify(config.getUi('roomExcluded', {}) || {}))
      const key = String(this.code).toUpperCase()
      const nm = String(this.room).toUpperCase()
      const bucket = table[cat] || (table[cat] = {})
      const list = bucket[key] || (bucket[key] = [])
      const at = list.indexOf(nm)
      const was = at >= 0
      if (was) list.splice(at, 1)
      else list.push(nm)
      if (!list.length) delete bucket[key]
      if (!Object.keys(bucket).length) delete table[cat]
      config.patchUi({ roomExcluded: table })
      session.recompute()
      useUi().showToast((was ? '已恢复 ' : '已标记为 ') + this.room + (was ? '' : ' 不可达'))
      this.bump()
      return true
    },

    /* ---------------- 出口跳转 ---------------- */

    findRoom(name) {
      const session = useSession()
      const k = String(name == null ? '' : name).trim().toUpperCase()
      if (!k) return null
      if (nameIndexFor !== session.regions) {
        nameIndex = buildNameIndex(session.regions)
        nameIndexFor = session.regions
      }
      const code = nameIndex[k]
      return code ? { code, name: k } : null
    },

    followExit(i) {
      const ui = useUi()
      const e = this.exits[i]
      if (!e) return false
      if (!e.to) {
        ui.showToast('第 ' + (i + 1) + ' 号出口没有连接目标（编号不全，或本来就是断开的口）')
        return false
      }
      const hit = this.findRoom(e.to)
      if (!hit) {
        ui.showToast('目标房间 ' + e.to + ' 不在已导入的数据里')
        return false
      }
      this.open(hit.code, hit.name, null, {
        fromName: this.room, fromCode: this.code, exitIndex: i
      })
      return true
    },

    /* ---------------- 实机视图 ---------------- */

    slugcat() {
      const session = useSession()
      return (session.currentCampaign || {}).slugcat || ''
    },

    /* 位图密度按**设备像素**算，不是 CSS 像素：卡片宽度上限是 CSS 像素，
       但画布 backing store 乘了 dpr。渲染端有 20 px/tile 的上限，窄房间不会因此变大。 */
    liveFit() {
      return Math.round(1400 * (window.devicePixelRatio || 1))
    },

    liveKey(code, room) {
      return [code, room, this.layerId || '', this.slugcat(), this.liveFit()].join('|')
    },

    stylePaint() {
      /* 由组件读 show/style 渲染按钮态，这里只保证 style 值合法 */
      if (this.style !== 'live' && this.style !== 'vector') this.style = 'vector'
    },

    probeStyle() {
      if (!hasBridge()) {
        this.styleShown = false
        return
      }
      const code = this.code
      if (this.capable[code] === true) { this.styleShown = true; return }
      if (this.capable[code] === false) { this.styleShown = false; return }
      /* 探测回来之前不露头，免得闪一下又消失 */
      this.styleShown = false
      roomRenderInfo(code).then((res) => {
        const ok = !!(res && res.ok && res.available)
        this.capable = { ...this.capable, [code]: ok }
        if (this.code !== code) return
        this.styleShown = ok
        /* 探测说不可用、但配置里选的是实机：悄悄退回矢量，别停在永远出不来图的视图 */
        if (!ok && this.style === 'live') this.setStyle('vector', true)
        this.bump()
      }).catch(() => {
        this.capable = { ...this.capable, [code]: false }
        this.styleShown = false
        this.bump()
      })
    },

    setStyle(next, silent) {
      this.style = (next === 'live') ? 'live' : 'vector'
      if (!silent) useConfig().patchUi({ roomCardStyle: this.style })
      if (!this.data) { this.bump(); return this.style }
      if (this.style === 'live') {
        this.requestLive()
        this.schedulePrefetch()
      } else {
        hiDropLocal()
        this.hi = null
        this.flag = { kind: '', html: '', title: '' }
        this.bump()
      }
      return this.style
    },

    fadeIn() {
      const raf = window.requestAnimationFrame
      if (!raf) {
        this.liveFade = 1
        this.bump()
        return
      }
      const t0 = (window.performance && performance.now) ? performance.now() : Date.now()
      this.liveFade = 0
      const step = () => {
        const now = (window.performance && performance.now) ? performance.now() : Date.now()
        this.liveFade = Math.min(1, (now - t0) / 120)
        this.bump()
        if (this.liveFade < 1) raf(step)
      }
      raf(step)
    },

    failLive(res, err) {
      this.live = null
      const t = errText(res, err)
      this.flag = { kind: 'err', html: '<b>!</b> ' + t[0], title: t[1] }
      this.bump()
    },

    requestLive() {
      if (this.style !== 'live' || !this.data || !hasBridge()) return
      const code = this.code
      const room = this.room
      const seq = this.liveSeq
      const key = this.liveKey(code, room)

      const hit = liveCache[key]
      if (hit && hit.ok) {
        this.live = hit
        this.liveFade = 1
        this.flag = { kind: '', html: '', title: '' }
        this.bump()
        this.hiSchedule()
        return
      }

      this.live = null            /* 先退回矢量，任何时刻都不空屏 */
      this.flag = { kind: 'on', html: '渲染中…', title: '' }
      this.bump()

      roomRender(code, room, this.layerId, this.slugcat(), this.liveFit()).then((res) => {
        if (seq !== this.liveSeq || code !== this.code || room !== this.room) return
        if (res && res.error === 'superseded') return   /* 被更新的请求挤掉，那个会补上 */
        if (!res || !res.ok || !res.dataUrl) {
          this.failLive(res)
          return
        }
        const img = new Image()
        img.onload = () => {
          if (seq !== this.liveSeq || code !== this.code) return
          const rec = {
            ok: true, img, w: res.width, h: res.height,
            px: res.pxPerTile || 20, ms: res.ms || 0,
            src: res.source || '', cached: !!res.cached
          }
          liveRemember(key, rec)
          this.live = markRaw(rec)
          this.flag = { kind: '', html: '', title: '' }
          this.fadeIn()
          this.hiSchedule()
        }
        img.onerror = () => {
          if (seq !== this.liveSeq || code !== this.code) return
          this.live = null
          this.flag = {
            kind: 'err',
            html: '<b>!</b> 实机图解不开',
            title: '后端出图成功，但浏览器解不开这张 PNG（数据在传输中被截断？）。\n' +
              '可以重开一次房间试试；反复出现请把 room_render 的日志留下。'
          }
          this.bump()
        }
        img.src = res.dataUrl
      }).catch((err) => {
        if (seq !== this.liveSeq || code !== this.code) return
        this.failLive(null, err)
      })
    },

    reveal() {
      this.liveFade = 1
      this.bump()
      return true
    },

    /* ---------------- B 档：视口裁块 ---------------- */

    hiWantPx() {
      let need = Math.round(this.view.scale * (this.view.dpr || 1))
      if (need < 4) need = 4
      return Math.min(RM_HI_PX_MAX, need)
    },

    hiRect(px) {
      if (!this.data) return null
      const s = this.view.scale
      if (!(s > 0)) return null
      const pad = 4
      let tx0 = Math.floor((0 - this.view.tx) / s) - pad
      let ty0 = Math.floor((0 - this.view.ty) / s) - pad
      let tx1 = Math.ceil((this.view.cw - this.view.tx) / s) + pad
      let ty1 = Math.ceil((this.view.ch - this.view.ty) / s) + pad
      tx0 = Math.max(0, tx0)
      ty0 = Math.max(0, ty0)
      tx1 = Math.min(this.data.w, tx1)
      ty1 = Math.min(this.data.h, ty1)
      if (tx1 - tx0 < 2 || ty1 - ty0 < 2) return null
      return [tx0, ty0, tx1, ty1]
    },

    hiCapRect(rect, px) {
      /* 单边超过 RM_HI_SIDE_MAX 就先降密度：带宽比清晰度更先撑不住 */
      const w = (rect[2] - rect[0]) * px
      const h = (rect[3] - rect[1]) * px
      const over = Math.max(w / RM_HI_SIDE_MAX, h / RM_HI_SIDE_MAX, 1)
      if (over > 1.0001) px = Math.max(4, Math.floor(px / over))
      return px
    },

    hiSchedule() {
      if (hiTimer) clearTimeout(hiTimer)
      hiTimer = setTimeout(() => { hiTimer = 0; this.hiRequest() }, 220)
    },

    hiRequest() {
      if (this.style !== 'live' || !this.data || !this.live || !this.live.ok || !this.live.img) return
      if (!hasBridge()) return
      const px0 = this.hiWantPx()
      const full = this.live.px || 20
      if (px0 <= full + 0.5) return                     /* 整图已经够密，白渲 */
      let rect = this.hiRect(px0)
      if (!rect) return
      /* 裁块超过整间的 80% 就别裁了：省不下多少，还会和整图差一份缓存 */
      const area = (rect[2] - rect[0]) * (rect[3] - rect[1])
      if (area >= this.data.w * this.data.h * 0.8) return
      const px = this.hiCapRect(rect, px0)
      if (px <= full + 0.5) return

      const key = [this.code, this.room, this.layerId || '', this.slugcat(), px,
        rect[0], rect[1], rect[2], rect[3]].join('|')
      if (key === hiKey) return
      const hit = hiCache[key]
      if (hit) {
        this.hi = hit
        hiKey = key
        this.bump()
        return
      }

      const seq = ++hiSeq
      const code = this.code
      const room = this.room
      roomRender(code, room, this.layerId, this.slugcat(), 0, rect, px).then((res) => {
        if (seq !== hiSeq || code !== this.code || room !== this.room) return
        if (!res || !res.ok || !res.dataUrl) return     /* 失败就继续用整图，不吭声 */
        const img = new Image()
        img.onload = () => {
          if (seq !== hiSeq || code !== this.code || room !== this.room) return
          const cp = res.crop || rect
          const rec = {
            img, px: res.pxPerTile || px,
            tx: cp[0], ty: cp[1], tw: cp[2] - cp[0], th: cp[3] - cp[1]
          }
          rec.bytes = (res.width || 0) * (res.height || 0) * 4
          hiCache[key] = rec
          hiBytes += rec.bytes
          hiOrder.push(key)
          while (hiOrder.length > 6 || (hiBytes > 24 * 1024 * 1024 && hiOrder.length > 1)) {
            const goneKey = hiOrder.shift()
            const goneRec = hiCache[goneKey]
            if (goneRec && goneRec.bytes) hiBytes -= goneRec.bytes
            delete hiCache[goneKey]
          }
          this.hi = markRaw(rec)
          hiKey = key
          this.bump()
        }
        img.src = res.dataUrl
      }).catch(() => {})
    },

    /* ---------------- 预取 ---------------- */

    /* 开卡后 300 ms，把右栏那几个出口指向的房间排进后台队列。
       用户在真正点击之前什么都不用等 —— 队列由后端 worker 消费，我们不等它的结果。
       一间房平均 2.44 个出口，取前 3 个就能覆盖绝大多数跳转。 */
    schedulePrefetch() {
      if (prefetchTimer) { clearTimeout(prefetchTimer); prefetchTimer = 0 }
      if (this.style !== 'live' || !hasBridge()) return
      const targets = []
      for (let i = 0; i < this.targets.length && targets.length < 3; i++) {
        const t = this.targets[i]
        if (t && targets.indexOf(t) < 0) targets.push(t)
      }
      if (!targets.length) return
      const code = this.code
      const token = this.seq
      const layer = this.layerId
      const slug = this.slugcat()
      const fit = this.liveFit()
      prefetchTimer = setTimeout(() => {
        prefetchTimer = 0
        if (token !== this.seq || code !== this.code) return
        roomPrefetch(code, targets, layer, slug, fit).catch(() => {})
      }, 300)
    },

    /* ---------------- 配色 ---------------- */

    applyPalette() {
      const config = useConfig()
      applyRoomPalette(config.getUi('roomPalette', {}), config.theme)
      this.bump()
    },

    /* 清掉前端两级缓存（整图 L1 + 放大裁块），但**保留当前正显示的这张**。
     *
     * 「区域数据」弹窗的「清理房间渲染缓存」按钮要的效果是「空间回来了，画面没变」：
     * 清了又立刻重渲一遍等于白清，用户只会看到一下闪光。所以 live 状态不动，
     * 只把缓存账本归零 + 丢掉裁块，再重绘一次（否则画布上还挂着已经删掉的裁块位图）。 */
    dropCaches() {
      roomCacheClearL1()
      this.hi = null
      this.bump()
    },

    /* ---------------- 内部 ---------------- */

    bump() {
      this.drawRev++
    }
  }
})

/* 错误码 → 人话。后端只保证「码」稳定，句子留在这里：改文案不用动 Python。 */
const RM_ERR_TEXT = {
  no_texture: ['没有地形纹理', '这间房缺地形图（_1.png）。多半是模组没带图，或游戏文件不完整；\n与存档内容无关，房间卡的其他信息照常可用。'],
  missing_dir: ['找不到房间目录', '这个区域记下的房间目录不在本机了（换机器、卸了模组或挪过目录）。\n重新导入一次区域数据即可恢复。'],
  no_file: ['找不到房间文件', '这间房的 .txt 不在当前来源里。可能是这个来源被关掉了，\n或该房间属于另一个来源。'],
  no_region: ['区域数据未导入', '还没有这个区域的数据，先去「区域数据」导入一次。'],
  no_palette: ['缺调色板', '这个区域的 palettes/palette*.png 找不到，渲不出颜色。\n模组通常自己带一张，缺的话只能是模组素材不全。'],
  bad_texture: ['地形图格式异常', '地形纹理的通道数或尺寸不对，文件可能已损坏。'],
  bad_png: ['素材文件损坏', '解码 PNG 失败，文件可能不完整。'],
  unsupported_png: ['素材格式不支持', '这张 PNG 的色彩类型目前解不了（例如带交错的位深变体）。'],
  io: ['素材读不出来', '读文件时出错：文件被占用、权限不足，或磁盘有问题。'],
  unparsable: ['房间文件解析失败', '房间 .txt 的结构不完整，可能文件被截断。'],
  render_failed: ['渲染出错', '渲染过程中抛了异常，细节见下方。'],
  aborted: ['已取消', '这次渲染被更新的请求打断；正常情况下会立刻重来，不用管。'],
  bad_room: ['房间名为空', '没有拿到房间名。']
}

function errText(res, err) {
  const code = String((res && res.error) || '')
  let detail = String((res && res.detail) || '')
  if (err) detail = detail || String((err && err.message) || err)
  const hit = RM_ERR_TEXT[code]
  if (!hit) {
    return ['实机图不可用', (code ? '错误码：' + code : '没有拿到错误码') + (detail ? '\n' + detail : '')]
  }
  return [hit[0], hit[1] + (detail ? '\n\n技术细节：' + detail : '')]
}
