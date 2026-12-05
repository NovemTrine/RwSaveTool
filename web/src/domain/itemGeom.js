/* 文本框 / 子区域地名的落位（P3）—— `core/regmap/items.py` 的 JS 版。
 *
 * 为什么要有一份 JS 版：拖动一条已有文字时，必须知道它**现在**在哪，
 * 才能把鼠标位移反解成新的 `dx / dy`。而"现在在哪"取决于自动落位（扫空位），
 * 那个结果只有后端算过一次、前端并不知道。所以两边跑同一套公式，
 * 由 `web/test/parity/item.test.mjs` 拿后端生成的 fixture 逐条对拍。
 *
 * **改这里必须改 `core/regmap/items.py`**（反之亦然）。三处最容易走形：
 *   · `textEm()` 的宽度估算（差 10% 不影响观感，但会让拖动算出偏一点的 dx）；
 *   · 自动落位的扫描顺序（k=0 → +1 → -1 → +2 → -2 …，步长 `max(1, tw + GAP)`）；
 *   · `boxOf()` 里 dominant-baseline 与盒子的对应关系（hanging / middle / alphabetic）。
 *
 * 坐标一律是**布局单位**（与 `nodes[].x/y` 同单位）。转 SVG 由调用方做：
 * `svg = pad + (layout - origin) * scale`。
 */

export const GAP = 0.25
export const SCAN = 8
export const SIDES = ['top', 'bottom', 'left', 'right']
export const DEFAULT_SIZE = { text: 12, subLabel: 13 }

/* 文字 em 数：中日韩按 1、ASCII 按 0.55、其余按 0.8（与 Python 的 text_em 一致）。 */
export function textEm(s) {
  let n = 0
  const str = String(s || '')
  for (let i = 0; i < str.length; i++) {
    const o = str.charCodeAt(i)
    if (o < 0x80) n += 0.55
    else if ((o >= 0x2e80 && o <= 0x9fff) || (o >= 0xf900 && o <= 0xfaff) ||
             (o >= 0xff00 && o <= 0xff60)) n += 1.0
    else n += 0.8
  }
  return n
}

export function textW(s, sizePx, scale) {
  return Math.max(0.4, (textEm(s) * Number(sizePx)) / Math.max(1e-9, scale))
}

export function textH(sizePx, scale) {
  return Math.max(0.4, (Number(sizePx) * 1.2) / Math.max(1e-9, scale))
}

/* 锚房间矩形 + 方位 → { x, y, anchor, baseline }（布局单位）。 */
export function baseOf(rect, side) {
  const [x, y, w, h] = rect
  const cx = x + w * 0.5
  const cy = y + h * 0.5
  const s = SIDES.indexOf(side) >= 0 ? side : 'top'
  if (s === 'bottom') return { x: cx, y: y + h + GAP, anchor: 'middle', baseline: 'hanging' }
  if (s === 'left') return { x: x - GAP, y: cy, anchor: 'end', baseline: 'middle' }
  if (s === 'right') return { x: x + w + GAP, y: cy, anchor: 'start', baseline: 'middle' }
  return { x: cx, y: y - GAP, anchor: 'middle', baseline: 'auto' }
}

/* 文字盒 `[x0, y0, x1, y1]`（布局单位）。碰撞检测与命中区共用。 */
export function boxOf(ax, ay, tw, th, anchor, baseline) {
  let x0
  let x1
  if (anchor === 'start') { x0 = ax; x1 = ax + tw }
  else if (anchor === 'end') { x0 = ax - tw; x1 = ax }
  else { x0 = ax - tw * 0.5; x1 = ax + tw * 0.5 }
  let y0
  let y1
  if (baseline === 'hanging') { y0 = ay; y1 = ay + th }
  else if (baseline === 'middle') { y0 = ay - th * 0.5; y1 = ay + th * 0.5 }
  else { y0 = ay - th; y1 = ay }        /* auto = alphabetic */
  return [x0, y0, x1, y1]
}

function hit(a, b, eps = 0.02) {
  return Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > eps &&
         Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > eps
}

function free(box, rects, taken, skip) {
  const keys = Object.keys(rects)
  for (let i = 0; i < keys.length; i++) {
    if (keys[i] === skip) continue
    if (hit(box, rects[keys[i]])) return false
  }
  for (let i = 0; i < taken.length; i++) if (hit(box, taken[i])) return false
  return true
}

