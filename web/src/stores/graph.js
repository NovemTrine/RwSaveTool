/* 关系图（区域拓扑 / 世界拓扑）的状态与主循环。
 *
 * 与地图 / 房间卡不同，这里的**物理状态不放 Pinia**：每帧要改几百个 `x/y/vx/vy/alpha`，
 * 变成响应式代理会把主循环拖慢一个量级，而且没有任何视图需要逐帧订阅它。
 * 所以 G 是模块级的普通对象，store 只暴露"模板要渲染的少量值"（打开态、统计、筛选、百分比）。
 *
 * 四件事决定了这张图能不能和旧实现长得一样，顺序也不能换：
 *   1. `seedNodes` 固定种子 → 同一份数据同一形状；
 *   2. `warmUp(200)` 静默跑一遍 → 量出最终范围给 fit 用（不 warm 就会用"一团圆点"去 fit）；
 *   3. `fitView` 定 kFit → 之后所有"相对缩放"都以它为 100%；
 *   4. `restage` 把全员缩回中心 → 接下来这一遍才是**看得见**的展开。
 */

import { defineStore } from 'pinia'

import { useSession } from './session.js'
import { useConfig } from './config.js'
import { useUi } from './ui.js'
import { useRoom } from './room.js'
import { useMap } from './map.js'
import { regionRoomSets } from '../domain/completion.js'
import {
  optsOf, colorsOf, seedNodes, buildRegionGraph, buildWorldGraph,
  nodeShown, nodeLabel, gxRgb, GX_SETTLE_TICKS, GX_EASE_TICKS, GX_SETTLE_SPEED,
  GX_ALPHA_DECAY, GX_DRAG_RADIUS
} from '../domain/graphModel.js'
import { stepGraph, warmUp } from '../domain/graphForce.js'
import {
  drawGraph, fitView, bounds, gxRel, nodeSize, labelCrowd, easeNodes, revealStep
} from '../domain/graphDraw.js'

/* 全局图状态（非响应式，见文件头） */
export let G = null

export function graphState() {
  return G
}

function newGraph(cfg) {
  const g = {
    code: cfg.code, rd: cfg.rd, campaign: cfg.campaign, world: !!cfg.world,
    opts: cfg.opts, col: cfg.col, theme: cfg.theme,
    nodes: cfg.data.nodes, edges: cfg.data.edges, adj: cfg.data.adj,
    idx: cfg.data.idx, stats: cfg.data.stats,
    view: { k: 1, x: 0, y: 0 }, prev: { k: 1, x: 0, y: 0 },
    targetK: 1, zoomSX: 0, zoomSY: 0,
    alpha: 1, alphaTarget: 0, force: null,
    ticks: 0, speed: 0, frozen: false, calm: 0, budget: 0,
    hover: -1, sel: -1, lit: -1, drag: null,
    pan: null, panvX: 0, panvY: 0, avgDt: 16, lastMove: 0,
    idle: 0, dpr: 1, raf: 0, kFit: 1, pctShown: '',
    eAlpha: [], startIdx: -1,
    canvas: null, stage: null,
    play: {
      on: false, staged: false, i: -1, seq: [], timer: 0, trail: [], target: [],
      shown: 0, seg: 1, segTotal: 1
    }
  }
  g.nodes.forEach((n) => {
    n.cr = 0; n.cg = 0; n.cb = 0; n.tint = null
    n.alpha = 0; n.base = 0; n.revealed = false; n.moveText = 0
    n.labA = 1; n.crowd = 0
  })
  g.edges.forEach(() => g.eAlpha.push(1))
  return g
}

function applyForce(g) {
  const o = g.opts
  g.force = {
    center: c0(o.center, 0.01),
    link: c0(o.link, 0.01),
    dist: o.dist,
    charge: -Math.max(1, repelActual(o.repel))
  }
}

function c0(v, t) {
  v = Math.max(0, Math.min(1, v))
  return (Math.pow(t, 1 - v) - t) / (1 - t)
}

function repelActual(v) {
  const x = Math.max(0.5, v)
  return x * x * x
}

