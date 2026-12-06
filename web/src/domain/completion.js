/* 完成度层 —— 房间集装配、条件筛选、结构性孤岛。
 *
 * 逐字平移自 ui/rw_gui.html（v1.3.4）。逻辑、注释、遍历顺序、取舍全部保留。
 *
 * 结构性改动只有两处，都是"把全局状态变成参数"：
 *   1. 旧实现读全局 `state.roomStrict`；这里由 ctx.strict 传入。
 *   2. 旧实现调 `roomExcludedMap(slugcat, code)`（RPC 来的手工排除表）；
 *      这里由 ctx.excludedMap(code) 传入。
 * 除此之外一行没动 —— 包括那些看起来"可以优化"的地方（见各函数注释里的实测数字）。
 *
 * 三条必须守住的口径（改了 baseline 立刻红）：
 *   · `sets.total`  = 全量房间数（含结构性孤岛）
 *   · `sets.denom`  = 百分比分母 = total − 结构性孤岛
 *   · 层序：order 升序，同 order 保持数组原序（与后端 model._merge_layers 同口径）
 */

import { regionGraph, reachClosure } from './reach.js'

/* ---------------- 角色名与变体 ---------------- */

/* 存档里的角色键（White / Spear / Saint …）→ 世界文件与地图文件用的正式名 */
export const SLUGCAT_ALIAS = {
  white: 'survivor', yellow: 'monk', red: 'hunter', night: 'nightcat',
  spear: 'spearmaster', pale: 'monk', enot: 'enot'
}

/* 正式名 → 地图变体后缀候选（map_image_<reg>-<suffix>.txt） */
export const VARIANT_OF = {
  survivor: ['survivor'], monk: ['monk'], hunter: ['red', 'hunter'], nightcat: ['night', 'nightcat'],
  spearmaster: ['spear', 'spearmaster'], artificer: ['artificer'], saint: ['saint'],
  rivulet: ['rivulet'], gourmand: ['gourmand'], inv: ['inv'], watcher: ['watcher']
}

export function canonSlugcat(slugcat) {
  var k = String(slugcat == null ? '' : slugcat).trim().toLowerCase().replace(/[\s\-_]/g, '')
  return SLUGCAT_ALIAS[k] || k
}

/* 条件房间筛选用的「我叫什么」：白猫既是 WHITE 也是 SURVIVOR */
export function mySlugcatNames(slugcat) {
  var raw = String(slugcat == null ? '' : slugcat).trim().toUpperCase()
  var canon = canonSlugcat(slugcat).toUpperCase()
  if (!raw) return canon ? [canon] : []
  return raw === canon ? [canon] : [raw, canon]
}

export function variantCandidates(slugcat) {
  var canon = canonSlugcat(slugcat)
  return VARIANT_OF[canon] || (canon ? [canon] : [])
}

/* ---------------- 层与变体 ---------------- */

/* 一个区域可能有多个来源（Original / Downpour / Watcher / 各模组），
   每个来源各带一份房间清单。计算时只取「点亮」且「有完整清单」的来源，取并集。
   只有地图、没有 world 文件的来源（仅地图）不参与分母：它的房间表来自地图矩形，
   缺庇护所/大门标记，也不保证完整。 */
export function usableLayers(rd, slugcat) {
  if (!rd || !rd.layers) return []
  return rd.layers.filter(function (L) {
    if (!L.enabled || !(L.rooms || []).length) return false
    /* 仅地图来源不给分母；但如果它带着当前角色的专属地图变体，就按变体清单参与 */
    if (L.mapOnly) return !!findVariantInLayer(L, slugcat)
    return true
  })
}

/* 在某一层里找当前角色的地图变体（圣徒 / 工匠 / 矛大师……） */
export function findVariantInLayer(layer, slugcat) {
  var cands = variantCandidates(slugcat)
  if (!cands.length) return null
  var vs = (layer && layer.variants) || {}
  var found = null
  Object.keys(vs).forEach(function (suffix) {
    if (found) return
    var s = String(suffix).toLowerCase()
    var hit = cands.some(function (c) { return s === c || s.indexOf(c) === 0 || c.indexOf(s) === 0 })
    if (hit && Object.keys((vs[suffix] || {}).rooms || {}).length) found = suffix
  })
  return found
}

