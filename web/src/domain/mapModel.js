/* 区域地图的「房间分类」纯逻辑 —— 从旧界面 `openMap()` 那 1548 行里剥出来的。
 *
 * 为什么要单独成模块：旧实现里这套判断散在 55 个内嵌函数中，靠闭包共享十几个
 * `var`。它们决定了三件互相牵连的事：
 *
 *   ① **画不画**（`hideList`）：不可达 / 其他房间默认根本不送进后端布局，
 *      所以图上连节点带连线都没有，画布还会收紧重排；
 *   ② **分母是多少**（`tabCounts`）：图上 N 间、已探索 x/y、百分比；
 *   ③ **清单列什么**（`deriveFromSvg`）：三/五个标签页、大门单列、无地形单列。
 *
 * 这三件事一旦有一处口径漂了，界面上就会出现「表格 211 间、meta 卡 0 间」这种
 * 同屏打架 —— P2 已经因为 Pinia getter 缓存踩过一次。所以这里做成纯函数，
 * 用 P1 那套对拍（`test/parity/mapModel.test.mjs`）逐区域逐角色比对。
 *
 * 术语（与旧注释保持一致，别改名，脚本与文档都在用）：
 *   · storySet   —— 世界线不存在：`*_PAST` / `DREAM` / `PV_END`
 *   · otherSet   —— 只有别的角色到得了（含被声明筛掉、压根没装配的）
 *   · unreachSet —— 这一局从已探索处走不到（含 storySet）
 *   · gate       —— `GATE_*`，上图但不进分母
 */

import { regionRoomSets, conditionalIndex, mySlugcatNames, canonSlugcat } from './completion.js'
import { regionGraph, reachClosure } from './reach.js'

const isGateName = (nm) => /^GATE_/i.test(String(nm || ''))

/* 房间是否算「已探索」：手动标记优先于存档（1 强制已 / -1 强制未）。 */
function makeSeen(roomMarks) {
  const marks = roomMarks || {}
  return function isSeen(name, bySave) {
    const v = marks[String(name || '').toUpperCase()]
    if (v === 1) return true
    if (v === -1) return false
    return !!bySave
  }
}

/**
 * 装配一张地图的模型。
 *
 * @param {object} o
 * @param {object} o.rd            区域数据（必须来自 region_store.get_region，含 enabled/mapOnly）
 * @param {string} o.slugcat       当前战役角色
 * @param {string} o.regionCode    区域代码（大写）
 * @param {object} o.visited       本区已探索房间：{ 大写房号: 1 }
 * @param {object} o.visitedCodes  这一局去过哪些区域（含本区）：{ 大写区域码: 1 }
 * @param {object} o.ghosts        回响计数：{ 区域码: n }
 * @param {object} o.roomMarks     手动探索标记：{ 大写房号: 1 | -1 }
 * @param {boolean} o.mapUnreach   「不可达房间显示」按钮
 * @param {boolean} o.mapOtherRooms 设置里「其他房间一并显示」
 * @param {string} o.muFilter      当前清单标签（'all'|'unseen'|'seen'|'other'|'unreach'）
 * @param {object} o.strictCtx     传给 regionRoomSets 的 ctx（严格口径 / 手工排除表 / 后门）
 * @param {Array|Object} o.manualReach 人工重标可达的房号（P5）。**只改显示**：
 *                                 它们从「不可达 / 其他房间」归档里摘出来，
 *                                 但 `regionRoomSets` 的 `denom` 一个数都不动。
 */
