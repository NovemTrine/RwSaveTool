/* 房间卡配色 —— 旧界面 `ROOM_PALETTE_ITEMS` / `ROOM_PALETTE_DEFAULT` / `roomPaletteOf`。
 *
 * 默认值与几何图（`domain/mapPalette.js` 的 `RG_ITEMS`）**同一套**：岩壁 #000000、
 * 背景结构 #637178、管道 #FFFFFF。`air`（可通行）与 `climb` 的默认值是区域提取色的
 * 兜底，实际显示会按房间所在区域覆盖（后端 `room_geometry` 回包的 `colors`）。
 *
 * 用户可以逐项改成自己的色板，暗色 / 亮色各存一套，写进 config.json 的
 * `ui.roomPalette`。apply 之后写在 `<html>` 的行内 style 上，覆盖 CSS 默认值 ——
 * 这一点跟旧实现一致，回归脚本按 `getComputedStyle(document.documentElement)` 断言。
 */

export const ROOM_PALETTE_ITEMS = [
  { key: 'air', label: '空气', css: '--rm-air' },
  { key: 'solid', label: '实心 / 背景', css: '--rm-solid' },
  { key: 'slope', label: '斜面', css: '--rm-slope' },
  { key: 'climb', label: '背景结构', css: '--rm-climb' },
  { key: 'pipe', label: '管道', css: '--rm-pipe' },
  { key: 'beam', label: '杆子', css: '--rm-beam' },
  { key: 'exit', label: '通道入口', css: '--rm-exit' },
  { key: 'den', label: '巢穴', css: '--rm-den' },
  { key: 'creature', label: '生物通道', css: '--rm-creature' }
]

export const ROOM_PALETTE_DEFAULT = {
  dark: {
    air: '#8C97AF', solid: '#000000', slope: '#2F2F2F', climb: '#637178',
    pipe: '#FFFFFF', beam: '#374D5D', exit: '#2FED2F', den: '#ED2F2F', creature: '#2F2FED'
  },
  light: {
    air: '#8C97AF', solid: '#000000', slope: '#2F2F2F', climb: '#637178',
    pipe: '#FFFFFF', beam: '#374D5D', exit: '#2FED2F', den: '#ED2F2F', creature: '#2F2FED'
  }
}

export function roomPaletteOf(custom, theme) {
  const t = theme === 'light' ? 'light' : 'dark'
  const base = ROOM_PALETTE_DEFAULT[t]
  const own = (custom && custom[t]) || {}
  const out = {}
  ROOM_PALETTE_ITEMS.forEach((it) => {
    out[it.key] = own[it.key] || base[it.key]
  })
  return out
}

/* 写到 :root 的行内 style。切换主题时按当前主题重算（调用方负责）。 */
export function applyRoomPalette(custom, theme) {
  const pal = roomPaletteOf(custom, theme)
  const root = document.documentElement
  ROOM_PALETTE_ITEMS.forEach((it) => root.style.setProperty(it.css, pal[it.key]))
}