export function findVariant(rd, slugcat) {
  var hit = null
  ;((rd && rd.layers) || []).forEach(function (L) {
    if (hit || !L.enabled) return
    var suffix = findVariantInLayer(L, slugcat)
    if (suffix) {
      hit = { suffix: suffix, layer: L, rooms: ((L.variants || {})[suffix] || {}).rooms || {} }
    }
  })
  return hit
}

/* 变体房间集：以该变体地图的房间为准（它就是这一版该角色能走的房间）。
   只有「任何一版地图里都没出现过」的房间才按无坐标房间补进来，
   否则会把别的角色版本的房间算进分母，导致圣徒之类永远差几间。 */
export function variantRoomSets(rd, hit) {
  var names = {}, shelters = {}, gates = {}, coords = {}, nbr = {}, subs = {}
  var anyMap = {}
  ;((rd && rd.layers) || []).forEach(function (L) {
    ;(L.rooms || []).forEach(function (room) {
      if (room.map) anyMap[String(room.name).toUpperCase()] = 1
    })
    var vs = L.variants || {}
    Object.keys(vs).forEach(function (suf) {
      Object.keys((vs[suf] || {}).rooms || {}).forEach(function (n) { anyMap[n.toUpperCase()] = 1 })
    })
  })
  var flags = {}
  ;((rd && rd.layers) || []).forEach(function (L) {
    ;(L.rooms || []).forEach(function (room) {
      var k = String(room.name).toUpperCase()
      var slot = flags[k] || (flags[k] = { shelter: false, gate: false })
      if (room.shelter) slot.shelter = true
      if (room.gate) slot.gate = true
    })
  })
  Object.keys(hit.rooms).forEach(function (name) {
    var k = name.toUpperCase()
    names[k] = 1
    coords[k] = hit.rooms[name]
    /* 变体本身不带连接（它只是地图矩形），邻居仍从同名房间取。
       取法必须和普通路径同口径：**最高层的非空值优先**，而不是「找到第一个就用」——
       以前是从低往高扫、碰到第一条就停，等于永远用最底层的边，
       模组改过的连接在变体路径下全部失效（两条路径各画各的图）。 */
    var src = null
    ;((rd && rd.layers) || []).forEach(function (L) {
      ;(L.rooms || []).forEach(function (room) {
        if (String(room.name).toUpperCase() !== k) return
        if (room.neighbors && room.neighbors.length) src = room.neighbors
        if (room.subregion && !subs[k]) subs[k] = room.subregion
      })
    })
    if (src) nbr[k] = src.map(function (t) { return String(t).toUpperCase() })
    var f = flags[k]
    if (f && f.shelter) shelters[k] = 1
    if (f && f.gate) gates[k] = 1
  })
  /* 所有地图里都没坐标的房间（少数只写在 world 文件里的）仍然算存在 */
  ;((rd && rd.layers) || []).forEach(function (L) {
    if (!L.enabled || !(L.rooms || []).length) return
    ;(L.rooms || []).forEach(function (room) {
      var k = String(room.name).toUpperCase()
      if (anyMap[k] || names[k]) return
      names[k] = 1
      if (room.shelter) shelters[k] = 1
      if (room.gate) gates[k] = 1
    })
  })
  return {
    names: names, shelters: shelters, gates: gates, coords: coords, nbr: nbr, subs: subs,
    total: Object.keys(names).length, layerCount: 1,
    layerNames: [(hit.layer.sourceName || hit.layer.label || hit.layer.id) + ' 变体'],
    variant: hit.suffix,
    variantLayerId: hit.layer.id
  }
}

