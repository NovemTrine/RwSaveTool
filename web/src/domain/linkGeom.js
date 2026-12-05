/* 连线几何：`core/regmap/svg.py` 里 `_ctrl_points` / `_cubic_d` / `_normal` 的 JS 版。
 *
 * 为什么前端要再写一遍：拖动房间时后端重画一次要 70–110 ms（布局缓存命中），够掉一帧；
 * 而这活只是"端点跟着房间平移 + 控制点沿法线外推"。实测 GW 88 间 / 93 边，
 * 每间平均 2.11 度、最多 5 度 —— 一次拖动最多重算 5 条，每帧都便宜。
 *
 * ⚠️ 两边公式必须严格一致，否则表现是"拖着线在飘、松手跳一下"，比不跟手更难看。
 *    守着这件事的是 `web/test/parity/link.test.mjs`（fixture 由 `build/dump_link_geom.py`
 *    用**后端函数本身**生成，不是手抄的期望值）。
 *
 * 单位：本文件里所有坐标都是 **SVG 用户坐标（像素）**，与 `build_svg` 输出一致；
 *      `rect` 是 `[x, y, w, h]`，`s` 是布局单位 → 像素的系数（`kmin/kmax` 要乘它）。
 */

/** 门点相对房间中心的外法线，吸附到轴（与后端同名函数逐行对应）。 */
export function normalOf(pt, rect) {
  const cx = rect[0] + rect[2] * 0.5
  const cy = rect[1] + rect[3] * 0.5
  const dx = (pt[0] - cx) / Math.max(1e-9, rect[2] * 0.5)
  const dy = (pt[1] - cy) / Math.max(1e-9, rect[3] * 0.5)
  if (Math.abs(dx) >= Math.abs(dy)) return [dx >= 0 ? 1 : -1, 0]
  return [0, dy >= 0 ? 1 : -1]
}

/* 后端默认值：`cfg.get("k", 0.42)`、`cfg.get("min", 1.5) or 0`。
   注意 `min` 那一行的 `or 0` —— 传 0 或 null 都是"不设下限"，别写成 `?? 1.5`。 */
const K_DEFAULT = 0.42
const MIN_DEFAULT = 1.5

/** 返回 [p0, p1, p2, p3]（三次贝塞尔）。`curve` 为 null/{} 时用默认参数。 */
export function ctrlPoints(pa, pb, rectA, rectB, curve, s) {
  const p0 = [Number(pa[0]), Number(pa[1])]
  const p3 = [Number(pb[0]), Number(pb[1])]
  const cfg = curve || {}
  const mode = cfg.mode || 'normal'
  if (mode === 'straight') return [p0, p0, p3, p3]

  const dist = Math.hypot(p3[0] - p0[0], p3[1] - p0[1])
  if (dist < 1e-6) return [p0, p0, p3, p3]

  const kf = cfg.k === undefined || cfg.k === null ? K_DEFAULT : Number(cfg.k)
  let k = dist * kf
  const minRaw = cfg.min === undefined ? MIN_DEFAULT : cfg.min
  const maxRaw = cfg.max === undefined ? 0 : cfg.max
  const kmin = Number(minRaw || 0) * s
  const kmax = Number(maxRaw || 0) * s
  if (kmin > 0) k = Math.max(k, kmin)
  if (kmax > 0) k = Math.min(k, kmax)

  if (mode === 'center') {
    const ca = [rectA[0] + rectA[2] * 0.5, rectA[1] + rectA[3] * 0.5]
    const cb = [rectB[0] + rectB[2] * 0.5, rectB[1] + rectB[3] * 0.5]
    const vx = cb[0] - ca[0]
    const vy = cb[1] - ca[1]
    const n = Math.hypot(vx, vy) || 1
    const ux = vx / n
    const uy = vy / n
    return [p0, [p0[0] + ux * k, p0[1] + uy * k], [p3[0] - ux * k, p3[1] - uy * k], p3]
  }

  const na = normalOf(p0, rectA)
  const nb = normalOf(p3, rectB)
  return [p0, [p0[0] + na[0] * k, p0[1] + na[1] * k], [p3[0] + nb[0] * k, p3[1] + nb[1] * k], p3]
}

const f1 = (v) => v.toFixed(1)

/** 与后端 `_cubic_d` 同格式（`M%.1f %.1fC...`）。写进 `d` 属性用。 */
export function cubicD(p) {
  return 'M' + f1(p[0][0]) + ' ' + f1(p[0][1]) +
    'C' + f1(p[1][0]) + ' ' + f1(p[1][1]) +
    ' ' + f1(p[2][0]) + ' ' + f1(p[2][1]) +
    ' ' + f1(p[3][0]) + ' ' + f1(p[3][1])
}
