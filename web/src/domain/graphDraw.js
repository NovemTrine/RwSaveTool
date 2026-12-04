/* 关系图的绘制与"每帧渐变" —— 旧界面 `gxDraw()` / `gxEaseNodes()` / `gxLabelCrowd()`。
 *
 * 所有视觉属性每帧按 0.9 插值（Obsidian 的做法），所以这里不像房间卡那样"改了就重画一次"，
 * 而是由 rAF 循环每帧调用。`drawGraph` 只读 G，不写。
 */

import {
  GX_DIM, GX_NODE_BASE, GX_NODE_GROW, GX_NODE_MAX, GX_NODE_PX, GX_TEXT_PX, gxLerp, gxRgba, gxRgb
} from './graphModel.js'
import { nodeLabel, nodeShown } from './graphModel.js'

/* 相对缩放：1 = 刚好铺满（复位状态），标签阈值按它算 */
export function gxRel(G) {
  return Math.max(1e-4, G.view.k / Math.max(1e-6, G.kFit))
}

/* 节点的世界半径：Obsidian 的 size·√缩放，缩放越大节点越大（但比连线慢） */
export function baseSize(G, n) {
  return Math.min(GX_NODE_BASE + GX_NODE_GROW * n.deg, GX_NODE_MAX) * G.opts.size
}

export function nodeSize(G, n) {
  return baseSize(G, n) * GX_NODE_PX * Math.sqrt(gxRel(G))
}

/* 屏幕上的字号（与 draw 里那一份完全一致） */
export function fontPx(G, n) {
  return (12.4 + baseSize(G, n) * 0.5) * Math.sqrt(gxRel(G)) * GX_TEXT_PX
}

export function textAlpha(G) {
  const o = G.opts
  return Math.max(0, Math.min(1, Math.log(Math.max(1e-4, gxRel(G))) / Math.LN2 + 1 - o.textFade))
}

/* 名字拥挤判定：按"字宽"比，不是按"点到点的距离"比 ——
   52 个点彼此 40px 时，20 个字的名字照样压在一起。 */
export function labelCrowd(G) {
  const nodes = G.nodes
  let i, j
  /* 可选项 A 关闭时：不算拥挤、也不留上一帧的残值 —— 名字只由缩放统一控制（整批） */
  if (!G.opts.labelCrowd) {
    for (i = 0; i < nodes.length; i++) nodes[i].crowd = 0
    return
  }
  const gap = G.opts.labelGap || 0
  for (i = 0; i < nodes.length; i++) nodes[i].crowd = 0
  if (gap <= 0 || !G.view) return       /* 0 = 从不因拥挤隐藏 */
  const k = G.view.k
  const w = []
  const len = []
  for (i = 0; i < nodes.length; i++) {
    const txt = nodeLabel(nodes[i], G.world) || ''
    len[i] = txt.length
    w[i] = (txt.length * fontPx(G, nodes[i]) * 0.56 + gap) / 2
  }
  for (i = 0; i < nodes.length; i++) {
    if (!nodeShown(nodes[i], G.opts) || nodes[i].alpha < 0.05) continue
    for (j = i + 1; j < nodes.length; j++) {
      if (!nodeShown(nodes[j], G.opts) || nodes[j].alpha < 0.05) continue
      const dx = (nodes[i].x - nodes[j].x) * k
      const dy = (nodes[i].y - nodes[j].y) * k
      const lim = w[i] + w[j]
      /* 滞回：已经藏起来的要拉开 1.25 倍才重新显示，
         否则两个节点在边界上轻微移动会让名字反复闪 */
      const exitLim = lim * 1.25
      const keep = nodes[i].crowd || nodes[j].crowd
      if (dx * dx + dy * dy < (keep ? exitLim * exitLim : lim * lim)) {
        /* 留连接多的；度一样就留名字短的那个 */
        const meWorse = (nodes[i].deg < nodes[j].deg) ||
          (nodes[i].deg === nodes[j].deg && len[i] > len[j])
        if (meWorse) nodes[i].crowd = 1
        else nodes[j].crowd = 1
      }
    }
  }
}