/* 区域房间集：优先走「角色专属地图变体」，否则按层合并。
 * ctx: { strict, excludedMap, reach, reachDenom }
 *      —— 前两个被 applyConditional 用到；后两个是 P5 的**后门**，见 structKeys 那一段。 */
export function regionRoomSets(rd, slugcat, ctx) {
  if (!rd || !rd.layers) return null
  var vhit = findVariant(rd, slugcat)
  if (vhit) return applyConditional(rd, variantRoomSets(rd, vhit), slugcat, ctx)

  /* 层序：order 升序，order 相同（模组全是同一个值）保持数组原序。
     这条规则与后端 core/regmap/model.py 的 _merge_layers() 一致，两边必须同口径——
     否则「关系图上的边」和「地图上的边」会悄悄分叉。 */
  var use = usableLayers(rd, slugcat).slice().sort(function (a, b) {
    return (Number(a.order) || 0) - (Number(b.order) || 0)
  })
  if (!use.length) return null
  var names = {}, shelters = {}, gates = {}, coords = {}, nbr = {}, subs = {}
  use.forEach(function (L) {
    ;(L.rooms || []).forEach(function (room) {
      var k = String(room.name).toUpperCase()
      names[k] = 1
      if (room.shelter) shelters[k] = 1
      if (room.gate) gates[k] = 1
      if (room.map) coords[k] = room.map
      if (room.subregion) subs[k] = room.subregion
      /* 邻居**非空才覆盖**，不是累加并集。
         模组改原版房间时只写它真正动过的那几行，累加会把「被删掉的边」永远留下来
         （过连 → 走不到的房间被判成可达）。空则保留低层的值：
         高层只写了 name/shelter 就没写 EXITS 的情况很常见（实测 825 间），
         整条覆盖会把它们变成孤岛（SB 边 128 → 39、CC 67 → 10）。 */
      var list = []
      ;(room.neighbors || []).forEach(function (t) {
        var n = String(t).toUpperCase()
        if (list.indexOf(n) < 0) list.push(n)
      })
      if (list.length) nbr[k] = list
    })
  })
  return applyConditional(rd, {
    names: names, shelters: shelters, gates: gates, coords: coords,
    nbr: nbr, subs: subs,
    total: Object.keys(names).length,
    layerCount: use.length,
    layerNames: use.map(function (L) { return L.sourceName || L.label || L.id })
  }, slugcat, ctx)
}

/* ---------------- 条件筛选 ---------------- */

/* 条件房间：{AR} 这类「只在某角色下存在」的房间不能算进分母，
   否则玩家永远做不到 100%。带剧情条件的（Watcher）无法静态判定，只标注不筛选。 */
export function conditionalIndex(rd) {
  var cond = {}
  ;((rd && rd.layers) || []).forEach(function (L) {
    ;(L.rooms || []).forEach(function (room) {
      if (!room.exclusive && !room.hidden) return
      var k = String(room.name).toUpperCase()
      var slot = cond[k] || (cond[k] = { exclusive: [], hidden: [] })
      ;(room.exclusive || []).forEach(function (n) { if (slot.exclusive.indexOf(n) < 0) slot.exclusive.push(n) })
      ;(room.hidden || []).forEach(function (n) { if (slot.hidden.indexOf(n) < 0) slot.hidden.push(n) })
    })
  })
  return cond
}

/* 房间名里带角色后缀的（RF_SAINTB02 / LM_BRIDGE04ARTY …）：这类房间只对那个角色存在，
   但模组大多没写 CONDITIONAL LINKS 声明，只能靠命名 + "它是孤岛"两条一起判。 */
export const ROOM_OWNER = [
  { re: /SAINT/i, cats: ['SAINT'] },
  { re: /ARTIFICER|ARTY/i, cats: ['ARTIFICER'] },
  { re: /SPEARMASTER|SPEAR/i, cats: ['SPEARMASTER', 'SPEAR'] },
  { re: /RIVULET/i, cats: ['RIVULET'] },
  { re: /GOURMAND|GOURM/i, cats: ['GOURMAND'] },
  { re: /HUNTER/i, cats: ['HUNTER'] },
  { re: /NIGHT/i, cats: ['NIGHTCAT', 'NIGHT'] }
]