export function buildMapModel(o) {
  const opts = o || {}
  const rd = opts.rd
  const slugcat = opts.slugcat || ''
  const code = String(opts.regionCode || '').toUpperCase()
  const visited = opts.visited || {}
  const visitedCodes = opts.visitedCodes || {}
  const ghosts = opts.ghosts || {}
  const state = {
    mapUnreach: !!opts.mapUnreach,
    mapOtherRooms: !!opts.mapOtherRooms
  }

  /* 人工重标可达（P5）。两种形态都认：数组（桥接回包）或 `{房号: 1}`。 */
  const manual = {}
  const mr = opts.manualReach
  if (Array.isArray(mr)) mr.forEach((n) => { manual[String(n || '').toUpperCase()] = 1 })
  else if (mr && typeof mr === 'object') {
    Object.keys(mr).forEach((n) => { if (mr[n]) manual[String(n).toUpperCase()] = 1 })
  }

  const sets = regionRoomSets(rd, slugcat, opts.strictCtx)
  if (!sets || !sets.total) return null

  const allNames = Object.keys(sets.names).sort()
  const echoCount = ghosts[code] || ghosts[opts.regionCode] || 0

  /* A-07：这一局**走不到**的房间。必须在 `sets.names` 还是完整分母时算——
     这里没删过它，但别让后人把这段挪到裁剪之后。 */
  const reach = reachClosure(regionGraph(sets), Object.keys(visited), visitedCodes, code)

  /* A-09 归档（不是删除）：
       · `story`（这条世界线不存在：`_PAST` / `DREAM` / `PV_END`）→ 归「不可达」
       · `role`（整片只有别的角色到得了）→ 归「其他房间」
     两类都在 `sets.names` 里，所以能上图、能开房间卡，只是默认藏着。
     P5：人工重标可达的那几间**不归档**（只影响这里，`sets.structural` 本身没改）。 */
  const storySet = {}
  const otherSet = {}
  Object.keys(sets.structural || {}).forEach((k) => {
    if (manual[k]) return
    if (sets.structural[k] === 'story') storySet[k] = 1
    else otherSet[k] = 1
  })

  /* 闭包认出的「这一局走不到」。先原样留一份 —— 人工可达的专属样式要知道
     "这间本来是算不可达的"，而下面那一步会把它从 `unreachSet` 里摘掉。 */
  const rawUnreach = {}
  ;(reach.unreachableRooms || []).forEach((n) => {
    const k = String(n).toUpperCase()
    if (otherSet[k]) return /* 已归「其他房间」，不再算一遍不可达 */
    rawUnreach[k] = 1
  })
  Object.keys(storySet).forEach((k) => { rawUnreach[k] = 1 })

  const unreachSet = {}
  Object.keys(rawUnreach).forEach((k) => { if (!manual[k]) unreachSet[k] = 1 })

  /* P5：图上按"普通房间"画、但要标出来的那几间 —— 人工标了可达 **且** 算法上
     本来不认（结构性归档 / 闭包不可达）。只对这类房间加专属样式，
     否则"给一间本来就可达的房标可达"也会无端多出一圈虚线，看着像出错了。 */
  const reachSet = {}
  Object.keys(manual).forEach((k) => {
    if (!sets.names[k]) return
    if (sets.gates && sets.gates[k]) return
    if (!rawUnreach[k] && !(sets.structural && sets.structural[k])) return
    reachSet[k] = 1
  })

  /* 声明专属（`EXCLUSIVEROOM` / `HIDEROOM`）：后端按角色根本没装配，画不到图上，
     但用户要能查到 —— 所以只进清单、只开房间卡。 */
  const mineNow = {}
  mySlugcatNames(slugcat).forEach((n) => { mineNow[n] = 1 })
  const ci = conditionalIndex(rd)
  Object.keys(ci).forEach((k) => {
    if (otherSet[k] || sets.names[k]) return /* 还在集合里的不是这一档筛掉的 */
    const c0 = ci[k]
    const ex = c0.exclusive.length && !c0.exclusive.some((n) => mineNow[n])
    const hd = c0.hidden.length && c0.hidden.some((n) => mineNow[n])
    if (ex || hd) otherSet[k] = 1
  })

  const otherList = Object.keys(otherSet).sort()

  const isSeen = makeSeen(opts.roomMarks)
  const isSeenName = (nm) => isSeen(nm, !!visited[String(nm).toUpperCase()])
  const isOther = (nm) => !!otherSet[String(nm).toUpperCase()]
  const isUnreach = (nm) => {
    const k = String(nm).toUpperCase()
    return !!unreachSet[k] && !otherSet[k]
  }
  /* 「其他房间」只在**按钮亮着 + 设置里勾了**才显示（需求方定：勾选默认关） */
  const showOther = () => !!state.mapUnreach && !!state.mapOtherRooms

  /* P2：这一间现在该不该「不画」。
     以前是画完贴 `display:none`，现在改为**不送进布局**——连线跟着没了、画布收紧、
     剩下的房间重新摆位。所以这个判断必须能在装配前算出来（只看房间集与开关）。 */
  function isHiddenNow(name) {
    const up = String(name || '').toUpperCase()
    if (!sets.names[up]) return false              /* 后端压根没装配（声明专属），另有出口 */
    if (sets.gates && sets.gates[up]) return false /* 门永远不藏：藏了「大门 N 座」对不上 */
    if (otherSet[up]) return !showOther()
    if (unreachSet[up]) return !state.mapUnreach
    return false
  }
  /* 送进后端的隐藏集。只列**在本区房间集里**的房号（声明专属没装配，不用藏）。 */
  const hideList = () => Object.keys(sets.names).filter(isHiddenNow)

  const byTab = (list, f) => {
    if (f === 'seen') return list.filter(isSeenName)
    if (f === 'unreach') return list.filter((n) => !isSeenName(n) && isUnreach(n))
    if (f === 'other') return list.filter(isOther)
    if (f === 'unseen') return list.filter((n) => !isSeenName(n))
    return list
  }

  /* 清单状态：记忆里的标签可能已经不存在（开关关了），退回「未探索」。 */
  let listState = ['all', 'unseen', 'seen', 'other', 'unreach'].indexOf(opts.muFilter) >= 0
    ? opts.muFilter : 'unseen'
  if (listState === 'unreach' && !state.mapUnreach) listState = 'unseen'
  if (listState === 'other' && (!state.mapUnreach || !state.mapOtherRooms)) listState = 'unseen'

  return {
    sets,
    allNames,
    echoCount,
    storySet,
    otherSet,
    unreachSet,
    otherList,
    nUnreach: Object.keys(unreachSet).length,
    nOther: otherList.length,
    /* P5：人工重标可达（`reachSet` = 其中"本来算不可达"的那几间，画布上带专属样式；
       `manualReach` = 文件里的全表，含"本来就可达"的无害标记） */
    reachSet,
    manualReach: manual,
    nReach: Object.keys(reachSet).length,
    visited,
    visitedCodes,
    listState,
    state,
    showOther,
    isSeen: isSeenName,
    isOther,
    isUnreach,
    isReach: (nm) => !!reachSet[String(nm || '').toUpperCase()],
    isHiddenNow,
    hideList,
    byTab,
    /* 供上层切换开关后重算（旧实现是就地改 state 再重跑闭包，这里显式一点） */
    setFlags(next) {
      if (next && 'mapUnreach' in next) state.mapUnreach = !!next.mapUnreach
      if (next && 'mapOtherRooms' in next) state.mapOtherRooms = !!next.mapOtherRooms
      return this
    }
  }
}

