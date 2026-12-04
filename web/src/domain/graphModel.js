/* 关系图（区域拓扑 / 世界拓扑）的纯逻辑 —— 旧界面 `gxBuildData()` / `gxBuildWorldData()`
 * 与那一批 `GX_*` 常量。
 *
 * 物理与渲染参数取自对 Obsidian 1.13.7 的逆向结论：
 *   · 物理 = d3-force 四力（向心 / 连线 / 电荷 / 碰撞）+ 速度保留 0.6 + 300 步 alpha 衰减
 *   · 半径 = (2.1 + 0.52·√度) 封顶 7.6，屏幕大小按 √缩放 变化
 *   · 标签 alpha = clamp(log2(缩放) + 1 − 阈值)
 *
 * 这一层不碰 DOM、不碰 canvas：输入是区域数据 + 存档 + 配置，输出是节点 / 边 / 邻接 / 统计。
 * 同一份数据 → 同一个形状（`seedNodes` 用固定种子的 LCG），回归与截图都靠这个确定性。
 */

import { regionGraph } from './reach.js'

/* ---------------- 常量（改任何一个都会改变出图结果） ---------------- */

export const GX_VER = 2
export const GX_ALPHA_DECAY = 1 - Math.pow(0.001, 1 / 300)
export const GX_VKEEP = 0.6
export const GX_DIM = 0.2
export const GX_COLLIDE = 60
export const GX_LINK_SOFT = 0.34
export const GX_MAX_STEP = 12
export const GX_GAIN = 1.25
export const GX_ALPHA_FLOOR = 0.8
export const GX_SETTLE_TICKS = 900
export const GX_EASE_TICKS = 45
export const GX_DRAG_RADIUS = 5
export const GX_SETTLE_SPEED = 0.18
export const GX_DRAG_STEP = 20
export const GX_NODE_PX = 1.0
export const GX_NODE_BASE = 2.1
export const GX_NODE_GROW = 0.52
export const GX_NODE_MAX = 7.6
export const GX_TEXT_PX = 0.75

export const GX_OPT_DEFAULT = {
  ver: GX_VER,
  center: 0.5187, repel: 10, link: 1, dist: 250,
  textFade: -1.5, size: 1, line: 1,
  arrow: 0, pin: 0, gap: 120, speed: 1,
  settle: 1,
  dragPull: 1.5,
  orphan: 1,
  view: 'all',
  reachMode: 'reach',
  idle: 1,
  labelGap: 26,
  labelFade: 0,
  labelCrowd: 0,
  order: 'geo', mode: 'all', start: 'gate'
}

export const GX_COL_DEFAULT = {
  dark: {
    visited: '#e8b04a', unvisited: '#6f8299', gate: '#7aa2ff',
    shelter: '#f0a35e', current: '#ffffff', trail: '#2fd39a', line: '#55657d'
  },
  light: {
    visited: '#b4761a', unvisited: '#8496a9', gate: '#2f6fd0',
    shelter: '#c2701c', current: '#1b2431', trail: '#0e8c80', line: '#aab8c9'
  }
}

/* ---------------- 小工具 ---------------- */

export function gxLerp(a, b, k) {
  const f = (k == null) ? 0.9 : k
  return a * f + b * (1 - f)
}

export function gxRgb(hex) {
  let h = String(hex || '').replace('#', '')
  if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2]
  const n = parseInt(h, 16)
  if (isNaN(n)) return { r: 128, g: 128, b: 128 }
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 }
}

export function gxRgba(rgb, a) {
  return 'rgba(' + Math.round(rgb.r) + ',' + Math.round(rgb.g) + ',' + Math.round(rgb.b) + ',' + a + ')'
}

/* 滑块 → 实际值：Obsidian 的 c0(v,t) = (t^(1-v) - t) / (1 - t)（对数曲线） */
export function gxC0(v, t) {
  v = Math.max(0, Math.min(1, v))
  return (Math.pow(t, 1 - v) - t) / (1 - t)
}

export function gxRepelActual(v) {
  const x = Math.max(0.5, v)
  return x * x * x
}