export function roomOwners(name) {
  var up = String(name).toUpperCase()
  for (var i = 0; i < ROOM_OWNER.length; i++) {
    if (ROOM_OWNER[i].re.test(up)) return ROOM_OWNER[i].cats
  }
  return null
}

/* 某间房「生效层」的保序出口表：高层非空覆盖低层，与 `variantRoomSets()` 同口径。
   只给 `room : N : X` 这种按下标写的改写用，所以带个调用内缓存。 */
export function roomConnections(layers, name) {
  var best = null
  ;(layers || []).forEach(function (L) {
    ;(L.rooms || []).forEach(function (room) {
      if (String(room.name).toUpperCase() !== name) return
      if (room.connections && room.connections.length) {
        best = room.connections.map(function (c) { return c ? String(c).toUpperCase() : null })
      }
    })
  })
  return best || []
}

/* 条件改写（schema 5）：`CONDITIONAL LINKS` 的四列行——在某个角色下，把房间的
   某条出口改接到另一间房。GW 的 Spear / Artificer 就靠它：`GW_S01 : GW_A06 : GW_PIPE04`
   意思是"S01 通往 A06 的那个口，在这两个角色下改通 PIPE04"。不做这一步，
   A06 被 HIDEROOM 剔掉之后 S01 就成 0 度孤立点，整片"过去区"跟着断链。

   只改 `sets.nbr`（邻接），**不动名单、不动分母**：改写不增删房间。
   调用点必须在 `structuralIslands()` 之前 —— 它读的就是 `sets.nbr`，
   改完再判孤岛，才不会把"改接后才连通"的那片误判成结构性孤岛。 */
export function applyConditionalLinks(rd, sets, slugcat) {
  var use = usableLayers(rd, slugcat).slice().sort(function (a, b) {
    return (Number(a.order) || 0) - (Number(b.order) || 0)
  })
  var links = []
  use.forEach(function (L) { (L.conditionalLinks || []).forEach(function (x) { links.push(x) }) })
  if (!links.length) return 0
  var mine = {}
  mySlugcatNames(slugcat).forEach(function (n) { mine[n] = 1 })
  var connCache = {}, changed = 0
  links.forEach(function (L) {
    if (!(L.actors || []).some(function (a) { return mine[a] })) return
    var room = String(L.room || '').toUpperCase()
    var toEarly = String(L.to || '').toUpperCase()
    if (!sets.names[room]) {
      /* 规则 1 的例外（只给门）：变体地图表里常常没有门的矩形（V1.24 也踩过），
         而改写会把门接回某间房——后端照接、图上也画，清单缺它就成了"地图多一座门"。
         只在「它是门 + 目标已在集合里」时补进来，别的房不靠改写凭空复活。 */
      if (!/^GATE_/.test(room) || toEarly === 'DISCONNECTED' || !sets.names[toEarly]) return
      sets.names[room] = 1
      if (sets.gates) sets.gates[room] = 1
    }
    var to = String(L.to || '').toUpperCase()
    if (to !== 'DISCONNECTED' && !sets.names[to]) return /* 规则 2：目标不在集合就整条忽略 */
    var old = L.old ? String(L.old).toUpperCase() : null
    if (L.exit != null) {
      if (!(room in connCache)) connCache[room] = roomConnections(use, room)
      old = connCache[room][L.exit] || null
    }
    var list = sets.nbr[room]
    if (!list) { list = sets.nbr[room] = [] }
    if (old && old !== to) {
      var i = list.indexOf(old)
      if (i >= 0) { list.splice(i, 1); changed++ }
      var back = sets.nbr[old]
      var j = back ? back.indexOf(room) : -1
      if (j >= 0) { back.splice(j, 1); changed++ }
    }
    if (to !== 'DISCONNECTED') {
      if (list.indexOf(to) < 0) { list.push(to); changed++ }
      var tl = sets.nbr[to]
      if (!tl) { tl = sets.nbr[to] = [] }
      if (tl.indexOf(room) < 0) { tl.push(room); changed++ }
    }
  })
  sets.conditionalLinkRewrites = changed
  return changed
}

