/* 关系图的四力物理 —— 旧界面 `gxStep()` 逐字平移。
 *
 * 为什么手写而不引 d3-force：节点数 ≤ 188，电荷用 O(n²) 足够；而 d3 的版本差异
 * 会悄悄改变形状，这张图的"形状"是被回归脚本和用户记忆一起钉住的东西。
 *
 * 四条力按 d3 的顺序施加（电荷 → 连线 → 向心 → 碰撞），再做积分：
 * 速度保留 0.6、单步位移封顶、alpha 按 300 步衰减但不落到 0（落到 0 会"炸开重排"）。
 */

import {
  GX_ALPHA_DECAY, GX_ALPHA_FLOOR, GX_COLLIDE, GX_GAIN, GX_LINK_SOFT,
  GX_MAX_STEP, GX_VKEEP, GX_DRAG_STEP
} from './graphModel.js'

/* G 是可变对象（节点坐标/速度/alpha），故意不走响应式：
   每帧要改几百个字段，代理会把这个循环拖慢一个量级。 */
export function stepGraph(G) {
  if (!G) return
  /* 拖动拉力只乘在「连线弹簧」上，不乘总 alpha。
     乘总 alpha 会同时放大斥力与向心，三者同比 ⇒ 平衡位置不变、只是更快到达，
     观感就是"滑块拉到最大也没把邻居拉近"。这里另外把目标边长一起缩短，
     才是"拉得更近"的直接来源。不拖动时 pull=1、distT=P.dist，与旧行为完全一致。 */
  const pull = (G.drag && G.drag.hit >= 0) ? (G.opts.dragPull || 1.5) : 1
  const dragIdx = (G.drag && G.drag.hit >= 0) ? G.drag.hit : -1
  const n = G.nodes
  const e = G.edges
  const P = G.force
  const a = G.alpha * GX_GAIN
  const distT = P.dist / (1 + 0.5 * (pull - 1))   /* 1×→1×dist，2×→0.67×，4×→0.4× */
  let i, j, p, q, dx, dy, d2, d, f, l, bias
  const min2 = 900                      /* distanceMin 30 的平方 */
  const R2 = GX_COLLIDE * 2

  /* 1) 电荷（forceManyBody，strength 负 = 斥，最小距离 30） */
  const charge = P.charge * a
  for (i = 0; i < n.length; i++) {
    p = n[i]
    for (j = i + 1; j < n.length; j++) {
      q = n[j]
      dx = q.x - p.x
      dy = q.y - p.y
      d2 = dx * dx + dy * dy
      if (d2 < min2) d2 = min2
      f = charge / d2
      p.vx += dx * f
      p.vy += dy * f
      q.vx -= dx * f
      q.vy -= dy * f
    }
  }

  /* 2) 连线（forceLink：距离 dist，强度按两端度数分摊） */
  const lk = P.link
  for (i = 0; i < e.length; i++) {
    p = n[e[i][0]]
    q = n[e[i][1]]
    dx = q.x + q.vx - (p.x + p.vx)
    dy = q.y + q.vy - (p.y + p.vy)
    d = Math.sqrt(dx * dx + dy * dy) || 1e-6
    /* 拖动拉力只作用在「碰到拖动节点的那几条边」上：
       若对所有边都缩短目标长度，整张图会被一起往内收，等于拖动导致全局重排。 */
    const touching = (dragIdx >= 0) && (e[i][0] === dragIdx || e[i][1] === dragIdx)
    const ldist = touching ? distT : P.dist
    const lmul = touching ? pull : 1
    /* 弹簧故意放软：距离不再由 dist 钉死，而由"两端各自被挤得多厉害"决定
       —— 枢纽之间被推开就长，叶子挨着就短。除以 min(度) 是 d3 的老规矩。 */
    l = (d - ldist) / d * a * lmul * lk * GX_LINK_SOFT / Math.min(p.deg, q.deg)
    bias = (p.deg + q.deg) ? p.deg / (p.deg + q.deg) : 0.5
    p.vx += dx * l * bias
    p.vy += dy * l * bias
    q.vx -= dx * l * (1 - bias)
    q.vy -= dy * l * (1 - bias)
  }

  /* 3) 向心（forceX / forceY，目标 0） */
  const cs = P.center * a
  if (cs) {
    for (i = 0; i < n.length; i++) {
      n[i].vx -= n[i].x * cs
      n[i].vy -= n[i].y * cs
    }
  }

  /* 4) 碰撞（forceCollide：半径 60，强度 0.5；d3 里它不乘 alpha） */
  for (i = 0; i < n.length; i++) {
    p = n[i]
    for (j = i + 1; j < n.length; j++) {
      q = n[j]
      dx = q.x + q.vx - (p.x + p.vx)
      dy = q.y + q.vy - (p.y + p.vy)
      d2 = dx * dx + dy * dy
      if (d2 >= R2 * R2 || d2 < 1e-9) continue
      d = Math.sqrt(d2)
      f = (R2 - d) / d * 0.25
      p.vx -= dx * f
      p.vy -= dy * f
      q.vx += dx * f
      q.vy += dy * f
    }
  }

  /* 5) 积分：速度保留 0.6；钉住的节点直接落到 fx/fy */
  const cap = (G.drag && G.drag.hit >= 0) ? GX_DRAG_STEP : GX_MAX_STEP
  let sum = 0
  for (i = 0; i < n.length; i++) {
    p = n[i]
    if (p.fx != null) {
      p.x = p.fx
      p.y = p.fy
      p.vx = 0
      p.vy = 0
      continue
    }
    p.vx *= GX_VKEEP
    p.vy *= GX_VKEEP
    let sp = Math.sqrt(p.vx * p.vx + p.vy * p.vy)
    if (sp > cap) {
      const kk = cap / sp
      p.vx *= kk
      p.vy *= kk
      sp = cap
    }
    p.x += p.vx
    p.y += p.vy
    sum += sp
    if (!isFinite(p.x) || !isFinite(p.y)) {
      p.x = 0
      p.y = 0
      p.vx = 0
      p.vy = 0
    }
  }

  G.speed = n.length ? sum / n.length : 0
  G.ticks = (G.ticks || 0) + 1
  const tgt = G.alphaTarget > 0 ? G.alphaTarget : (G.opts.idle ? 0.06 : GX_ALPHA_FLOOR)
  G.alpha = G.alpha + (tgt - G.alpha) * GX_ALPHA_DECAY
}

/* 开图前静默跑满同一份步数：量出最终范围给 fit 用。
   步数、alpha 曲线、随机种子都跟之后看得见那一遍完全一致，所以 fit 不会偏。 */
export function warmUp(G, steps) {
  if (!G) return
  G.alpha = 1
  G.alphaTarget = 0
  G.ticks = 0
  G.speed = 0
  G.frozen = false
  G.calm = 0
  const max = steps || 900
  for (let i = 0; i < max; i++) {
    stepGraph(G)
    if (G.calm > 18) break
    if (G.ticks >= 900 && G.speed < 0.18) break
  }
  G.alpha = 1
  G.alphaTarget = 0
  G.ticks = 0
  G.speed = 0
  G.calm = 0
  G.frozen = false
}
