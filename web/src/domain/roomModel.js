/* 房间卡的纯逻辑 —— 旧界面 `openRoomCard()` 那段里"不算 DOM 就能算"的部分。
 *
 * 拆出来的理由与 P1 一致：这些函数的正确性判据是**数与形状**（游程条数、出口行
 * 与画布格子的对应、生效层是谁），可以在 Node 里与旧实现逐字节对拍，
 * 不必开窗口截图。
 *
 * 编号语义见《房间几何渲染规范》：
 *   1 竖杆   2 横杆   3 管道路线   4 出口   5 巢穴   6 结构/可攀爬
 *   9 生物通道（`marks` 里以字符串 'creature' / 'den' / 'exit' 表达）
 *
 * 出口的「生效记录」按口径 A（《出口编号规则》§15.4）：所有**开启**的来源里，
 * `order` 最高、且包含这间房、且这间房**有 exits** 的那一条。不能只取 order 最高层 ——
 * 模组补丁层经常压根没有这间房，直接取会把整片房间判成"没有出口"。
 */

/* 地形游程：把 cells 行内连续相同的格子合并成一段。
 * `y` 是行号、`x` 是起始列、`n` 是长度 —— 直接喂给 ctx.fillRect(x, y, n, 1.02)。 */
export function buildRuns(res) {
  const w = res.w | 0
  const h = res.h | 0
  const cells = res.cells || ''
  const air = []
  const solid = []
  const slope = []
  for (let y = 0; y < h; y++) {
    const row = y * w
    let x = 0
    while (x < w) {
      const v = cells.charAt(row + x)
      let n = 1
      while (x + n < w && cells.charAt(row + x + n) === v) n++
      ;(v === '0' ? air : v === '1' ? solid : slope).push({ y, x, n })
      x += n
    }
  }
  return { air, solid, slope }
}

/* 把解析层的 objects / pipes / marks / climb 整理成可直接绘制的东西。
 * 杆子必须合并成线段：一格一段会画成"一截截的虚线"，与游戏里的杆子不像。 */
export function buildMarks(res) {
  const vert = {}
  const horz = {}
  const objects = res.objects || []
  for (let i = 0; i < objects.length; i++) {
    const o = objects[i]
    if (o[2] === 1) (vert[o[0]] = vert[o[0]] || []).push(o[1])
    else if (o[2] === 2) (horz[o[1]] = horz[o[1]] || []).push(o[0])
  }

  const toRuns = (map) => {
    const out = []
    Object.keys(map).forEach((key) => {
      const list = map[key].sort((a, b) => a - b)
      let from = list[0]
      let prev = list[0]
      for (let j = 1; j < list.length; j++) {
        if (list[j] === prev + 1) {
          prev = list[j]
          continue
        }
        out.push({ k: +key, from, len: prev - from + 1 })
        from = prev = list[j]
      }
      out.push({ k: +key, from, len: prev - from + 1 })
    })
    return out
  }

  const pipes = res.pipes || {}
  return {
    v: toRuns(vert),
    h: toRuns(horz),
    ports: pipes.ports || [],
    dots: pipes.dots || [],
    marks: res.marks || [],
    climb: res.climb || []
  }
}

/* 管道口的 T 形：横条 0.85×0.15 格贴着「外缘」，竖条 0.29×0.47 格朝段内伸。
 * 尺寸来自编辑器截图（cell=34 px 时 29×5 与 10×16 px）。dx/dy 指向同段的下一格。 */
export function portRects(x, y, dx, dy) {
  const GAP = 0.07
  const THIN = 0.15
  const BAR = 0.85
  const THICK = 0.29
  const STEM = 0.47
  if (dy !== 0) {
    const barY = dy > 0 ? y + GAP : y + 1 - GAP - THIN
    const stemY = dy > 0 ? barY + THIN : barY - STEM
    return [
      [x + (1 - BAR) / 2, barY, BAR, THIN],
      [x + (1 - THICK) / 2, stemY, THICK, STEM]
    ]
  }
  const barX = dx > 0 ? x + GAP : x + 1 - GAP - THIN
  const stemX = dx > 0 ? barX + THIN : barX - STEM
  return [
    [barX, y + (1 - BAR) / 2, THIN, BAR],
    [stemX, y + (1 - THICK) / 2, STEM, THICK]
  ]
}

/* 右栏第 i 行 → 画布上的出口格。
 * 十字（房间文件里的 type=4）是画布的唯一依据，所以以它为准；换不到的格子标 ok=false，
 * 悬停时不高亮、行尾提示一句。坐标对不上但条数相同 → 按序号退化匹配
 * （两边都是行优先排过序的，顺序可以信任）。 */
export function exitLinks(ex, marks) {
  const crosses = []
  ;((marks && marks.marks) || []).forEach((m) => {
    if (m[2] === 'exit') crosses.push({ x: m[0], y: m[1] })
  })
  const used = []
  const out = []
  const sameCount = crosses.length === ex.length
  for (let i = 0; i < ex.length; i++) {
    let hit = -1
    for (let k = 0; k < crosses.length; k++) {
      if (used[k]) continue
      if (crosses[k].x === ex[i].x && crosses[k].y === ex[i].y) {
        hit = k
        break
      }
    }
    if (hit < 0 && sameCount && crosses[i] && !used[i]) hit = i
    if (hit < 0) {
      out.push({ x: ex[i].x, y: ex[i].y, ok: false })
      continue
    }
    used[hit] = true
    out.push({ x: crosses[hit].x, y: crosses[hit].y, ok: true })
  }
  return out
}