/* 条件 / 角色 / 手工三层筛选 + 结构性孤岛标注。
 * ctx: { strict, excludedMap }   strict !== false 即「严格口径」 */
export function applyConditional(rd, sets, slugcat, ctx) {
  var options = ctx || {}
  var strict = options.strict !== false
  var cond = conditionalIndex(rd)
  var mine = {}
  mySlugcatNames(slugcat).forEach(function (n) { mine[n] = 1 })
  var code = String((rd && rd.code) || '').toUpperCase()
  var manual = options.excludedMap ? options.excludedMap(code) : {}

  /* 先算"有效度数"：邻居里真正存在于这一层的才算。全层孤岛才可能是专属房间 */
  var deg = {}
  Object.keys(sets.names).forEach(function (k) {
    var list = (sets.nbr && sets.nbr[k]) || []
    var n = 0
    for (var i = 0; i < list.length; i++) if (sets.names[list[i]]) n++
    deg[k] = n
  })

  var dropped = 0, roleDropped = 0, manualDropped = 0, condDropped = 0
  Object.keys(sets.names).forEach(function (k) {
    var c = cond[k]
    var exclusiveOut = c && c.exclusive.length && !c.exclusive.some(function (n) { return mine[n] })
    var hidden = c && c.hidden.length && c.hidden.some(function (n) { return mine[n] })
    var byHand = strict && !!manual[k]
    var owners = roomOwners(k)
    /* 三条同时成立才按"角色专属"剔：① 名字带别的角色后缀 ② 当前不是那个角色 ③ 在本层是孤岛 */
    var byRole = strict && !!owners &&
      !owners.some(function (n) { return mine[n] }) && deg[k] === 0
    if (!(exclusiveOut || hidden || byHand || byRole)) return
    delete sets.names[k]
    delete sets.shelters[k]
    delete sets.gates[k]
    delete sets.coords[k]
    if (sets.nbr) delete sets.nbr[k]
    if (sets.subs) delete sets.subs[k]
    dropped++
    if (exclusiveOut || hidden) condDropped++
    if (byRole) roleDropped++
    if (byHand) manualDropped++
  })
  if (dropped) {
    sets.total = Object.keys(sets.names).length
    sets.conditionalDropped = condDropped /* 只算 EXCLUSIVEROOM/HIDEROOM，别把角色专属混进来 */
    sets.roleDropped = roleDropped
    sets.manualDropped = manualDropped
  }

  /* A-09 结构性孤岛：在条件 / 角色 / 手工三档筛完之后再跑，用的是**剩下的**房间集，
     所以「模组关掉一半导致某间房变孤岛」这类事不会顺带把它判成结构性不存在。

     **只打标记，不删房间**：
       · `sets.names` 仍是全量（含这些房），地图与清单要能把它们「归档查看」；
       · `sets.denom` 才是百分比分母（= total − structural），A-09 改的就是这个数；
       · `sets.structural[k]` 记 'story'（这条世界线不存在）/ 'role'（只有别的角色到得了）。
     删掉的话用户想看"这区还有哪些是别的猫的房"就查不到了 —— 那正是本次要修的东西。 */
  applyConditionalLinks(rd, sets, slugcat)
  var struct = structuralIslands(sets, slugcat, cond, strict)
  /* P5 后门（默认关）：`ctx.reachDenom` 为真时，人工重标可达的房间**也进分母**。
     默认关 —— D5 的决定是"只改显示"，改分母会让所有区域表的百分比同时变，
     而且与 `check_denom`（比口径）的期望不同。数据格式不用动，翻开关即可。 */
  var reachExtra = []
  if (ctx && ctx.reachDenom && ctx.reach) {
    Object.keys(ctx.reach).forEach(function (k) {
      var up = String(k).toUpperCase()
      if (struct[up]) { delete struct[up]; reachExtra.push(up) }
    })
  }
  var structKeys = Object.keys(struct).sort()
  sets.structural = struct
  sets.structuralRooms = structKeys
  sets.structuralDropped = structKeys.length
  sets.reachDenom = !!(ctx && ctx.reachDenom)
  sets.reachInDenom = reachExtra.sort()
  var sShel = 0, sGate = 0
  structKeys.forEach(function (k) {
    if (sets.shelters[k]) sShel++
    if (sets.gates[k]) sGate++
  })
  /* 庇护所 / 门也跟分母走（需求方确认）：不然"84 间里有 11 个庇护所"会自相矛盾 */
  sets.structuralShelters = sShel
  sets.structuralGates = sGate
  sets.total = Object.keys(sets.names).length
  sets.denom = sets.total - structKeys.length
  return sets
}