/* 布局速度 → 大概几秒停稳：总 900 拍，前 45 拍 1 拍/帧、其余 3 拍/帧 × 速度。 */
export function gxSettleText(v) {
  const k = Math.max(0.1, Number(v) || 1)
  return '≈ ' + (5.5 / k).toFixed(1) + ' 秒'
}

/* 存进 config 的 opts 要过一遍归一化：旧版本（11-04 之前）的力参数语义不同，
   只继承与物理无关的几项；`fold` → `orphan`、`labelFade` → `labelCrowd` 的迁移也在这里。 */
export function optsOf(saved0) {
  const saved = saved0 || {}
  const out = {}
  Object.keys(GX_OPT_DEFAULT).forEach((k) => { out[k] = GX_OPT_DEFAULT[k] })
  if (saved.ver === GX_VER) {
    Object.keys(out).forEach((k) => { if (saved[k] != null) out[k] = saved[k] })
  } else {
    ;['gap', 'speed', 'order', 'mode', 'start', 'arrow', 'pin'].forEach((key) => {
      if (saved[key] != null) out[key] = saved[key]
    })
    if (saved.fold != null) out.orphan = saved.fold ? 0 : 1
  }
  if (saved.ver === GX_VER && saved.fold != null && saved.orphan == null) {
    out.orphan = saved.fold ? 0 : 1
  }
  /* 名字显隐迁移：11-06 之前「逐个淡出名字」是独立开关，勾过的人其实一直在用密度让位。 */
  if (saved.labelCrowd == null && saved.labelFade === 1) {
    out.labelCrowd = 1
    out.labelFade = 1
  }
  if (out.settle != null) out.settle = Math.max(0.35, Math.min(1.6, Number(out.settle) || 1))
  if (out.dragPull != null) out.dragPull = Math.max(1, Math.min(4, Number(out.dragPull) || 1.5))
  out.ver = GX_VER
  return out
}

export function colorsOf(saved, theme) {
  const t = theme === 'light' ? 'light' : 'dark'
  const base = GX_COL_DEFAULT[t] || GX_COL_DEFAULT.dark
  const own = (saved && saved[t]) || {}
  const out = {}
  Object.keys(base).forEach((k) => { out[k] = own[k] || base[k] })
  return out
}

/* 初始位置：全员缩在中心一小团（半径 ≤6），打开时看起来就是"从一个点炸开"。
   固定种子的 LCG：同一份数据每次打开都长成同一个形状。 */
export function seedNodes(nodes) {
  let st = 20261104
  const rand = () => {
    st = (1664525 * st + 1013904223) % 4294967296
    return st / 4294967296
  }
  nodes.forEach((n) => {
    const a = rand() * Math.PI * 2
    const r = rand() * 6
    n.x = Math.cos(a) * r
    n.y = Math.sin(a) * r
    n.vx = 0
    n.vy = 0
    n.fx = null
    n.fy = null
  })
}

/* 本局是否到过这间房（手动标记优先，与房间卡/区域表同源）。 */
function seenOf(marks, code, name, seenMap) {
  const k = String(name || '').toUpperCase()
  const bucket = (marks && marks[String(code || '').toUpperCase()]) || {}
  const v = bucket[k]
  if (v === 1) return true
  if (v === -1) return false
  return !!seenMap[k]
}

/* ---------------- 区域拓扑 ---------------- */