/* 出口落在房间框的哪一边：只给右栏补一个「左侧 / 上方」这类提示，不参与编号。 */
export function exitSide(e, w, h) {
  if (!w || !h) return ''
  const cx = (e.x || 0) / w
  const cy = (e.y || 0) / h
  if (cx < 0.18) return '左侧'
  if (cx > 0.82) return '右侧'
  if (cy < 0.18) return '上方'
  if (cy > 0.82) return '下方'
  return ''
}

/* cells 里 0 / 1 / 其它各有多少格（图例上的三个计数）。 */
export function countCells(cells) {
  let air = 0
  let solid = 0
  let slope = 0
  const s = cells || ''
  for (let i = 0; i < s.length; i++) {
    const ch = s.charAt(i)
    if (ch === '0') air++
    else if (ch === '1') solid++
    else slope++
  }
  return { air, solid, slope }
}

/* 生效记录。返回 { room, layerId, layerName, order } 或 null。 */
export function effectiveRoom(rd, name) {
  const nm = String(name || '').toUpperCase()
  let best = null
  let bestOrder = -1e9
  ;((rd && rd.layers) || []).forEach((L) => {
    if (L.enabled === false) return
    const order = L.order == null ? 0 : Number(L.order)
    ;(L.rooms || []).forEach((r) => {
      if (String(r.name).toUpperCase() !== nm) return
      if (!(r.exits && r.exits.length)) return
      if (order >= bestOrder) {
        bestOrder = order
        best = {
          room: r,
          layerId: L.sourceId || L.id,
          layerName: L.sourceName || L.label || L.id,
          order
        }
      }
    })
  })
  return best
}

/* 这间房的静态属性：庇护所 / 门 / 第几层 / 业力门槛。 */
export function roomMetaOf(rd, name) {
  const nm = String(name || '').toUpperCase()
  const out = { shelter: false, gate: false, layer: null, karma: null }
  ;((rd && rd.layers) || []).forEach((L) => {
    ;(L.rooms || []).forEach((r) => {
      if (String(r.name).toUpperCase() !== nm) return
      if (r.shelter) out.shelter = true
      if (r.gate) out.gate = true
      /* 业力门槛（V1.24 №8）：官方层带着烘焙好的 `[左, 右]`，模组补丁层没有 */
      if (!out.karma && r.karma && r.karma.length >= 2) out.karma = r.karma
      if (r.layer != null && out.layer === null) out.layer = String(r.layer)
    })
  })
  return out
}

/* 本局是否到过这间房 / 有没有珍珠（读存档，不读区域数据）。 */
export function roomCampaignInfo(campaign, code, name) {
  const key = String(code || '').toUpperCase()
  const nm = String(name || '').toUpperCase()
  const info = { seen: false, pearl: false, touched: false }
  if (!campaign) return info
  ;(campaign.regions || []).forEach((r) => {
    if (String(r.name).toUpperCase() !== key) return
    info.touched = true
    ;(r.roomList || []).forEach((n) => {
      if (String(n).toUpperCase() === nm) info.seen = true
    })
    ;(r.pearlRooms || []).forEach((n) => {
      if (String(n).toUpperCase() === nm) info.pearl = true
    })
  })
  return info
}

/* 出口的 `to` 只有房间名，光看前缀推区域会错：`GATE_UW_LC` 这种门房间的实际归属
 * 要看 world 定义（可能在 LC 也可能在 UW）。所以建一张"全部已加载区域的房间名"索引，
 * 之后 O(1)。同名只记第一个：跨区域重名极少，先到先得。 */
export function buildNameIndex(regions) {
  const idx = {}
  Object.keys(regions || {}).forEach((code) => {
    const rd = regions[code]
    ;((rd && rd.layers) || []).forEach((L) => {
      ;(L.rooms || []).forEach((room) => {
        const k = String(room.name).toUpperCase()
        if (!idx[k]) idx[k] = code
      })
    })
  })
  return idx
}

/* 卡片副标题的位串：尺寸 / 边界 / 屏数 / 层 / 探索态 / 庇护所 / 业力门 / 珍珠 / 来路。 */
export function roomSubBits(res, meta, info, from) {
  const bits = [res.w + '×' + res.h + ' 格']
  if (res.border) bits.push('边界 ' + res.border)
  if (res.cameras > 1) bits.push(res.cameras + ' 屏')
  if (meta.layer !== null) bits.push('第 ' + meta.layer + ' 层')
  bits.push(info.seen ? '已探索' : '未探索')
  if (meta.shelter) bits.push('庇护所')
  if (meta.gate) {
    const km = (res && res.karma) || meta.karma
    bits.push((km && km.length >= 2) ? '业力门 左' + km[0] + '/右' + km[1] : '业力门（无数据）')
  }
  if (info.pearl) bits.push('有珍珠')
  if (from && from.fromName) bits.push('← 来自 ' + from.fromName + ' 的 ' + (from.exitIndex + 1) + ' 号出口')
  return bits
}