/* ---------------- 结构性孤岛 ---------------- */

/* A-09 结构性孤岛：这一局永远走不到，而且**原因与探索进度无关**的房间。
   它们不该进完成度分母，也不该出现在地图/清单里 —— 玩家不可能为了 100%
   去走一间在这条世界线上不存在的房。

   两类「不该存在」：
     ① 剧情 / 梦境 / 过去世界：`PV_DREAM_*`、`PV_END*`、`*_PAST`（Watcher 那条世界线）；
     ② 名字带别的角色后缀（`RF_SAINTB02`、`SE_SAINT03`）—— 这类房间模组常不写
        CONDITIONAL LINKS，`applyConditional()` 里「必须是孤岛」那条对它们失效：
        它们不是孤岛，是**整片都不属于当前角色**（`SE_SAINT1~5` 互相连着，一个入口都没有）。

   判据是**连通分量**，不是「这一档走到哪」：
   一个分量里的非门房间**全部**命中上面两类 → 整块剔（连门一起，门后面没东西可连）。
   这样做的两个理由：
     1. 只看单个名字会误伤 —— `UF_A_PIPE1PAST` 名字带 PAST，却和 `UF_A_PIPES2`/`UF_S1`
        连在主图上，是正常房间。按分量判，它所在分量有正常房，天然不剔。
     2. 与存档无关 —— 后端 `model._filter_rooms()` 也按同一条规则剔，两边才不会打架；
        若按「这一档走到哪」判，切存档就会改房间集，布局跟着重排（地图一跳一跳）。

   不动孤儿门：单独一个 `GATE_XX_YY` 自成一分量、里面没有任何标记房间 → 不归这里管，
   那是 A-01 的 6 座孤儿门问题（`gates_off` 已经把它们从图上摘掉了）。 */
export const STRUCTURAL_STORY = /PAST|DREAM|^PV_END/

/* 单房判据（只判剧情那类）：这间房在当前角色下「不该存在」吗。
   角色后缀那类不在这里判 —— 它受「严格/宽松」开关控制，放在 `structuralIslands()` 里，
   宽松口径下不剔（玩家自己愿意看到全部房间时，就别替他做主）。 */
export function structuralMark(name, mine, cond) {
  var up = String(name || '').toUpperCase()
  if (!STRUCTURAL_STORY.test(up)) return false
  var c = cond && cond[up]
  var excl = (c && c.exclusive) || []
  /* 带 `exclusive` 且当前角色在名单里 = 这个角色该有它（Watcher 的过去图对 ARTIFICER/SPEAR 是真地形） */
  for (var i = 0; i < excl.length; i++) if (mine[excl[i]]) return false
  return true
}

/* 分量判据：返回要整块剔掉的房号（含分量里的门）。
   `strict === false`（宽松口径）时不剔角色专属那类 —— 与 `applyConditional()` 的 byRole 同一条开关。 */
