/* 区域页的「全域探索总览」—— 把"这个角色走到哪了"压成一个整体口径。
 *
 * 逐字平移自旧 `regionsHTML()` 里那一段（ui/rw_gui.html L4560–4650）。
 * 单独抽出来有两个原因：
 *
 * 1. **它是 `__rwTest.overview()` 的数据源。** `check_map.py` 会拿它跟 DOM 里
 *    `.ov-cell` 的数量、`.ov-big` 的文本交叉核对，所以必须是一个能单独算的值，
 *    不能藏在渲染函数里。
 * 2. 口径本身很容易被改错。三条不变量写在这里当护栏：
 *
 *    · 分母总和 = 每个区域 `completion.total` 之和（**与区域表逐行同源**）；
 *    · 默认集合 = 存档里"有状态"的区域，**不按可达性过滤**（能不能去是剧情定的，
 *      游戏数据里没有这张表，硬猜会把玩家能去的地方藏掉）；
 *    · 手动加进来的区域只补"零进度"，**不覆盖**已有数据的行。
 *
 * 与旧实现的唯一结构差异：不写全局 `lastOverview`，而是把结果返回给调用方。
 * 旧代码那个全局变量只有一个用途 —— 给自检脚本读；这里由 store 存。
 */

/* 判定「已走遍」的阈值。99.95 而不是 100：分母是整数，pct 是浮点，
   差一间房时显示 99.0%，但 100 间里走完 99 间也可能因为浮点算出 99.9999。
   旧实现用的就是这个数，别改。 */
export const FULL_PCT = 99.95

/* 单元格上显示的整数百分比：>=99.95 记 100，0 < pct < 1 记 1（否则显示 0 会让人以为没进过）。 */
export function cellPercent(pct) {
  if (pct >= FULL_PCT) return '100'
  if (pct > 0) return String(Math.max(1, Math.min(99, Math.round(pct))))
  return '0'
}

/* 单元格提示文案。注意 `zh` 目前恒为空 —— 后端 `region_detail` 只回 code 与 layers，
 * 中文名在 REGION_MAP 里，旧实现同样取不到（`info.zh` / `info.nameZh` 都是 undefined）。
 * 保留这段兜底是为了以后后端补上字段时不用改这里。 */
export function cellTip(o, zh) {
  return o.code + (zh ? ' ' + zh : '') + ' · ' + o.visited + ' / ' + o.total + ' 间' +
    (o.touched
      ? '（' + o.pct.toFixed(1) + '%）'
      : (o.picked ? '（手动添加，这个角色还没进去过）' : '（这个角色没踏足过）')) +
    ' · 点开看地图'
}

/* 构建总览。
 *
 * opts:
 *   campaign   当前战役（用它算"有活动"的集合）
 *   regions    区域详情字典（大写代码 → rd）
 *   regionPick {角色: [手动加入的代码]}（配置持久化，可为空）
 *   roomSets   (rd, slugcat) => sets|null —— 注入而不是直接 import，
 *              这样这个文件在 Node 里能被单独测试，不需要整个域层。
 */
export function buildRegionOverview(opts) {
  var campaign = opts.campaign
  var regions = opts.regions || {}
  var roomSets = opts.roomSets
  var slugcat = String((campaign && campaign.slugcat) || '')

  var touched = {}
  ;((campaign && campaign.regions) || []).forEach(function (r) {
    touched[String(r.name).toUpperCase()] = 1
  })

  var allImported = Object.keys(regions).sort()
  var picked = {}
  ;(((opts.regionPick || {})[slugcat]) || []).forEach(function (k) {
    picked[String(k).toUpperCase()] = 1
  })

  /* ---- 收集参与统计的区域 ---- */
  var list = [], seen = {}
  ;((campaign && campaign.regions) || []).forEach(function (r) {
    var cp = r.completion || {}
    if (cp.pct == null || !cp.total) return
    var key = String(r.name).toUpperCase()
    seen[key] = 1
    list.push({ code: key, pct: cp.pct, visited: cp.visited || 0, total: cp.total, touched: true })
  })
  allImported.forEach(function (code) {
    var key = String(code).toUpperCase()
    if (seen[key] || !picked[key]) return
    var rd = regions[key]
    if (!rd) return
    var sets = roomSets(rd, slugcat)
    if (!sets || !sets.total) return
    seen[key] = 1
    list.push({ code: key, pct: 0, visited: 0, total: sets.total, touched: false, picked: true })
  })

  /* ---- 求和 ---- */
  var total = 0, visited = 0, touchTotal = 0, touchVisited = 0, touchCount = 0, full = 0
  list.forEach(function (o) {
    total += o.total
    visited += o.visited
    if (o.touched) {
      touchCount++
      touchTotal += o.total
      touchVisited += o.visited
    }
    if (o.pct >= FULL_PCT) full++
  })

  /* 手动加了、但算不出分母（只有地图 / 来源被熄灭）的区域数 */
  var skipped = 0
  Object.keys(picked).forEach(function (key) {
    if (!seen[key] && regions[key]) skipped++
  })

  var pct = total ? visited / total * 100 : 0
  var touchPct = touchTotal ? touchVisited / touchTotal * 100 : 0

  var stats = {
    regions: list.length,
    touched: touchCount,
    added: list.length - touchCount,
    full: full,
    total: total,
    visited: visited,
    /* 四舍五入到两位：旧实现就这么写，界面显示 .toFixed(1) */
    pct: Math.round(pct * 100) / 100,
    /* 未取整的原值：进度条的宽度用它，避免"文字 42.1%、条 42.0%"这种边界抖动 */
    pctRaw: pct,
    touchedPctRaw: touchPct,
    touchedTotal: touchTotal,
    touchedVisited: touchVisited,
    touchedPct: Math.round(touchPct * 100) / 100,
    imported: allImported.length,
    hidden: allImported.length - list.length,
    skipped: skipped,
    picked: Object.keys(picked)
  }

  /* ---- 排格子：有活动的在前，完成度高的在前，其余按代码 ---- */
  /* 中文名来自区域详情里的 `nameZh`（后端 `_decorate()` 从内置区域表补的）。
     早期我用 `info.zh` 取，一直是空的 —— 字段名记错了，实测才发现。 */
  var zhOf = opts.zhOf || function () { return '' }
  var cells = list.slice().sort(function (a, b) {
    if (a.touched !== b.touched) return a.touched ? -1 : 1
    if (a.touched && Math.abs(a.pct - b.pct) > 0.05) return b.pct - a.pct
    return a.code.localeCompare(b.code)
  }).map(function (o) {
    return {
      code: o.code,
      pct: o.pct,
      visited: o.visited,
      total: o.total,
      touched: !!o.touched,
      picked: !!o.picked,
      cls: 'ov-cell' + (o.pct >= FULL_PCT ? ' full' : (o.pct <= 0 ? ' zero' : '')),
      shown: cellPercent(o.pct),
      barW: Math.max(1.5, Math.min(100, o.pct)).toFixed(1),
      tip: cellTip(o, zhOf(o.code))
    }
  })

  /* ---- 「没踏足过、也没手动加」的区域：列表里列出来，点开看全部房间号 ---- */
  var untouched = allImported.filter(function (code) {
    var key = String(code).toUpperCase()
    return !touched[key] && !picked[key]
  })

  return { stats: stats, cells: cells, untouched: untouched }
}