/* 悬停压暗 / 出现 / 变色：全部每帧按 0.9 插值 */
export function easeNodes(G) {
  const hl = (G.drag && G.drag.hit >= 0) ? G.drag.hit : G.hover
  let keep = null
  if (hl >= 0) {
    keep = {}
    keep[hl] = 1
    ;(G.adj[hl] || []).forEach((w) => { keep[w] = 1 })
  }
  const nodes = G.nodes
  const o = G.opts
  for (let i = 0; i < nodes.length; i++) {
    const n = nodes[i]
    const tgt = n.base ? ((hl < 0 || keep[i]) ? 1 : GX_DIM) : 0
    /* 出现/消失用更快的插值（约 0.15s），否则间隔设到 40ms 时会有十几个点半透明地糊在一起；
       悬停压暗仍用 0.9，保持 Obsidian 那种"慢慢退到背景"的感觉 */
    n.alpha = gxLerp(n.alpha, tgt, (n.base && tgt === 1) ? 0.75 : 0.9)
    if (n.alpha < 1e-3) n.alpha = 0
    else if (n.alpha > 0.999) n.alpha = 1
    n.moveText = gxLerp(n.moveText, (i === hl || i === G.sel) ? 15 : 0)
    n.labA = gxLerp(n.labA == null ? 1 : n.labA, n.crowd ? 0 : 1, 0.86)
    if (!o.labelFade) n.labA = n.crowd ? 0 : 1
    const fill = n.visited ? G.cv.visited : G.cv.unvisited
    n.cr = gxLerp(n.cr, fill.r)
    n.cg = gxLerp(n.cg, fill.g)
    n.cb = gxLerp(n.cb, fill.b)
  }
  const hot = G.hover
  for (let i = 0; i < G.edges.length; i++) {
    const e = G.edges[i]
    const on = hot >= 0 && (e[0] === hot || e[1] === hot)
    let t = (hot >= 0 && !on) ? GX_DIM : 1
    t = Math.min(t, nodes[e[0]].alpha, nodes[e[1]].alpha)
    G.eAlpha[i] = gxLerp(G.eAlpha[i], t)
    if (G.eAlpha[i] < 1e-3) G.eAlpha[i] = 0
  }
}

/* 打开时"从视口中心向外生长"：每帧放出一批最近的点，靠 alpha 的 0.9 插值淡入 */
export function revealStep(G) {
  const n = G.nodes
  const list = []
  for (let i = 0; i < n.length; i++) {
    if (!n[i].revealed && nodeShown(n[i], G.opts)) list.push(i)
  }
  if (!list.length) return false
  const cx = (G.cw / 2 - G.view.x) / Math.max(1e-6, G.view.k)
  const cy = (G.ch / 2 - G.view.y) / Math.max(1e-6, G.view.k)
  list.sort((a, b) => {
    const na = G.nodes[a]
    const nb = G.nodes[b]
    const da = (na.x - cx) * (na.x - cx) + (na.y - cy) * (na.y - cy)
    const db = (nb.x - cx) * (nb.x - cx) + (nb.y - cy) * (nb.y - cy)
    return da - db
  })
  const per = Math.max(2, Math.ceil(n.length / 26))
  const take = Math.min(per, list.length)
  for (let i = 0; i < take; i++) {
    n[list[i]].revealed = true
    n[list[i]].base = 1
  }
  return true
}

/* 主绘制。屏幕坐标，公式照 Obsidian 的 render。
   `tcv` 传了别的画布就是"画到导出用的离屏画布"；`bg` 是底色 ——
   live 画布要透明（CSS 底纹透出来），导出要实底（否则看图器里是棋盘格）。 */