export function buildRegionGraph(opts) {
  const { rd, campaign, sets, marks } = opts
  if (!sets || !sets.total) return null
  const visited = {}
  const code = String(rd.code || '').toUpperCase()
  if (campaign) {
    ;(campaign.regions || []).forEach((r) => {
      if (String(r.name).toUpperCase() !== code) return
      ;(r.roomList || []).forEach((n) => { visited[String(n).toUpperCase()] = 1 })
    })
  }
  /* 图由 regionGraph() 统一提供（与可达性闭包同一份），这里只做**显示口径**的过滤：
     A-09 的结构性孤岛归档在区域地图两栏，不进拓扑 —— 否则一堆没有入口的点挂在外沿，
     把整个力导向的重心拽偏。 */
  const g = regionGraph(sets)
  const nodes = []
  const idx = {}
  const names = []
  const remap = {}
  g.nodes.forEach((nd) => {
    if (nd.structural) return
    remap[nd.i] = nodes.length
    idx[nd.name] = nodes.length
    names.push(nd.name)
    nodes.push({
      name: nd.name, deg: 0,
      visited: seenOf(marks, code, nd.name, visited),
      shelter: nd.shelter, gate: nd.gate, sub: nd.sub,
      i: nodes.length, map: nd.coord || null,
      x: 0, y: 0, vx: 0, vy: 0, fx: null, fy: null
    })
  })
  const edges = []
  let dangling = 0
  g.edges.forEach((e) => {
    const a = remap[e[0]]
    const b = remap[e[1]]
    if (a == null || b == null) return
    edges.push([a, b])
  })
  /* `dangling` 按显示集算：邻居在筛选外、或邻居被归档，都算"指向图外" */
  names.forEach((n) => {
    ;((sets.nbr && sets.nbr[n]) || []).forEach((t) => {
      const j = g.idx[t]
      if (j == null || remap[j] == null) dangling++
    })
  })
  nodes.forEach((n) => { n.deg = 0 })
  edges.forEach((e) => { nodes[e[0]].deg++; nodes[e[1]].deg++ })
  const adj = nodes.map(() => [])
  edges.forEach((e) => { adj[e[0]].push(e[1]); adj[e[1]].push(e[0]) })
  seedNodes(nodes)
  return {
    nodes, edges, adj, idx,
    stats: {
      rooms: nodes.length,
      edges: edges.length,
      isolated: nodes.filter((n) => n.deg === 0).length,
      visited: nodes.filter((n) => n.visited).length,
      gates: nodes.filter((n) => n.gate).length,
      shelters: nodes.filter((n) => n.shelter).length,
      dangling,
      setsTotal: (sets.denom == null ? sets.total : sets.denom),
      layers: sets.layerNames || [],
      variant: sets.variant || ''
    }
  }
}

/* ---------------- 世界拓扑 ---------------- */

/* 收录哪些区域：所有导入过数据的区域 ∪ 存档里出现过的区域 ∪ 手动挑过的。
   早先只用 campaign.regions，White 只有 32 个，用户会以为丢数据。 */
export function worldRegionCodes(ctx) {
  const seen = {}
  const out = []
  const add = (code) => {
    const c = String(code || '').toUpperCase()
    if (!c || seen[c]) return
    seen[c] = 1
    out.push(c)
  }
  Object.keys(ctx.regions || {}).forEach(add)
  ;(ctx.regionList || []).forEach((it) => add(it.code))
  ;((ctx.campaign && ctx.campaign.regions) || []).forEach((r) => add(r.name))
  ;((ctx.regionPick || {})[ctx.slugcat] || []).forEach(add)
  out.sort()
  return out
}

/* 某区域这个角色能不能进（后端给的 region_reach 表；没有条目 = 默认能进）。 */
function reachInfoFor(ctx, code, touched) {
  const up = String(code || '').toUpperCase()
  const cat = String(ctx.slugcat || '').toUpperCase()
  const table = (ctx.regionReach && ctx.regionReach.regions) || {}
  let hit = table[up] || null
  if (!hit) {
    Object.keys(table).forEach((k) => {
      if (hit) return
      if (table[k] && table[k].prefix && up.indexOf(k) === 0) hit = table[k]
    })
  }
  if (touched) return { reach: true, note: '', why: 'visited' }
  if (!hit) return { reach: true, note: '', why: 'default' }
  const allow = (hit.only || []).concat(hit.unlock || [])
  if (!allow.length) return { reach: true, note: hit.note || '', why: 'default' }
  const ok = allow.some((c) => String(c).toUpperCase() === cat)
  return { reach: ok, note: hit.note || '', why: 'table' }
}

