/* 区域地图的桥接封装。
 *
 * 只有一件事必须记住：**`regmap_svg` 的 opts 里带着「画哪套房间」**。
 * `hide`（不可达 / 其他房间）进了后端装配阶段，也就是说这些房间**根本不进布局**：
 * 不画节点、不画线、画布收紧、剩下的房间重新摆位。所以切开关不是改样式，
 * 是重新要一张图 —— 参数少传一项就会出现"改完曲率，隐藏的房间又长回来"。
 *
 * 颜色类参数（`bg` / 引擎 / 标注 / 曲率）**必须进 opts**：它们进后端缓存键，
 * 否则用户改完颜色拿到的还是内存里那张旧 SVG（V1.24 踩过）。
 */

import { call } from './bridge.js'

/* 连线 / 杆子默认值 —— 与 `core/regmap/svg.py:build_svg` 一一对应，**全局一套**。
   `width = 0` 表示自动（max(1.2, scale*0.09)）；`max = 0` 表示不限外推长度。 */
export const CURVE_DEF = { mode: 'normal', k: 0.42, min: 1.5, max: 0, inner: 0.5, width: 0, bar: 1 }

/* 标注默认值 —— 与 `core/regmap/svg.py:ANNO_DEFAULTS` 对应。
   只剩 `sub` 子区域色、`labels` 子区域名两项（房间图标 / 业力门 / 物件点位已删）。 */
export const ANNO_DEF = { sub: 1, labels: 1 }

export function curveOf(saved) {
  const c = saved || {}
  const num = (v, d) => (typeof v === 'number' && isFinite(v) ? v : d)
  return {
    mode: (c.mode === 'center' || c.mode === 'straight') ? c.mode : 'normal',
    k: num(c.k, CURVE_DEF.k),
    min: num(c.min, CURVE_DEF.min),
    max: num(c.max, CURVE_DEF.max),
    inner: num(c.inner, CURVE_DEF.inner),
    width: num(c.width, CURVE_DEF.width),
    bar: num(c.bar, CURVE_DEF.bar)
  }
}

export function annoOf(saved) {
  const a = saved || {}
  const out = {}
  Object.keys(ANNO_DEF).forEach((k) => {
    out[k] = (a[k] === 0 || a[k] === false) ? 0
      : (a[k] === 1 || a[k] === true ? 1 : ANNO_DEF[k])
  })
  return out
}

/**
 * 拉一张区域地图的 SVG。
 *
 * @param {object} o
 * @param {string} o.code
 * @param {string} o.slugcat
 * @param {object} o.opts        `{engine?, bg?, hide?}` —— hide 是**不画**的房间名单
 * @param {number} o.width       默认 2400（后端会夹到合法范围）
 * @param {number} o.density     2 = 默认层；4 = 高清层（坐标空间相同，前端只换 <svg>）
 * @param {object} o.curve
 * @param {object} o.anno
 */
export function regmapSvg(o) {
  const c = o || {}
  const cv = curveOf(c.curve)
  const ann = c.anno === true ? true : (c.anno === false ? false : annoOf(c.anno))
  return call(
    'regmap_svg',
    c.code,
    c.slugcat || '',
    c.opts || null,
    c.width || 2400,
    !!c.labels,
    c.density || 2,
    { mode: cv.mode, k: cv.k, min: cv.min, max: cv.max },
    cv.inner,
    cv.width ? cv.width : null,
    cv.bar,
    ann
  )
}

/* 这个区域能不能排布：房间数、缺地形数、无地图矩形数、可用战役。
   只读，不写任何东西；界面用它决定「直接画」还是「给提示」。 */
export function regmapProbe(code, slugcat) {
  return call('regmap_probe', code, slugcat || '')
}

/* 布局纯数据（无 SVG）。地图页不用它，但关系图与诊断脚本要。 */
export function regmapMap(code, slugcat, opts) {
  return call('regmap_map', code, slugcat || '', opts || null)
}

/* 一个区域可能被多个来源同时改写（官方本体 + DLC + 工坊模组）。只解析，不打开。 */
export function modDirs(code) {
  return call('mod_dirs', code)
}

/* 打开某个来源的根目录。`key` 必须是 modDirs 回来的 key —— 后端会校验，
   拒绝任意路径（不把路径传给页面，也不开任意目录）。 */
export function openModDir(code, key) {
  return call('open_mod_dir', code, key)
}

export function modDirInfo(code) {
  return call('mod_dir_info', code)
}

/* 导出：`svg` 传文本，`png` 传 data URL。走后端「另存为」，返回真实路径。 */
export function exportBytes(name, payload, kind) {
  return call('export_save', name, payload, kind)
}

/* 房间几何（房间卡用，P4 接）。这里先把入口留好，免得 P4 再改调用面。 */
export function roomGeometry(code, room, layerId) {
  return call('room_geometry', code, room, layerId || null)
}