export function drawGraph(G, tcv, bg) {
  if (!G) return
  const cv = tcv || G.canvas
  if (!cv) return
  const ctx = cv.getContext('2d')
  if (!ctx) return
  const c = G.col
  const o = G.opts
  const p = G.play
  const cv2 = G.cv
  const k = G.view.k
  const tx = G.view.x
  const ty = G.view.y
  const rel = gxRel(G)
  const vs = Math.sqrt(rel)
  const tA = textAlpha(G)
  const hl = (G.drag && G.drag.hit >= 0) ? G.drag.hit : G.hover
  const cur = (p.on && G.nodes.length && p.trail.length) ? p.trail[p.trail.length - 1] : -1

  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, cv.width, cv.height)
  if (bg) {
    ctx.fillStyle = bg
    ctx.fillRect(0, 0, cv.width, cv.height)
  }
  ctx.setTransform(G.dpr, 0, 0, G.dpr, 0, 0)

  const vx0 = 0
  const vy0 = 0
  const vx1 = G.cw
  const vy1 = G.ch
  let i, n, a, b, sx, sy, r, isHot

  /* 连线：屏幕恒定线宽；透明度按两端取小；与悬停相邻的用高亮色 */
  const lw = Math.max(0.5, o.line)
  for (i = 0; i < G.edges.length; i++) {
    a = G.nodes[G.edges[i][0]]
    b = G.nodes[G.edges[i][1]]
    const ea = G.eAlpha[i]
    if (ea <= 0.004) continue
    if (!nodeShown(a, o) || !nodeShown(b, o)) continue
    const ax = a.x * k + tx
    const ay = a.y * k + ty
    const bx = b.x * k + tx
    const by = b.y * k + ty
    if (Math.max(ax, bx) < vx0 - 20 || Math.min(ax, bx) > vx1 + 20 ||
        Math.max(ay, by) < vy0 - 20 || Math.min(ay, by) > vy1 + 20) continue
    isHot = hl >= 0 && (G.edges[i][0] === hl || G.edges[i][1] === hl)
    ctx.strokeStyle = isHot ? c.trail : c.line
    ctx.globalAlpha = ea
    ctx.lineWidth = isHot ? lw + 1.2 : lw
    /* 从圆的边缘画起，别插进节点里 */
    const dx = bx - ax
    const dy = by - ay
    const dd = Math.sqrt(dx * dx + dy * dy) || 1
    const ra = nodeSize(G, a) + 1
    const rb = nodeSize(G, b) + 1
    if (dd > ra + rb) {
      ctx.beginPath()
      ctx.moveTo(ax + dx * ra / dd, ay + dy * ra / dd)
      ctx.lineTo(bx - dx * rb / dd, by - dy * rb / dd)
      ctx.stroke()
      if (o.arrow) {
        const arA = Math.max(0, Math.min(1, 2 * (rel - 0.3)))
        if (arA > 0.02) {
          const ang = Math.atan2(dy, dx)
          const al = 7 * Math.sqrt(o.line)
          const aw2 = al * 0.52
          const tipx = bx - dx * rb / dd
          const tipy = by - dy * rb / dd
          ctx.globalAlpha = ea * arA
          ctx.fillStyle = isHot ? c.trail : c.line
          ctx.beginPath()
          ctx.moveTo(tipx, tipy)
          ctx.lineTo(tipx - Math.cos(ang) * al - Math.sin(ang) * aw2,
            tipy - Math.sin(ang) * al + Math.cos(ang) * aw2)
          ctx.lineTo(tipx - Math.cos(ang) * al + Math.sin(ang) * aw2,
            tipy - Math.sin(ang) * al - Math.cos(ang) * aw2)
          ctx.closePath()
          ctx.fill()
        }
      }
    }
  }
  ctx.globalAlpha = 1

  /* 光带（DFS 当前栈）：只在播放时出现 */
  if (p.on && p.shown >= 2 && p.trail.length >= 2) {
    ctx.strokeStyle = c.trail
    ctx.lineWidth = Math.max(2, lw + 1.1)
    ctx.lineCap = 'round'
    ctx.globalAlpha = 0.78
    ctx.beginPath()
    const show = Math.min(p.trail.length, Math.round(p.shown))
    for (i = 1; i < show; i++) {
      a = G.nodes[p.trail[i - 1]]
      b = G.nodes[p.trail[i]]
      ctx.moveTo(a.x * k + tx, a.y * k + ty)
      ctx.lineTo(b.x * k + tx, b.y * k + ty)
    }
    ctx.stroke()
    ctx.globalAlpha = 1
    ctx.lineCap = 'butt'
  }

  /* 节点 + 标签 */
  const fontBase = 12.4
  for (i = 0; i < G.nodes.length; i++) {
    n = G.nodes[i]
    if (!nodeShown(n, o)) continue
    if (n.alpha <= 0.004) continue
    r = nodeSize(G, n)
    sx = n.x * k + tx
    sy = n.y * k + ty
    if (sx < vx0 - r - 2 || sx > vx1 + r + 2 || sy < vy0 - r - 2 || sy > vy1 + r + 2) continue

    ctx.globalAlpha = n.alpha

    /* 不可达区域：只画一个空心圈（还能看见它存在，但不假装能走） */
    if (n.ghost) {
      ctx.strokeStyle = gxRgba({ r: n.cr, g: n.cg, b: n.cb }, 0.55)
      ctx.lineWidth = 1
      ctx.setLineDash([2, 2])
      ctx.beginPath()
      ctx.arc(sx, sy, Math.max(2.5, r * 0.8), 0, Math.PI * 2)
      ctx.stroke()
      ctx.setLineDash([])
      continue
    }

    /* 已探索：实心；未探索：低透明填充 + 细描边（颜色可改） */
    if (n.visited) {
      ctx.fillStyle = gxRgba({ r: n.cr, g: n.cg, b: n.cb }, 1)
      ctx.beginPath()
      ctx.arc(sx, sy, r, 0, Math.PI * 2)
      ctx.fill()
    } else {
      ctx.fillStyle = gxRgba({ r: n.cr, g: n.cg, b: n.cb }, 0.82)
      ctx.beginPath()
      ctx.arc(sx, sy, r, 0, Math.PI * 2)
      ctx.fill()
      ctx.strokeStyle = gxRgba({ r: n.cr, g: n.cg, b: n.cb }, 0.85)
      ctx.lineWidth = Math.max(0.7, 1)
      ctx.stroke()
    }

    if (n.gate) {
      ctx.beginPath()
      ctx.setLineDash([3, 3])
      ctx.strokeStyle = gxRgba(cv2.gate, 0.95)
      ctx.lineWidth = Math.max(0.8, 1.1)
      ctx.arc(sx, sy, r + 3.5, 0, Math.PI * 2)
      ctx.stroke()
      ctx.setLineDash([])
    }
    if (n.shelter) {
      const sq = Math.max(3, r * 0.72)
      ctx.fillStyle = c.shelter
      ctx.fillRect(sx - sq / 2, sy - sq / 2, sq, sq)
    }
    /* 高亮描边：屏幕上恒定约 1.4px */
    if (i === hl || i === G.sel || i === cur) {
      ctx.beginPath()
      ctx.strokeStyle = gxRgba(cv2.current, i === hl ? 0.95 : 0.75)
      ctx.lineWidth = 1.4
      ctx.arc(sx, sy, r + 3, 0, Math.PI * 2)
      ctx.stroke()
    }

    /* 标签：透明度 = textAlpha(全局,随缩放) × 节点自身 alpha。
       「整批」模式下不再乘逐节点的 labA —— 名字要么整批出现、要么整批隐去。 */
    let ta = tA * n.alpha
    const hideByCrowd = o.labelCrowd && n.crowd && i !== hl && i !== G.sel
    if (o.labelFade && n.labA != null) ta *= n.labA
    if (hideByCrowd && !o.labelFade) ta = 0
    if (i === hl || i === G.sel) ta = 1
    if (ta > 0.01) {
      const fpx = (fontBase + baseSize(G, n) * 0.5) * vs * GX_TEXT_PX
      const off = r + 5 + n.moveText
      ctx.globalAlpha = ta
      ctx.font = '500 ' + fpx.toFixed(1) + 'px ui-monospace, Consolas, monospace'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'top'
      ctx.fillStyle = G.theme === 'light' ? 'rgba(24,36,52,.82)' : 'rgba(226,235,246,.8)'
      ctx.fillText(nodeLabel(n, G.world), sx, sy + off)
    }
  }
  ctx.globalAlpha = 1
  ctx.textBaseline = 'alphabetic'
}