/**
 * SVG 到手之后才能算的那些账。
 *
 * 旧实现叫 `syncList()`，直接读 DOM。这里把「图上有哪些房间」当参数传进来，
 * 于是同一份逻辑既能跑在浏览器里，也能在 Node 里对拍。
 *
 * 分母 = **图上真实存在的房间**：图上有几间，清单就列几间。
 * 反过来（清单口径里有、图上没有）才进「无地形文件」那一栏。不这么定会出现
 * 两个数字同屏打架（GW 实测：图上 124 间 / 清单口径 87 间，差 37 间是别的来源
 * 与变体的房间，几何图整区都画）。
 *
 * 大门也画进图里，但**不进分母**：存档基本不记录门房间，混进来会把「已探索」
 * 百分比平白压低。
 */
export function deriveFromSvg(model, svgRoomNames) {
  const m = model
  if (!m) return null
  const geoIdx = {}
  const gateNames = []
  const seenGate = {}
  let mapNames = []
  const noFile = []

  ;(svgRoomNames || []).forEach((nm) => {
    if (nm) geoIdx[String(nm).toUpperCase()] = nm
  })

  Object.keys(geoIdx).forEach((k) => {
    const nm = geoIdx[k]
    if (isGateName(nm)) {
      gateNames.push(nm)
      seenGate[k] = 1
    } else if (m.isOther(nm)) {
      /* A-09：「其他房间」**永不进常规清单**——它们有自己的标签页，也不参与
         「图上 N 间」与表头百分比。放进来会让勾选那一下把百分比拽低
         （SE 实测 93.8% → 82.2%），读起来像"打开开关就掉了进度"。 */
    } else {
      mapNames.push(nm)
    }
  })
  mapNames.sort()

  /* P2：藏起来的房间**根本不在图上**（后端没装配），所以这两个数只能从房间集算，
     不能再数 DOM。它们只用来留一句「另有 N 间未显示」，免得数字变小像丢数据。 */
  let hiddenUnreach = 0
  let hiddenOther = 0
  Object.keys(m.sets.names).forEach((k) => {
    if (m.sets.gates && m.sets.gates[k]) return
    if (m.otherSet[k]) {
      if (!m.showOther()) hiddenOther++
      return
    }
    if (m.unreachSet[k] && !m.state.mapUnreach) hiddenUnreach++
  })
  m.allNames.forEach((nm) => {
    const up = String(nm).toUpperCase()
    if (isGateName(nm)) {
      /* 没画上图的门（缺地形 / 本区没有可连的房间）也要能点开看业力门槛 */
      if (!geoIdx[up] && !seenGate[up]) {
        gateNames.push(nm)
        seenGate[up] = 1
      }
      return
    }
    /* 被藏起来的不是「缺地形」：它在房间集里，只是这会儿不参与布局 */
    if (!geoIdx[up] && !m.isHiddenNow(up)) noFile.push(nm)
  })
  gateNames.sort()
  const gateOnMap = gateNames.filter((nm) => !!geoIdx[String(nm).toUpperCase()]).length

  /* 图例里「其他房间」那一栏数的是**图上真的画出来的**，不是 otherList 的总数
     （后者含没装配的声明专属）。旧 `markDim()` 数的是 `.rm.struct`，同此。 */
  let otherOnMap = 0
  Object.keys(geoIdx).forEach((k) => {
    const nm = geoIdx[k]
    if (!isGateName(nm) && m.otherSet[k]) otherOnMap++
  })
  /* P5：图上带「人工可达」专属样式的房间数（与 `reachSet` 同口径，只数画出来的） */
  let reachOnMap = 0
  Object.keys(geoIdx).forEach((k) => {
    if (m.reachSet[k]) reachOnMap++
  })

  return {
    geoIdx, mapNames, noFile, gateNames, gateOnMap, hiddenUnreach, hiddenOther,
    otherOnMap, reachOnMap
  }
}

