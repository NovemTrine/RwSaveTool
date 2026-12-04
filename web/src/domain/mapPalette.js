/* 地图配色：兜底色板、色卡项、经典预设、以及「背景结构色」的 JS 版。
 *
 * 这几张表必须与后端 / 旧界面逐字一致：
 *   · `RG_ITEMS` 的键就是 CSS 变量 `--rg-<key>`，少一个那一路颜色就落回浏览器默认；
 *   · `structColor()` 与 `core/regmap/colors.py:struct_color()` 必须逐位相同，
 *     否则改背景色时会出现「地板变了、暗部没变」的两层色（V1.24 №4）。
 *
 * ⚠️ `STRUCT_V` / `STRUCT_S` 改一处必须改两处（Python 的 STRUCT_V/STRUCT_S 与这里）。
 */

export const RG_FALLBACK = {
  sheet: '#3D4448', air: '#8C97AF', solid: '#000000', c: '#637178', b: '#374D5D',
  p: '#FFFFFF', x: '#2FED2F', d: '#ED2F2F', k: '#2F2FED', s: '#2F2F2F',
  link: '#3F6F7A', door: '#9FE8EF', seen: '#FFF700',
  water: '#5089D9', acid: '#8FC63D', sand: '#E5A462',
  anno: '#FFFFFF'
}

/* 顺序即面板顺序。前 10 项进右侧图例（`RG_ITEMS.slice(1, 10)`，旧实现如此）。 */
export const RG_ITEMS = [
  ['sheet', '区域背景'], ['solid', '岩壁'], ['c', '背景结构'],
  ['b', '杆子'], ['p', '管道'], ['x', '通道入口'], ['d', '巢穴'],
  ['k', '生物通道'], ['s', '斜面'], ['water', '水体'], ['acid', '酸液'],
  ['sand', '沙/雪'], ['link', '连线'], ['door', '门点'],
  ['seen', '探索框'], ['anno', '子区域名']
]

/* 「经典」预设：V1.14 之前那套青底黄管，留着做 A/B 对照；不进默认路径。 */
export const RG_CLASSIC = {
  sheet: '#0a0d12', air: '#75ced5', solid: '#1a2031', c: '#3f7f88', b: '#d5f4f7',
  p: '#e8c65a', x: '#5ec46e', d: '#c07ae0', k: '#6f9bff', s: '#2b3444',
  link: '#3f6f7a', door: '#9fe8ef', seen: '#9fe8ef',
  water: '#3f86c4', acid: '#8fc63d', sand: '#d8bf86', anno: '#e8f4f7'
}

export function defaultPalette() {
  const out = {}
  RG_ITEMS.forEach((it) => { out[it[0]] = RG_FALLBACK[it[0]] })
  return out
}

/**
 * 某区域当前生效的色卡。
 *
 * `c`（背景结构）**只在用户改过时才下发**：默认留空，让 SVG 里每间房的
 * `--rg-cg`（按子区域派生）生效；一旦用户选色，`--rg-c` 就优先盖掉它。
 */
export function paletteOf(allCustom, code) {
  const base = defaultPalette()
  const custom = (allCustom || {})[String(code || '').toUpperCase()] || {}
  const out = {}
  RG_ITEMS.forEach((it) => {
    if (it[0] === 'c') {
      if (custom.c) out.c = custom.c
      return
    }
    out[it[0]] = custom[it[0]] || base[it[0]]
  })
  return out
}

/* 背景取色覆盖表：`{子区域名: '#hex'}`，`''` 是主体。
   旧形态（值是单个 `"#hex"`）顺手升成 `{'': '#hex'}` —— rev.1 的配置还在用户机器上。 */
export function bgMapOf(all, code) {
  const v = (all || {})[String(code || '').toUpperCase()]
  if (!v) return {}
  if (typeof v === 'string') return v ? { '': v } : {}
  const out = {}
  Object.keys(v).forEach((k) => { if (v[k]) out[k] = v[k] })
  return out
}

/* 背景结构色：HSV 下 V*0.78、S*0.96，最后 `int(x*255)` 截断而非四舍五入。 */
export function structColor(hex) {
  const s = String(hex || '').replace('#', '')
  if (s.length !== 6) return ''
  const VR = 0.78
  const SR = 0.96
  const r = parseInt(s.substr(0, 2), 16) / 255
  const g = parseInt(s.substr(2, 2), 16) / 255
  const b = parseInt(s.substr(4, 2), 16) / 255
  const mx = Math.max(r, g, b)
  const mn = Math.min(r, g, b)
  const d = mx - mn
  let h = 0
  if (d > 0) {
    if (mx === r) h = ((g - b) / d) % 6
    else if (mx === g) h = (b - r) / d + 2
    else h = (r - g) / d + 4
    h /= 6
    if (h < 0) h += 1
  }
  const sat0 = mx > 0 ? d / mx : 0
  const v = Math.max(0, Math.min(1, mx * VR))
  const sat = Math.max(0, Math.min(1, sat0 * SR))
  const i = Math.floor(h * 6)
  const f = h * 6 - i
  const p = v * (1 - sat)
  const q = v * (1 - f * sat)
  const t = v * (1 - (1 - f) * sat)
  let rgb
  switch (i % 6) {
    case 0: rgb = [v, t, p]; break
    case 1: rgb = [q, v, p]; break
    case 2: rgb = [p, v, t]; break
    case 3: rgb = [p, q, v]; break
    case 4: rgb = [t, p, v]; break
    default: rgb = [v, p, q]
  }
  return '#' + rgb.map((x) => {
    let n = Math.trunc(x * 255)
    if (n < 0) n = 0
    if (n > 255) n = 255
    return ('0' + n.toString(16)).slice(-2)
  }).join('').toUpperCase()
}