export function buildWorldGraph(ctx) {
  const { campaign, regions, regionList, setsOf, marks } = ctx
  const codes = worldRegionCodes(ctx)
  if (!codes.length) return null
  const touched = {}
  ;((campaign && campaign.regions) || []).forEach((r) => {
    touched[String(r.name).toUpperCase()] = r
  })

  const nodes = []
  const idx = {}
  const gatesOf = {}
  codes.forEach((code) => {
    const rd = regions[code] || null
    const sets = rd ? setsOf(rd) : null
    const t = touched[code]
    const vm = {}
    ;((t && t.roomList) || []).forEach((n) => { vm[String(n).toUpperCase()] = 1 })
    let seen = 0
    const gates = []
    let total = 0
    if (sets) {
      total = sets.total
      Object.keys(sets.names).forEach((nm) => {
        if (seenOf(marks, code, nm, vm)) seen++
      })
      Object.keys(sets.gates || {}).forEach((g) => gates.push(g))
    }
    const ri = reachInfoFor(ctx, code, !!t)
    idx[code] = nodes.length
    nodes.push({
      name: code, deg: 0, visited: seen > 0, seen, rooms: total,
      reach: ri.reach, reachNote: ri.note, reachWhy: ri.why,
      gate: false, shelter: false,
      zh: (rd && (rd.zh || rd.nameZh)) || '',
      en: (rd && (rd.nameEn || rd.en || rd.displayName)) || '',
      touched: !!t,
      sub: (rd && (rd.zh || rd.nameZh)) || '',
      map: null, i: nodes.length,
      x: 0, y: 0, vx: 0, vy: 0, fx: null, fy: null
    })
    gatesOf[code] = gates
  })

  const pat = /^GATE_([A-Z0-9]+)_([A-Z0-9]+)$/
  const edges = []
  const pair = {}
  let dangling = 0
  nodes.forEach((n) => {
    ;(gatesOf[n.name] || []).forEach((g) => {
      const m = pat.exec(String(g).toUpperCase())
      if (!m) return
      const a = m[1]
      const b = m[2]
      if (a === b) return
      let x = idx[a]
      let y = idx[b]
      if (x == null || y == null) { dangling++; return }
      if (x > y) { const t2 = x; x = y; y = t2 }
      const key = x + ':' + y
      if (pair[key]) return
      pair[key] = 1
      edges.push([x, y])
    })
  })
  nodes.forEach((n) => { n.deg = 0; n.ghost = !n.reach })
  edges.forEach((e) => { nodes[e[0]].deg++; nodes[e[1]].deg++ })
  const adj = nodes.map(() => [])
  edges.forEach((e) => { adj[e[0]].push(e[1]); adj[e[1]].push(e[0]) })
  seedNodes(nodes)
  return {
    nodes, edges, adj, idx,
    stats: {
      rooms: nodes.length, edges: edges.length,
      reach: nodes.filter((n) => n.reach).length,
      isolated: nodes.filter((n) => n.deg === 0).length,
      visited: nodes.filter((n) => n.visited).length,
      touched: nodes.filter((n) => n.touched).length,
      gates: 0, shelters: 0, dangling,
      setsTotal: nodes.length, layers: [], variant: '', world: true
    }
  }
}

/* 标签：世界拓扑是「中文名 + 区域缩写」，区域拓扑就是房号。 */
export function nodeLabel(n, world) {
  if (world) {
    const zh = n.zh || ''
    const en = n.en || ''
    if (zh && zh !== n.name) return zh + ' ' + n.name
    if (en && en !== n.name) return en + ' ' + n.name
    return n.name
  }
  return n.name
}

/* 当前是否该画这个节点（筛选 + 孤立 + 世界拓扑的可达口径）。 */
export function nodeShown(n, opts) {
  if (n.ghost && (opts.reachMode || 'reach') === 'reach') return false
  if (!opts.orphan && n.deg === 0) return false
  const v = opts.view || 'all'
  if (v === 'visited' && !n.visited) return false
  if (v === 'unvisited' && n.visited) return false
  return true
}
