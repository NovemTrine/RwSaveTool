/* 分数层 —— 击杀聚合、剧情模式估分、生命周期。
 *
 * 平移自 ui/rw_gui.html（v1.3.4），算式与取整方式逐字保留。
 *
 * 依赖注入而非模块级 import：
 *   - 分数表：data/creature_score.json（唯一真值，与 #creature-score 块逐字节一致，
 *             由 build/sync_score.py 同步）。本层不读文件，由上层注入，这样 Node 对拍
 *             与浏览器共用同一份代码。
 *   - 生物中文名：跟随用户译名覆盖，因此必须是「生效表」而不是出厂表。
 *
 * 算式（v1.3.2 §28 起没有通行证乘数）：
 *   基础分 = 食物 + 雨眠×10 − 死亡×3 − 退出×3 − 存活分钟 + Σ(击杀×分值)
 *   最终分 = round(基础分 × 圣徒系数)          圣徒 = 1.35，其余 = 1
 * 剧情加成（神经元/珍珠/飞升/遇见迭代器）存档无字段，一律不含 —— 这是刻意的口径，
 * 不要"顺手补上"，否则 baseline numbers 全会变。
 */

export function fmtNum(n) {
  if (n == null || isNaN(n)) return '—'
  return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/* 秒 → 24:46:52（小时不补零，分秒补零；不进位成"天"） */
export function fmtHMS(sec) {
  if (typeof sec !== 'number' || !isFinite(sec) || sec < 0) return '—'
  var s = Math.round(sec)
  var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), ss = s % 60
  return h + ':' + (m < 10 ? '0' : '') + m + ':' + (ss < 10 ? '0' : '') + ss
}

/* 生命周期时长：
   存档里分两个独立累加器 —— TOTTIME（成功存活的循环累计）与 DEATHTIME（以死亡告终的那段循环累计）。
   两者相加 = 玩家在该存档的真实游玩总时长（游戏速通计时器口径），这个总时长本身不单独存字段。 */
export function lifetime(c) {
  var alive = (typeof c.totalTime === 'number') ? c.totalTime : null
  var dead = (typeof c.deathTime === 'number') ? c.deathTime : null
  if (alive == null && dead == null) return { total: null, alive: null, dead: null, pct: null }
  var total = (alive || 0) + (dead || 0)
  return {
    total: total,
    alive: alive,
    dead: dead,
    pct: (total > 0 && alive != null) ? (alive / total * 100) : null
  }
}

/* 构造一组绑定到「某份分数表 + 某份生效译名」的计分函数。
 *
 * opts:
 *   table       { mode, scores: { 代码: { zh, en, score, ... } } }
 *   creatureZh  { 代码: 中文名 }  —— 生效译名（含用户覆盖）
 *
 * 为什么用工厂：旧实现让 killGroups 直接读全局 CREATURE_ZH，于是"换译名"必须重算全部
 * 已算好的 score。这里把绑定关系显式化，改译名就换一个 book，不会漏算。 */
export function makeScore(opts) {
  var options = opts || {}
  var table = options.table || { mode: 'story', scores: {} }
  var creatureZh = options.creatureZh || {}

  function scoreEntry(key) {
    return (table.scores || {})[String(key)] || null
  }
  function scoreOf(key) {
    var e = scoreEntry(key)
    return e ? (e.score == null ? 0 : e.score) : null
  }

  /* 击杀按物种聚合：去掉 -Creature-N 后缀，同种不同代码（如蝉乌贼 A/B）合并显示 */
  function killGroups(kills) {
    var map = {}, order = []
    Object.keys(kills || {}).forEach(function (raw) {
      var base = raw.replace(/-Creature-\d+$/, '')
      var entry = scoreEntry(base)
      var zh = creatureZh[base] || (entry && entry.zh) || ''
      var key = zh || base
      if (!map[key]) {
        map[key] = { name: key, en: zh ? base : '', total: 0, variants: {}, score: 0, unknown: 0 }
        order.push(key)
      }
      map[key].total += kills[raw]
      map[key].variants[base] = (map[key].variants[base] || 0) + kills[raw]
    })
    var list = order.map(function (k) { return map[k] })
    list.forEach(function (g) {
      var s = 0, unk = 0
      Object.keys(g.variants).forEach(function (v) {
        var sc = scoreOf(v)
        if (sc == null) unk += g.variants[v]
        else s += sc * g.variants[v]
      })
      g.score = s
      g.unknown = unk
    })
    list.sort(function (a, b) { return b.total - a.total })
    return list
  }

  function calcScore(c) {
    if (!c) return null
    var groups = killGroups(c.kills)
    var killScore = 0, unknownKinds = 0, unknownCount = 0, unknownNames = []
    groups.forEach(function (g) {
      killScore += g.score
      if (g.unknown) {
        unknownKinds++
        unknownCount += g.unknown
        unknownNames.push(g.name)
      }
    })
    var food = c.totalFood == null ? 0 : c.totalFood
    var survives = c.survives == null ? 0 : c.survives
    var deaths = c.deaths == null ? 0 : c.deaths
    var quits = c.quits == null ? 0 : c.quits
    var alive = c.totalTime == null ? 0 : c.totalTime
    var minutes = Math.floor(alive / 60)
    var base = food + survives * 10 - deaths * 3 - quits * 3 - minutes + killScore
    var saint = /^saint$/i.test(String(c.slugcat || '')) ? 1.35 : 1
    return {
      food: food, survives: survives, deaths: deaths, quits: quits, minutes: minutes,
      killScore: killScore, base: base,
      saint: saint, total: Math.round(base * saint),
      unknownKinds: unknownKinds, unknownCount: unknownCount, unknownNames: unknownNames
    }
  }

  return {
    table: table,
    scoreEntry: scoreEntry,
    scoreOf: scoreOf,
    killGroups: killGroups,
    calcScore: calcScore,
    lifetime: lifetime,
    /* 报告（markdown.js）要用同一套格式化，避免"界面上是 62:30:46、报告里却是 375046 秒" */
    fmtNum: fmtNum,
    fmtHMS: fmtHMS
  }
}

/* 击杀总数（概览页与导出共用） */
export function sumKills(groups) {
  var n = 0
  ;(groups || []).forEach(function (g) { n += g.total || 0 })
  return n
}