/**
 * 右侧清单的三个数：图上 N 间 / 未探索 / 已探索（+ 不可达 / 其他房间）。
 *
 * `total` 与 `unseen` 都是**图上现有的房间**：开关关着时不可达房间不在 mapNames 里，
 * 所以「图上 N 间」与「未探索」都不会把它们算进去（它们也确实没画在图上）。
 * 开关打开后它们进来，unreach 是 unseen 的子集，不另开一格。
 */
export function tabCounts(model, derived) {
  const m = model
  const d = derived
  if (!m || !d) return { total: 0, seen: 0, unseen: 0, unreach: 0, other: 0 }
  let s = 0
  let u = 0
  let o = 0
  d.mapNames.forEach((n) => {
    if (m.isOther(n)) o++
    else if (m.isSeen(n)) s++
    else if (m.isUnreach(n)) u++
  })
  return {
    total: d.mapNames.length,
    seen: s,
    unseen: d.mapNames.length - s - o,
    unreach: u,
    other: m.nOther
  }
}

/* 清单标签页：顺序按需求方定的来 —— 全部 → 未探索 → 已探索 → 其他房间 → 不可达。
   「其他房间」与「不可达」只在开关打开且有内容时出现，否则默认界面上一个字都不多。 */
export function tabsFor(model, counts) {
  /* 模型还没建好时返回空表，而不是抛错：`MapSide` 的 computed 在首帧就会跑
     （弹窗一开、模型还没赋值的那一帧），抛 TypeError 会让整个弹窗渲染失败。 */
  if (!model || !counts) return []
  const tabs = [
    ['all', '全部', counts.total],
    ['unseen', '未探索', counts.unseen],
    ['seen', '已探索', counts.seen]
  ]
  if (model.showOther() && counts.other) tabs.push(['other', '其他房间', counts.other])
  if (model.state.mapUnreach && counts.unreach) tabs.push(['unreach', '不可达', counts.unreach])
  return tabs
}

/* 表头那句统计。返回 `{ main, tails }`，由组件拼成 `main<br>tails.join(' · ')`。
   藏起来的东西必须在这里交代一句，否则百分比会看起来对不上。 */