/* 单条 item 的落点。`rects` = `{房号: [x,y,w,h]}`（布局单位）。
 * `taken` = 已放好的文字盒（避让用，**先到先得**，所以顺序必须与后端一致）。
 * 与 `items.place()` 的每一条分支一一对应，包括"写了 dx/dy 就不避让"。 */
export function locate(it, rects, scale, taken) {
  const used = taken || []
  if (!it || typeof it !== 'object') return null
  const kind = DEFAULT_SIZE[it.kind] ? it.kind : 'text'
  const text = String(it.text || '')
  if (!text.trim() || it.show === false) return null
  const size = Math.max(4, Math.min(96, Number(it.size) || DEFAULT_SIZE[kind]))
  const tw = textW(text, size, scale)
  const th = textH(size, scale)
  let side = String(it.side || 'top').toLowerCase()
  if (SIDES.indexOf(side) < 0) side = 'top'
  const anchor = String(it.anchor || '').trim().toUpperCase()
  let warn = false

  if (anchor) {
    const rect = rects[anchor]
    if (!rect) return { hidden: true, id: String(it.id || '') }
    const b = baseOf(rect, side)
    let bx = b.x
    let by = b.y
    let ta = b.anchor
    let bl = b.baseline
    let box
    const explicit = ('dx' in it) || ('dy' in it)
    if (!explicit) {
      const step = Math.max(1, tw + GAP)
      const dyStep = Math.max(1, th + GAP)
      const vert = side === 'left' || side === 'right'
      let best = null
      for (let k = 0; k <= SCAN && !best; k++) {
        const signs = k === 0 ? [0] : [1, -1]
        for (let si = 0; si < signs.length && !best; si++) {
          const off = k * signs[si]
          const cx = bx + (vert ? 0 : off * step)
          const cy = by + (vert ? off * dyStep : 0)
          const bb = boxOf(cx, cy, tw, th, ta, bl)
          if (free(bb, rects, used, anchor)) best = { x: cx, y: cy, box: bb }
        }
      }
      if (best) { bx = best.x; by = best.y; box = best.box } else {
        box = boxOf(bx, by, tw, th, ta, bl)
        warn = true
      }
    } else {
      bx += Number(it.dx) || 0
      by += Number(it.dy) || 0
      box = boxOf(bx, by, tw, th, ta, bl)
    }
    return { id: String(it.id || ''), kind, text, sub: String(it.sub || ''),
             size, anchor: ta, baseline: bl, x: bx, y: by, box, warn }
  }

  let ta = side === 'left' ? 'end' : (side === 'right' ? 'start' : 'middle')
  if (it.align) ta = String(it.align)
  if (['start', 'middle', 'end'].indexOf(ta) < 0) ta = 'middle'
  const bl = side === 'bottom' ? 'hanging' : (side === 'left' || side === 'right' ? 'middle' : 'auto')
  const bx = Number(it.dx) || 0
  const by = Number(it.dy) || 0
  return { id: String(it.id || ''), kind, text, sub: String(it.sub || ''),
           size, anchor: ta, baseline: bl, x: bx, y: by, box: boxOf(bx, by, tw, th, ta, bl) }
}

/* 整批落位：返回 `{spots: [], byId: {}, subs: Set, hidden: n, warn: []}`。
 * 顺序必须与后端一致（先放的先占位），因为避让是"先到先得"。 */
export function locateAll(items, rects, scale) {
  const taken = []
  const spots = []
  const byId = {}
  const subs = new Set()
  const warn = []
  let hidden = 0
  ;(items || []).forEach((it) => {
    const sp = locate(it, rects, scale, taken)
    if (!sp) return
    if (sp.hidden) { hidden++; return }
    taken.push(sp.box)
    if (sp.kind === 'subLabel' && sp.sub) subs.add(sp.sub)
    if (sp.warn) warn.push(sp.id)
    spots.push(sp)
    byId[sp.id] = sp
  })
  return { spots, byId, subs, hidden, warn }
}

/* 布局 → SVG（与 `svgX/svgY` 同一条式子）。 */
export function toSvg(v, origin, scale, pad) {
  return pad + (v - origin) * scale
}