export function structuralIslands(sets, slugcat, cond, strict) {
  var names = (sets && sets.names) || {}
  var nbr = (sets && sets.nbr) || {}
  var mine = {}
  mySlugcatNames(slugcat).forEach(function (n) { mine[n] = 1 })

  var byRole = strict !== false
  var mark = {}, marked = 0
  Object.keys(names).forEach(function (k) {
    if (structuralMark(k, mine, cond)) { mark[k] = 'story'; marked++; return }
    if (!byRole) return
    var owners = roomOwners(k)
    if (owners && !owners.some(function (n) { return mine[n] })) {
      mark[k] = 'role'; marked++
    }
  })
  if (!marked) return {}

  /* 邻接先对称化：与 `reachClosure()` 同一口径，单向声明的边不能被当成断路 */
  var adj = {}
  Object.keys(names).forEach(function (a) {
    adj[a] = adj[a] || {}
    ;(nbr[a] || []).forEach(function (b) {
      b = String(b).toUpperCase()
      if (!names[b] || b === a) return
      adj[a][b] = 1
      adj[b] = adj[b] || {}
      adj[b][a] = 1
    })
  })

  var seen = {}, out = {}
  Object.keys(names).forEach(function (start) {
    if (seen[start]) return
    var comp = [], queue = [start]
    seen[start] = 1
    while (queue.length) {
      var cur = queue.pop()
      comp.push(cur)
      Object.keys(adj[cur] || {}).forEach(function (nx) {
        if (seen[nx]) return
        seen[nx] = 1
        queue.push(nx)
      })
    }
    /* 分量里只要有一间「该存在的普通房间」，就不是结构性孤岛 */
    var solid = 0, tagged = 0, kind = 'role'
    comp.forEach(function (k) {
      if (k.indexOf('GATE_') === 0) return
      if (mark[k]) { tagged++; if (mark[k] === 'story') kind = 'story' }
      else solid++
    })
    if (solid || !tagged) return
    /* 一块里既有剧情又有角色专属时按 `story` 记（与后端 `_structural_islands()` 同一取舍） */
    comp.forEach(function (k) { out[k] = kind })
  })
  return out
}

/* ---------------- 完成度汇总 ---------------- */

/* 为每个角色 / 区域计算完成度。
 *
 * deps:
 *   regionData(code)   → 区域数据（state.regions 查表）
 *   strict             → 严格口径（state.roomStrict !== false）
 *   excludedMap(code)  → 手工排除表
 *   regionCount        → 已导入区域数（state.regions 的键数）
 *   sources            → 来源列表 [{enabled}]（state.sources）
 *
 * 就地写入 res.completion 与 res.completionSummary，与旧实现一致（调用方依赖这个副作用：
 * 后续所有渲染直接读 r.completion）。返回 res 便于链式使用。
 */