export const useGraph = defineStore('graph', {
  state: () => ({
    isOpen: false,
    world: false,
    code: '',
    title: '',
    sub: '',
    stats: null,
    filter: 'all',
    orphan: 1,
    reachMode: 'reach',
    pct: '100%',
    playing: false,
    opts: null,
    col: null,
    seqLen: 0,
    index: -1,
    lit: 0,
    gap: 120,
    speed: 1,
    order: 'geo',
    start: 'gate',
    mode: 'all',
    /* 模板需要重绘时自增（筛选项、图例色等非逐帧值） */
    rev: 0,
    /* 每次 boot 自增：组件靠它知道"换图了，要重新量尺寸/attach" */
    bootSeq: 0
  }),

  actions: {
    /* ---------------- 打开 ---------------- */

    openRegion(code, focus) {
      const session = useSession()
      const ui = useUi()
      const key = String(code || '').toUpperCase()
      const rd = session.regions[key]
      if (!rd) {
        ui.showToast('该区域没有导入数据')
        return false
      }
      const campaign = session.currentCampaign
      const sets = regionRoomSets(rd, campaign ? campaign.slugcat : '')
      const marks = useConfig().getUi('roomMarks', {}) || {}
      const data = buildRegionGraph({ rd, campaign, sets, marks })
      if (!data) {
        ui.openModal('region-graph', {
          title: '区域拓扑 · ' + key,
          sub: (rd.zh || rd.nameZh || ''),
          props: { empty: true, code: key },
          full: true
        })
        return false
      }
      ui.openModal('region-graph', {
        title: '区域拓扑 · ' + key,
        sub: this.subOf(rd, campaign, { stats: data.stats }),
        full: true
      })
      this.boot({
        code: key, rd, campaign, data, focus: focus || '',
        world: false, theme: useConfig().theme
      })
      return true
    },

    openWorld() {
      const session = useSession()
      const ui = useUi()
      const campaign = session.currentCampaign
      if (!campaign) {
        ui.showToast('先打开一个存档')
        return false
      }
      const config = useConfig()
      const marks = config.getUi('roomMarks', {}) || {}
      const slugcat = campaign.slugcat
      const data = buildWorldGraph({
        campaign,
        regions: session.regions,
        regionList: session.regionList,
        regionPick: session.regionPick || {},
        regionReach: session.regionReach || { regions: {} },
        slugcat,
        marks,
        setsOf: (rd) => regionRoomSets(rd, slugcat)
      })
      if (!data || !data.nodes.length) {
        ui.showToast('这个存档没有可用的区域数据')
        return false
      }
      const den = String(campaign.denPos || '').toUpperCase()
      const focus = den ? den.split('_')[0] : ''
      const sub = '以区域为节点、业力门为连线 · ' + data.stats.rooms + ' 个区域（可达 ' +
        (data.stats.reach || 0) + '） · ' + data.stats.edges + ' 条通道 · 有活动 ' +
        (data.stats.touched || 0) + ' 个 · 角色：' + campaign.slugcat
      ui.openModal('region-graph', {
        title: '世界拓扑', sub, props: { world: true }, full: true
      })
      this.boot({ code: '', rd: null, campaign, data, focus, world: true, theme: config.theme })
      return true
    },

    boot(cfg) {
      const config = useConfig()
      const opts = optsOf(config.getUi('graph', {}))
      const col = colorsOf(config.getUi('graphColors', {}), cfg.theme)
      const g = newGraph({ ...cfg, opts, col })
      g.cv = {}
      Object.keys(col).forEach((k) => { g.cv[k] = gxRgb(col[k]) })
      applyForce(g)
      G = g

      this.isOpen = true
      this.world = !!cfg.world
      this.code = cfg.code || ''
      this.stats = g.stats
      this.opts = opts
      this.col = col
      this.filter = opts.view || 'all'
      this.orphan = opts.orphan
      this.reachMode = opts.reachMode || 'reach'
      this.gap = opts.gap
      this.speed = opts.speed
      this.order = opts.order
      this.start = opts.start
      this.mode = opts.mode
      this.title = cfg.world ? '世界拓扑' : ('区域拓扑 · ' + cfg.code)
      this.sub = cfg.world ? '' : this.subOf(cfg.rd, cfg.campaign, g)
      this.bootSeq++
      this.rev++

      /* 起点：世界拓扑用存档雨眠点，区域拓扑默认业力门 */
      if (cfg.focus && g.idx[String(cfg.focus).toUpperCase()] != null) {
        g.sel = g.idx[String(cfg.focus).toUpperCase()]
        opts.start = 'custom'
        this.opts = { ...opts }
        this.start = 'custom'
      }
      this.setStart(opts.start, false)

      /* 尺寸要等 DOM 出来（组件 mount 之后调 size） */
    },

    subOf(rd, campaign, g) {
      const st = g.stats
      const parts = [st.rooms + ' 间', st.edges + ' 条连接', '已探索 ' + st.visited + ' / ' + st.rooms]
      if (st.isolated) parts.push('无连接 ' + st.isolated)
      if (st.variant) parts.push('变体：' + st.variant)
      if (campaign) parts.push('角色：' + campaign.slugcat)
      return parts.join(' · ')
    },

    /* 组件挂载后把画布交给 store，再完成"量尺寸 → warm → fit → 缩回中心 → 起循环" */
    attach(canvas, stage) {
      if (!G) return
      G.canvas = canvas
      G.stage = stage
      this.size()
      if (this.world) {
        const pg = document.querySelector('.gx-playgrp')
        if (pg) pg.style.display = 'none'
        const bk = document.getElementById('gx-back')
        if (bk) bk.style.display = 'none'
        const rw = document.getElementById('gx-reach-wrap')
        if (rw) rw.hidden = false
      }
      warmUp(G, 200)       /* 只为量出"最终会长多大"，用来定 fit */
      fitView(G)
      this.restage()
      this.queue()
    },

    close() {
      if (G && G.raf) cancelAnimationFrame(G.raf)
      if (G && G.play.timer) clearTimeout(G.play.timer)
      G = null
      this.isOpen = false
      this.stats = null
      this.playing = false
    },

    /* ---------------- 尺寸 ---------------- */

    size() {
      if (!G || !G.stage || !G.canvas) return
      const w = G.stage.clientWidth
      const h = G.stage.clientHeight
      G.dpr = window.devicePixelRatio || 1
      G.cw = w
      G.ch = h
      G.canvas.width = Math.max(1, Math.round(w * G.dpr))
      G.canvas.height = Math.max(1, Math.round(h * G.dpr))
      G.canvas.style.width = w + 'px'
      G.canvas.style.height = h + 'px'
    },

    resize() {
      if (!G) return
      this.size()
      this.changed()
    },

    /* ---------------- 物理与循环 ---------------- */

    restage() {
      if (!G) return
      seedNodes(G.nodes)
      G.alpha = 1
      G.alphaTarget = 0
      G.ticks = 0
      G.speed = 0
      G.frozen = false
      G.calm = 0
      G.budget = 0
      G.nodes.forEach((n) => { n.revealed = false; n.base = 0; n.alpha = 0 })
      G.eAlpha = G.eAlpha.map(() => 0)
    },

    reheat(a) {
      if (!G) return
      G.frozen = false
      G.calm = 0
      G.alpha = Math.max(G.alpha, a == null ? 0.9 : a)
    },

    changed() {
      if (!G) return
      G.idle = 0
      this.queue()
    },

    queue() {
      if (G && !G.raf) G.raf = requestAnimationFrame(() => this.frame())
    },

    frame() {
      if (!G) return
      G.raf = 0
      if (G.idle > 60) return          /* 连续 60 帧没变化 → 休眠，零占用 */

      let active = false
      if (!G.frozen) {
        /* 前段一步当三步跑（从一点炸开的阶段），后段两步：肉眼看到的是"摊开"，
           实际迭代次数够它走到平衡点，不会停在半路。 */
        const base = (G.ticks || 0) < GX_EASE_TICKS ? 1 : 3
        const rate = base * Math.max(0.1, Math.min(3, G.opts.settle || 1))
        G.budget = (G.budget || 0) + rate
        let guard = 0
        while (G.budget >= 1 && guard++ < 30) {
          if (G.frozen) break
          G.budget -= 1
          stepGraph(G)
          if (!G.opts.idle) {
            if ((G.ticks || 0) >= GX_SETTLE_TICKS && (G.speed || 0) < GX_SETTLE_SPEED) G.frozen = true
            if ((G.speed || 0) < GX_SETTLE_SPEED) G.calm++
            else G.calm = 0
            if (G.calm > 18) G.frozen = true
          }
        }
        active = true
      }
      this.updateZoom()
      if (this.panInertia()) active = true
      if (!G.play.staged && revealStep(G)) active = true
      labelCrowd(G)
      easeNodes(G)
      if (G.play.on) active = true
      drawGraph(G)
      this.syncLit()

      if (active || G.play.on) G.idle = 0
      G.idle++
      this.queue()
    },

    syncLit() {
      if (!G) return
      let n = 0
      for (let i = 0; i < G.nodes.length; i++) if (G.nodes[i].base) n++
      if (n !== this.lit) this.lit = n
    },

    /* ---------------- 缩放 / 平移 ---------------- */

    rel() {
      return G ? gxRel(G) : 1
    },

    updateZoom() {
      if (!G) return
      const t = Math.max(G.kFit / 8, Math.min(G.kFit * 8, G.targetK))
      G.targetK = t
      let s = G.view.k
      let px = G.view.x
      let py = G.view.y
      if (Math.abs(s / t - 1) >= 0.01) {
        let cx = G.zoomSX
        let cy = G.zoomSY
        if (!cx && !cy) { cx = G.cw / 2; cy = G.ch / 2 }
        const wx = (cx - px) / s
        const wy = (cy - py) / s
        s = s * 0.85 + t * 0.15
        px = cx - wx * s
        py = cy - wy * s
        G.view.k = s
        G.view.x = px
        G.view.y = py
        G.idle = 0
      } else if (Math.abs(s - t) > 1e-9) {
        let cx2 = G.zoomSX
        let cy2 = G.zoomSY
        if (!cx2 && !cy2) { cx2 = G.cw / 2; cy2 = G.ch / 2 }
        const wx2 = (cx2 - px) / s
        const wy2 = (cy2 - py) / s
        G.view.k = t
        G.view.x = cx2 - wx2 * t
        G.view.y = cy2 - wy2 * t
      }
      const txt = Math.round(gxRel(G) * 100) + '%'
      if (txt !== G.pctShown) {
        G.pctShown = txt
        this.pct = txt
      }
    },

    zoomAt(sx, sy, factor) {
      if (!G) return
      G.zoomSX = sx
      G.zoomSY = sy
      G.targetK = Math.max(G.kFit / 8, Math.min(G.kFit * 8, G.view.k * factor))
      this.changed()
    },

    zoomTo(mult) {
      if (!G) return
      G.zoomSX = G.cw / 2
      G.zoomSY = G.ch / 2
      G.targetK = Math.max(G.kFit / 8, Math.min(G.kFit * 8, G.kFit * (mult || 1)))
      this.changed()
    },

    resetZoom() {
      if (!G) return
      G.zoomSX = G.cw / 2
      G.zoomSY = G.ch / 2
      G.targetK = G.kFit
      this.changed()
    },

    panInertia() {
      if (!G) return false
      if (G.pan) return false
      if (Math.abs(G.panvX) < 1e-3 && Math.abs(G.panvY) < 1e-3) {
        G.panvX = 0
        G.panvY = 0
        return false
      }
      G.view.x += 1000 * G.panvX / 60
      G.view.y += 1000 * G.panvY / 60
      G.panvX *= 0.9
      G.panvY *= 0.9
      return true
    },

    /* ---------------- 命中 / 悬停 / 拖拽 ---------------- */

    nodeAt(sx, sy) {
      if (!G) return -1
      let best = -1
      let bestD = Infinity
      for (let i = 0; i < G.nodes.length; i++) {
        const n = G.nodes[i]
        if (!nodeShown(n, G.opts) || n.alpha <= 0.05) continue
        const nx = n.x * G.view.k + G.view.x
        const ny = n.y * G.view.k + G.view.y
        const r = nodeSize(G, n) + 4
        const d = (nx - sx) * (nx - sx) + (ny - sy) * (ny - sy)
        if (d <= r * r && d < bestD) { bestD = d; best = i }
      }
      return best
    },

    hoverAt(sx, sy) {
      if (!G || G.drag) return
      const i = this.nodeAt(sx, sy)
      if (i === G.hover) return
      G.hover = i
      G.mouseSX = sx
      G.mouseSY = sy
      this.changed()
    },

    down(sx, sy) {
      if (!G) return
      const hit = this.nodeAt(sx, sy)
      G.drag = { hit, sx, sy, moved: false, ox: 0, oy: 0 }
      G.suppressClick = false
      if (hit >= 0) {
        G.sel = hit
        const n = G.nodes[hit]
        G.drag.ox = n.x
        G.drag.oy = n.y
      } else {
        G.pan = { sx, sy, x: G.view.x, y: G.view.y }
        G.panvX = 0
        G.panvY = 0
      }
      this.changed()
    },

    move(sx, sy) {
      if (!G) return
      G.mouseSX = sx
      G.mouseSY = sy
      const d = G.drag
      if (d && d.hit >= 0) {
        const dx = sx - d.sx
        const dy = sy - d.sy
        if (!d.moved && dx * dx + dy * dy > GX_DRAG_RADIUS * GX_DRAG_RADIUS) {
          d.moved = true
          /* 拖过之后的那个 click 必须吞掉：真实浏览器会在 mouseup 后合成 click，
             不吞就会"拖完手一松直接弹进房间卡" */
          G.suppressClick = true
        }
        if (d.moved) {
          const n = G.nodes[d.hit]
          n.fx = n.x = d.ox + dx / G.view.k
          n.fy = n.y = d.oy + dy / G.view.k
          n.vx = 0
          n.vy = 0
          this.reheat(0.6)
          this.changed()
        }
        return
      }
      if (G.pan) {
        const dx = sx - G.pan.sx
        const dy = sy - G.pan.sy
        G.view.x = G.pan.x + dx
        G.view.y = G.pan.y + dy
        G.panvX = dx / Math.max(1, G.cw) / 6
        G.panvY = dy / Math.max(1, G.ch) / 6
        this.changed()
        return
      }
      this.hoverAt(sx, sy)
    },

    up() {
      if (!G) return
      const d = G.drag
      G.drag = null
      G.pan = null
      if (!d) return
      if (d.hit >= 0 && !d.moved) return   /* 单击交给 click 事件（见 clickAt） */
      if (d.hit >= 0 && d.moved) {
        const n = G.nodes[d.hit]
        if (G.opts.pin) {
          /* 「拖动后固定」打开：钉在松手的位置 */
          n.fx = n.x
          n.fy = n.y
        } else {
          /* 默认松手后交回力导向 */
          n.fx = null
          n.fy = null
        }
        this.reheat(0.5)
        this.changed()
      }
    },

    /* 单击节点 → 开卡（2026-11-07 起的约定；双击只留给空白重排）。
       脚本派发的是 `MouseEvent('click')`，不是 mousedown/up —— 所以判定必须挂在这里。 */
    clickAt(sx, sy) {
      if (!G) return
      if (G.suppressClick) {
        G.suppressClick = false
        return
      }
      const i = this.nodeAt(sx, sy)
      if (i < 0) return
      this.openNode(i)
    },

    openNode(i) {
      if (!G || !G.nodes[i]) return
      const n = G.nodes[i]
      const code = G.code
      const world = this.world
      this.playStop()
      this.close()
      useUi().closeModal()
      if (world) {
        useMap().open(n.name)
        return
      }
      useRoom().open(code, n.name)
    },

    /* ---------------- 筛选 ---------------- */

    setView(v) {
      if (!G) return
      G.opts.view = v
      this.filter = v
      this.persist()
      G.idle = 0
      this.changed()
    },

    setOrphan(on) {
      if (!G) return
      G.opts.orphan = on ? 1 : 0
      this.orphan = G.opts.orphan
      this.persist()
      this.changed()
    },

    setReach(v) {
      if (!G) return
      G.opts.reachMode = v
      this.reachMode = v
      this.persist()
      this.changed()
    },

    setStart(v, persist) {
      if (!G) return
      G.opts.start = v
      this.start = v
      const idx = this.startIndex(v)
      G.startIdx = idx
      if (persist !== false) this.persist()
      this.changed()
    },

    startIndex(kind) {
      if (!G) return -1
      if (kind === 'custom' && G.sel >= 0) return G.sel
      const nodes = G.nodes
      if (kind === 'shelter') {
        for (let i = 0; i < nodes.length; i++) if (nodes[i].shelter) return i
      }
      if (kind === 'gate') {
        for (let i = 0; i < nodes.length; i++) if (nodes[i].gate) return i
      }
      if (kind === 'den') {
        for (let i = 0; i < nodes.length; i++) if (nodes[i].visited) return i
      }
      return nodes.length ? 0 : -1
    },

    /* ---------------- 播放（DFS 逐个出现） ---------------- */

    buildSeq() {
      if (!G) return
      const start = this.startIndex(G.opts.start)
      G.startIdx = start
      const seq = []
      if (start < 0) { G.play.seq = seq; this.seqLen = 0; return }
      const seen = new Uint8Array(G.nodes.length)
      /* 起点按 order 决定先走哪条边：geo = 离起点近的邻居优先，name = 房号字典序 */
      const order = G.opts.order
      const walk = (i) => {
        seen[i] = 1
        seq.push(i)
        let nb = (G.adj[i] || []).slice()
        if (order === 'deg') nb.sort((a, b) => G.nodes[b].deg - G.nodes[a].deg)
        else if (order === 'name') nb.sort((a, b) => (G.nodes[a].name < G.nodes[b].name ? -1 : 1))
        else {
          const p = G.nodes[i]
          nb.sort((a, b) => {
            const na = G.nodes[a]
            const nb2 = G.nodes[b]
            return ((na.x - p.x) ** 2 + (na.y - p.y) ** 2) - ((nb2.x - p.x) ** 2 + (nb2.y - p.y) ** 2)
          })
        }
        for (const j of nb) if (!seen[j]) walk(j)
      }
      walk(start)
      /* 连通分量之外的点也要出现，否则"播完所有节点都还在"这条会少一截 */
      if (G.opts.mode === 'all') {
        for (let i = 0; i < G.nodes.length; i++) if (!seen[i]) walk(i)
      }
      /* 只走已探索：把未探索的剔掉 */
      const list = (G.opts.mode === 'visited') ? seq.filter((i) => G.nodes[i].visited) : seq
      G.play.seq = list
      this.seqLen = list.length
      G.play.seg = 1
      G.play.segTotal = 1
    },

    playToggle() {
      if (!G) return
      if (G.play.on) {
        this.playStop()
        return
      }
      this.buildSeq()
      if (!G.play.seq.length) return
      /* 播之前先把全员收起来，再逐个放出 */
      G.nodes.forEach((n) => { n.base = 0; n.revealed = true; n.alpha = 0 })
      G.play.on = true
      G.play.staged = true
      G.play.i = -1
      G.play.trail = []
      G.play.shown = 0
      this.playing = true
      this.stepPlay()
      this.changed()
    },

    stepPlay() {
      if (!G || !G.play.on) return
      const p = G.play
      p.i++
      if (p.i >= p.seq.length) {
        /* 播完：全部留下（旧实现曾经在 2 秒后整体清空过，那是 bug） */
        G.nodes.forEach((n) => { n.base = 1 })
        this.playStop(true)
        return
      }
      const i = p.seq[p.i]
      G.nodes[i].base = 1
      G.nodes[i].revealed = true
      if (G.nodes[i].alpha < 0.05) G.nodes[i].alpha = 0
      p.trail.push(i)
      p.shown = p.trail.length
      this.index = p.i
      this.changed()
      p.timer = setTimeout(() => this.stepPlay(), Math.max(30, G.opts.gap))
    },

    playStop(done) {
      if (!G) return
      if (G.play.timer) { clearTimeout(G.play.timer); G.play.timer = 0 }
      G.play.on = false
      G.play.staged = false
      this.playing = false
      if (!done) G.play.trail = []
      this.changed()
    },

    /* ---------------- 配置 / 重排 ---------------- */

    /* 力参数改了要重算 force 并重新加热，否则改了滑块图不动 */
    applyForceNow() {
      if (!G) return
      applyForce(G)
      this.changed()
    },

    /* 主题/配色改了：把十六进制重新解析成 rgb（绘制用的是 G.cv 里的数字） */
    applyColors() {
      if (!G) return
      G.cv = {}
      Object.keys(G.col).forEach((k) => { G.cv[k] = gxRgb(G.col[k]) })
      G.theme = useConfig().theme
      this.changed()
    },

    /* 悬停中的房号（给 `#gx-tip` 用） */
    hoverName() {
      if (!G || G.hover < 0) return ''
      return nodeLabel(G.nodes[G.hover], G.world)
    },

    persist() {
      if (!G) return
      const o = { ...G.opts }
      useConfig().patchUi({ graph: o })
    },

    /* 把布局退回「刚展开完」的确定状态（同种子 → 同一形状）。
       回归脚本靠它做「拖动拉力 1× vs 4×」这类 A/B：两次拖动起点必须一致。 */
    reload() {
      if (!G) return false
      G.nodes.forEach((n) => { n.fx = null; n.fy = null })
      this.restage()
      warmUp(G, GX_SETTLE_TICKS)
      fitView(G)
      G.alpha = 0
      G.alphaTarget = 0
      G.ticks = 0
      G.speed = 0
      G.calm = 99
      G.frozen = true
      G.nodes.forEach((n) => { n.base = 1; n.revealed = true; n.alpha = 1 })
      G.eAlpha = G.eAlpha.map(() => 1)
      this.changed()
      return true
    },

    biggestGraph() {
      const session = useSession()
      const campaign = session.currentCampaign
      let best = ''
      let bestN = 0
      Object.keys(session.regions || {}).forEach((code) => {
        const rd = session.regions[code]
        if (!rd || !rd.layers) return
        if (!rd.layers.some((L) => !!L.enabled && (L.rooms || []).length)) return
        const sets = regionRoomSets(rd, campaign ? campaign.slugcat : '')
        const n = sets ? sets.total : 0
        if (n > bestN) { bestN = n; best = code }
      })
      return { code: best, rooms: bestN }
    },

    /* 导出整张图为 PNG：按包围盒 + 58px 标签留白定视口，dpr 提到 3×（封顶 30MP）。 */
    exportPng(scale, opts) {
      const o = opts || {}
      const done = (info) => { if (o.done) o.done(info) }
      if (!G || !G.nodes || !G.nodes.length) {
        done({ ok: false, error: 'empty' })
        return false
      }
      const b = bounds(G)
      if (!b) {
        done({ ok: false, error: 'empty' })
        return false
      }
      const pad = 58
      const k = G.kFit || 1
      const cssW = Math.max(1, (b.x1 - b.x0 + pad * 2) * k)
      const cssH = Math.max(1, (b.y1 - b.y0 + pad * 2) * k)
      let s = Math.max(scale || 3, 3000 / Math.max(1, cssW))
      s = Math.max(1, Math.min(4, s, Math.sqrt(30e6 / Math.max(1, cssW * cssH))))
      const cv = document.createElement('canvas')
      cv.width = Math.max(1, Math.round(cssW * s))
      cv.height = Math.max(1, Math.round(cssH * s))
      const dark = document.documentElement.getAttribute('data-theme') !== 'light'
      const bg = dark ? '#0b0e13' : '#f6f8fb'
      const bak = {
        cw: G.cw, ch: G.ch, dpr: G.dpr,
        view: { k: G.view.k, x: G.view.x, y: G.view.y },
        hover: G.hover, sel: G.sel, play: G.play.on,
        eAlpha: G.eAlpha.slice()
      }
      try {
        G.cw = cssW
        G.ch = cssH
        G.dpr = s
        G.view = { k, x: (cssW / 2) - ((b.x0 + b.x1) / 2) * k, y: (cssH / 2) - ((b.y0 + b.y1) / 2) * k }
        G.hover = -1
        G.sel = -1
        G.eAlpha = G.eAlpha.map(() => 1)
        G.nodes.forEach((n) => { n.alpha = 1; n.base = 1 })
        drawGraph(G, cv, bg)
        /* 光栅化是异步的（toBlob），但画布内容已经定型：这里先发起，随后在 finally
           里恢复 G 的状态不会影响它 —— cv 是一张独立的离屏画布，没人再往上画。
           只有传了 `done` 才走这条异步路（界面上的按钮仍用返回的画布同步导出）。 */
        if (o.done) {
          if (!cv.toBlob) {
            done({ ok: false, error: 'no_toblob' })
          } else {
            cv.toBlob((blob) => {
              if (!blob) {
                done({ ok: false, error: 'empty_blob' })
                return
              }
              const info = { ok: true, w: cv.width, h: cv.height, bytes: blob.size, scale: s, blob: blob }
              if (!o.sample) {
                done(info)
                return
              }
              /* 480 px 小样：回归脚本解 PNG 数非底色像素，证明不是白图 */
              const sw = Math.min(480, cv.width)
              const sh = Math.max(1, Math.round(cv.height * sw / cv.width))
              const sc = document.createElement('canvas')
              sc.width = sw
              sc.height = sh
              sc.getContext('2d').drawImage(cv, 0, 0, sw, sh)
              info.sample = sc.toDataURL('image/png')
              done(info)
            }, 'image/png')
          }
        }
      } finally {
        G.cw = bak.cw
        G.ch = bak.ch
        G.dpr = bak.dpr
        G.view = bak.view
        G.hover = bak.hover
        G.sel = bak.sel
        G.eAlpha = bak.eAlpha
        this.changed()
      }
      return cv
    },

    /* ---------------- 回归读数 ---------------- */

    card() {
      if (!G) return { open: false }
      const p = G.play
      let lit = 0
      for (let i = 0; i < G.nodes.length; i++) if (G.nodes[i].base) lit++
      const shown = G.nodes.filter((n) => nodeShown(n, G.opts))
      const isolated = G.nodes.filter((n) => n.deg === 0).length
      const cardEl = document.getElementById('modal-card')
      const k = G.view.k
      const q = { overlap: 0, edgePx: 0, minPx: 9999, spread: 0 }
      for (let i = 0; i < shown.length; i++) {
        for (let j = i + 1; j < shown.length; j++) {
          const dx = shown[i].x - shown[j].x
          const dy = shown[i].y - shown[j].y
          const d = Math.sqrt(dx * dx + dy * dy) * k
          if (d < q.minPx) q.minPx = Math.round(d)
          if (d < nodeSize(G, shown[i]) + nodeSize(G, shown[j])) q.overlap++
        }
      }
      const lens = G.edges.map((e) => {
        const p1 = G.nodes[e[0]]
        const p2 = G.nodes[e[1]]
        const dx = p1.x - p2.x
        const dy = p1.y - p2.y
        return Math.sqrt(dx * dx + dy * dy) * k
      }).sort((a2, b2) => a2 - b2)
      q.edgePx = lens.length ? Math.round(lens[Math.floor(lens.length / 2)]) : 0
      q.edgeMin = lens.length ? Math.round(lens[0]) : 0
      q.edgeP90 = lens.length ? Math.round(lens[Math.floor(lens.length * 0.9)]) : 0
      q.edgeMax = lens.length ? Math.round(lens[lens.length - 1]) : 0
      const b = bounds(G)
      const w = b ? (b.x1 - b.x0) * k : 0
      const hh = b ? (b.y1 - b.y0) * k : 0
      q.spread = G.cw && G.ch ? Math.round(Math.min(w / G.cw, hh / G.ch) * 100) / 100 : 0
      return {
        open: true, code: G.code,
        rooms: shown.length, total: G.nodes.length, edges: G.edges.length,
        setsTotal: G.stats.setsTotal, layers: G.stats.layers, timer: !!p.timer,
        isolated, folded: G.opts.orphan ? 0 : 1, orphan: G.opts.orphan,
        view: G.opts.view, world: !!G.world,
        size: { cw: G.cw, ch: G.ch, kFit: Math.round(G.kFit * 1000) / 1000, k: Math.round(G.view.k * 1000) / 1000 },
        full: !!(cardEl && cardEl.classList.contains('full')),
        visited: G.nodes.filter((n) => n.visited).length,
        gates: G.nodes.filter((n) => n.gate).length,
        shelters: G.nodes.filter((n) => n.shelter).length,
        start: G.opts.start, startRoom: (G.nodes[G.startIdx] || {}).name || '',
        order: G.opts.order, mode: G.opts.mode, gap: G.opts.gap, speed: G.opts.speed,
        seqLen: p.seq.length, index: p.i, lit, seg: p.seg, segTotal: p.segTotal,
        playing: p.on, trail: p.trail.length,
        speedVal: Math.round((G.speed || 0) * 100) / 100,
        frozen: !!G.frozen,
        ticks: G.ticks || 0,
        zoom: Math.round(gxRel(G) * 100) / 100,
        zoomTarget: Math.round((G.targetK / Math.max(1e-6, G.kFit)) * 100) / 100,
        quality: q,
        node0: G.nodes[0] ? { name: G.nodes[0].name, deg: G.nodes[0].deg } : null,
        colors: { visited: G.col.visited, unvisited: G.col.unvisited, trail: G.col.trail }
      }
    },

    nodeCard(i) {
      if (!G || !G.nodes[i]) return null
      const n = G.nodes[i]
      return {
        name: n.name, deg: n.deg, x: n.x, y: n.y,
        appear: Math.round(n.alpha * 100) / 100,
        dim: Math.round(n.alpha * 100) / 100,
        lab: Math.round((n.labA == null ? 1 : n.labA) * 100) / 100,
        label: nodeLabel(n, G.world), zh: n.zh || '', en: n.en || '',
        ghost: !!n.ghost, reach: n.reach !== false, reachWhy: n.reachWhy || '',
        visited: !!n.visited,
        pinned: n.fx != null, nb: (G.adj[i] || []).slice(),
        sx: G.view.x + n.x * G.view.k, sy: G.view.y + n.y * G.view.k,
        r: Math.round(nodeSize(G, n) * 10) / 10
      }
    }
  }
})