/* 稳健包围盒：掐掉两端 3% 的离群点，避免一两个飞远的节点把画面缩得很小 */
export function bounds(G) {
  if (!G) return null
  const xs = []
  const ys = []
  G.nodes.forEach((p) => {
    if (!nodeShown(p, G.opts)) return
    xs.push(p.x)
    ys.push(p.y)
  })
  if (!xs.length) return null
  xs.sort((a, b) => a - b)
  ys.sort((a, b) => a - b)
  const cut = Math.floor(xs.length * 0.03)
  const lo = cut
  const hi = Math.max(cut, xs.length - 1 - cut)
  /* 掐掉离群点后要再把框撑开一点：否则被掐掉的点会落到画面外，看上去像"被裁掉了" */
  const mx = (xs[hi] - xs[lo]) * 0.07 + 12
  const my = (ys[hi] - ys[lo]) * 0.07 + 12
  return { x0: xs[lo] - mx, y0: ys[lo] - my, x1: xs[hi] + mx, y1: ys[hi] + my }
}

/* 把整张图缩放到舞台里（`kFit` 同时是"100%"的基准） */
export function fitView(G) {
  const b = bounds(G)
  if (!b) return false
  const pad = 58     /* 留够标签的位置 */
  const w = Math.max(1, b.x1 - b.x0 + pad * 2)
  const h = Math.max(1, b.y1 - b.y0 + pad * 2)
  let k = Math.min(G.cw / w, G.ch / h)
  k = Math.max(1e-4, Math.min(8, k))
  G.kFit = k
  G.view.k = k
  G.view.x = G.cw / 2 - (b.x0 + b.x1) / 2 * k
  G.view.y = G.ch / 2 - (b.y0 + b.y1) / 2 * k
  G.targetK = k
  return true
}