export function statText(model, derived, counts, echoCount) {
  if (!derived) return { main: '正在算布局…', tails: [] }
  const pct = counts.total ? (counts.seen / counts.total * 100).toFixed(1) : '0.0'
  const tails = []
  if (derived.hiddenUnreach) tails.push('另有 ' + derived.hiddenUnreach + ' 间不可达未显示')
  if (model.nOther) {
    tails.push('其他房间 ' + model.nOther + ' 间' +
      (model.showOther() ? '' : '（设置里勾选可一并显示）'))
  }
  if (derived.noFile.length) tails.push('另有 ' + derived.noFile.length + ' 间无地形文件')
  /* P5：人工重标可达必须显式交代 —— 不给这一句，用户会以为"图上能走、百分比却没变"
     是算错了。数字只报**本来算不可达**的那几间（`nReach` 已是这个口径）。 */
  if (model.nReach) tails.push('人工可达 ' + model.nReach + ' 间（不计入完成度）')
  if (derived.gateNames.length) {
    tails.push('大门 ' + derived.gateNames.length + ' 座' +
      (derived.gateOnMap ? '（图上 ' + derived.gateOnMap + '）' : '（未上图）'))
  }
  if (echoCount) tails.push('回响 ' + echoCount)
  return {
    main: '图上 ' + counts.total + ' 间 · 已探索 ' + counts.seen + ' / ' + counts.total +
      '（' + pct + '%）',
    tails
  }
}

/* 工具栏右上角那句话：「N 间 · 大门 M 座 · 已探索 x/N · 93 边 · 362 KB」。
   与旧 `setMeta()` 逐字一致 —— 它数的是**图上真的画出来的**（含大门单列），
   所以不能用 `derived.mapNames.length` 直接顶替（那里面没有门）。 */
export function metaText(counts, derived, extra) {
  const all = counts.total
  const gates = derived ? derived.gateNames.filter((n) => derived.geoIdx[String(n).toUpperCase()]).length : 0
  return all + ' 间' + (gates ? ' · 大门 ' + gates + ' 座' : '') +
    ' · 已探索 ' + counts.seen + '/' + all + (extra || '')
}

/* 地图副标题：变体 / 来源 / 剔除数 / 角色。
   几何图是整区一次布局，这些信息仍然是"这张图代表哪一套房间"的关键。 */
export function mapSubText(rd, sets, slugcat) {
  const st = sets || { layerNames: [] }
  const r = rd || {}
  return (r.zh || r.nameZh || '') + ' ' + (r.en || r.nameEn || '') +
    ' · ' + (st.variant ? '变体：' + st.variant : '来源：' +
      ((st.layerNames || []).join(' / ') || '本层')) +
    (st.conditionalDropped
      ? ' · 已剔除 ' + st.conditionalDropped + ' 间' +
        (st.roleDropped ? '（角色专属 ' + st.roleDropped + '）' : '') +
        (st.manualDropped ? '（手动 ' + st.manualDropped + '）' : '')
      : '') +
    (slugcat ? ' · 角色：' + slugcat : '')
}

/* 从战役对象里取「本区已探索房间」与「这一局去过哪些区域」。
   旧实现内联在 openMap 里，两处循环容易写漏，这里抽出来一次。 */
export function collectVisited(campaign, regionCode) {
  const key = String(regionCode || '').toUpperCase()
  const visited = {}
  const codes = {}
  if (!campaign) return { visited, codes }
  ;(campaign.regions || []).forEach((r) => {
    const c0 = String(r.name).toUpperCase()
    if ((r.roomList || []).length) codes[c0] = 1
    if (c0 !== key) return
    ;(r.roomList || []).forEach((n) => { visited[String(n).toUpperCase()] = 1 })
  })
  return { visited, codes }
}

/* 当前角色的手动标记表（按区域取出，键转大写）。 */
export function marksOf(allMarks, regionCode) {
  const m = (allMarks || {})[String(regionCode || '').toUpperCase()]
  return (m && typeof m === 'object') ? m : {}
}

/**
 * 从后端回传的 SVG 文本里取「图上真的画了哪些房间」。
 *
 * 为什么解析字符串而不是等 DOM：`deriveFromSvg` 必须在**插入 DOM 之前**就能算出
 * 清单与分母，否则每个视图都要等一个 tick，回归脚本里就变成"读太早"的假 diff
 * （P2 那个坑）。而且双缓冲期间 DOM 里会同时有两版 `<svg>`，解析文本反而更准。
 *
 * 用正则而不是 DOMParser：pywebview 的 html= 模式下 DOMParser 可用，但在 Node 里
 * 没有；对拍要在两边跑同一份代码。
 */
export function roomNamesFromSvg(svgText) {
  const out = []
  const seen = Object.create(null)
  const re = /data-room="([^"]+)"/g
  let m
  while ((m = re.exec(String(svgText || '')))) {
    const name = m[1]
    if (seen[name]) continue
    seen[name] = 1
    out.push(name)
  }
  return out
}

export { canonSlugcat }