export function computeCompletions(res, deps) {
  var d = deps || {}
  var regionData = d.regionData || function () { return null }
  var ctx = { strict: d.strict !== false, excludedMap: d.excludedMap }
  var withData = 0, allRegions = 0, pcts = []
  ;(res.campaigns || []).forEach(function (c) {
    /* 第 ④ 类：先记下「这一局去过哪些区域」，供跨区进入判定。
       口径是「这个区有房间被走过」，不是「这扇门走过」——粗一档，但方向安全：
       宁可少判几间不可达，也不要把「其实从隔壁走得进来」的房间钉成永久孤岛。 */
    var vcodes = {}
    ;(c.regions || []).forEach(function (rr) {
      if ((rr.roomList || []).length) vcodes[String(rr.name).toUpperCase()] = 1
    })
    ;(c.regions || []).forEach(function (r) {
      allRegions++
      var rd = regionData(r.name)
      var visited = r.roomList || []
      var out = {
        total: null, visited: 0, unknown: 0, pct: null,
        source: 'none', partial: false, sheltersTotal: null, sheltersVisited: 0,
        gatesTotal: null, gatesVisited: 0, unvisited: [],
        /* A-09：被「结构性孤岛」剔掉的房间数 / 名单（诊断与自检用） */
        structuralDropped: 0, structuralRooms: [],
        addonNew: 0, reason: 'none', layerNames: []
      }

      if (rd) {
        out.addonNew = rd.addonNewRooms || 0
        out.baseRooms = rd.baseRooms || 0
        out.unionRooms = rd.unionRooms || 0
        out.officialAvailable = !!rd.officialAvailable
      }

      var sets = regionRoomSets(rd, c.slugcat, ctx)
      if (sets && sets.total) {
        /* 闭包必须在下面那个遍历之前算：那个循环会 delete sets.names[key] 做「已访问命中」，
           跑完 names 就只剩未访问的房间，闭包拿不到完整分母。 */
        out.reach = reachClosure(regionGraph(sets), visited, vcodes, r.name)
        /* A-09：分母是 `sets.denom`（= 全量 − 结构性孤岛），不是 `sets.total`。
           房间本身还在集合里（要能「归档查看」），所以两者分开记：
           `total` 给百分比与「N 间」，`roomsAll` 给「本区共几间」。 */
        out.structuralDropped = sets.structuralDropped || 0
        out.structuralRooms = sets.structuralRooms || []
        out.total = (sets.denom == null) ? sets.total : sets.denom
        out.roomsAll = sets.total
        out.source = 'import'
        out.layerNames = sets.layerNames || []
        out.variant = sets.variant || null
        out.conditionalDropped = sets.conditionalDropped || 0
        out.roleDropped = sets.roleDropped || 0
        out.manualDropped = sets.manualDropped || 0
        var hit = 0
        visited.forEach(function (name) {
          var key = String(name).toUpperCase()
          /* 分母里没有的不认（结构性孤岛归「其他房间」栏，不进完成度）：
             不这么挡的话，存档里真有这间房的记录时 pct 会超过 100% */
          if (sets.structural && sets.structural[key]) { out.unknown++; return }
          if (sets.names[key]) {
            hit++
            delete sets.names[key]
          } else out.unknown++
        })
        out.visited = hit
        /* 分母已经在上面被 A-09 剔过结构性孤岛，这里直接用；不要再换回 regionRoomSets().total，
           否则「界面显示 x/89、百分比却按 85 算」会立刻对不上。 */
        out.pct = out.total ? hit / out.total * 100 : null
        /* 未探索清单同样不含结构性孤岛：它们归「其他房间」栏，混进来算两遍账 */
        out.unvisited = Object.keys(sets.names).filter(function (k) {
          return !(sets.structural && sets.structural[k])
        }).sort()
        /* 庇护所 / 门跟分母走：结构性孤岛里的不计（需求方确认） */
        out.sheltersTotal = Object.keys(sets.shelters).length - (sets.structuralShelters || 0)
        out.gatesTotal = Object.keys(sets.gates).length - (sets.structuralGates || 0)
        visited.forEach(function (name) {
          var key = String(name).toUpperCase()
          if (sets.shelters[key]) out.sheltersVisited++
          if (sets.gates[key]) out.gatesVisited++
        })
        withData++
      } else if (rd && (rd.layers || []).length) {
        /* 有数据但算不出分母：区分「全是仅地图」和「来源被全部熄灭」 */
        var anyUsable = usableLayers(rd, c.slugcat).length > 0
        out.partial = true
        out.reason = anyUsable ? 'disabled' : 'maponly'
        out.source = 'partial'
      }

      if (out.pct != null) pcts.push(out.pct)
      r.completion = out
    })
  })
  var sources = d.sources || []
  res.completionSummary = {
    regionsWithData: withData,
    regionsTotal: allRegions,
    avgPct: pcts.length ? pcts.reduce(function (a, b) { return a + b; }, 0) / pcts.length : null,
    importedCodes: d.regionCount || 0,
    activeSources: sources.filter(function (s) { return s.enabled }).length,
    totalSources: sources.length
  }
  return res
}
