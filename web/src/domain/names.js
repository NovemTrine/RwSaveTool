/* 名称层 —— 译名归一化、匹配、展示标签。
 *
 * 平移自 ui/rw_gui.html（v1.3.4），逻辑与字符串处理逐字保留。**唯一的结构性改动**：
 * 旧代码在 applyTranslations() 里直接改写 SLUGCAT_ZH / REGION_MAP / CREATURE_ZH /
 * COMMUNITY_ZH 这四个全局字典；这里改为「出厂值（constants.js，只读）+ 覆盖层 → 派生一份
 * 生效表」，由 makeNamebook() 返回。因此 **不再存在跨模块的可变全局状态**。
 *
 * 为什么必须这么改：write-through 到常量表会让任何一次译名加载永久污染进程内的"出厂值"，
 * 之后的「恢复默认」只能靠再遍历一遍 BASE_ZH 反向修补（旧代码确实是这么做的）。
 * 一旦重写成响应式界面，这种修补顺序会变成难以复现的 bug。
 *
 * 语义等价性由 test/parity/names.test.mjs 对拍旧实现保证。
 */

import {
  SLUGCAT_ZH, REGION_MAP, COMMUNITY_ZH, CREATURE_ZH, CREATURE_VARIANT_ZH
} from './constants.js'

/* 四类可译条目。「通行证」随 v1.3.2 §28 下线，桶已删除。
   老用户的 _translations.json 里可能还留着 passages，后端 load() 不读、_write() 原样带回。 */
export const TR_KINDS = [
  { key: 'creatures', label: '生物' },
  { key: 'regions', label: '区域' },
  { key: 'slugcats', label: '角色' },
  { key: 'communities', label: '好感' }
]

/* 出厂值（只读快照，供「恢复默认」与差异判断） */
export const BASE_ZH = Object.freeze({
  slugcats: Object.freeze(Object.assign({}, SLUGCAT_ZH)),
  creatures: Object.freeze(Object.assign({}, CREATURE_ZH)),
  communities: Object.freeze(Object.assign({}, COMMUNITY_ZH)),
  regions: Object.freeze((function () {
    var m = {}
    Object.keys(REGION_MAP).forEach(function (k) { m[k] = REGION_MAP[k][0] })
    return m
  })())
})

/* ---------------- 归一化与匹配 ---------------- */

/* 玩家的对照表按「英文名 | 中文」写，条目可能是代码也可能是显示名。
   统一归一化（BOM/全角/大小写/空格标点/前导 the）后建索引，避免为每条规则写特判。 */
export function trNorm(s) {
  return String(s == null ? '' : s)
    .replace(/^\uFEFF/, '')
    .replace(/｜/g, '|')
    .trim()
    .toLowerCase()
    .replace(/[^0-9a-z\u4e00-\u9fff]+/g, '')
    .replace(/^the/, '')
}

/* 分类 → { 大写代码: 真实代码 }
 * deps: { regions, score }  —— 旧实现读全局 state.regions / CREATURE_SCORE，这里显式传入。 */
export function trCodes(kind, deps) {
  var regions = (deps && deps.regions) || {}
  var score = (deps && deps.score) || { scores: {} }
  var m = {}
  if (kind === 'regions') {
    Object.keys(REGION_MAP).forEach(function (c) { m[String(c).toUpperCase()] = c })
    Object.keys(regions).forEach(function (c) { m[String(c).toUpperCase()] = c })
    return m
  }
  if (kind === 'creatures') {
    Object.keys(CREATURE_ZH).forEach(function (c) { m[c] = c })
    Object.keys((score && score.scores) || {}).forEach(function (c) { m[c] = c })
    return m
  }
  Object.keys(BASE_ZH[kind] || {}).forEach(function (c) { m[c] = c })
  return m
}

/* 一次性把四类的「归一化键 → 代码」索引建好（每次预览建一次，足够快） */
export function trBuildCtx(deps) {
  var scoreEntry = deps.scoreEntry
  var regions = deps.regions || {}
  var ctx = { codes: {}, idx: {} }
  TR_KINDS.forEach(function (k) {
    var kind = k.key
    var codes = trCodes(kind, deps)
    var idx = {}
    ctx.codes[kind] = codes
    function put(key, code) {
      var n = trNorm(key)
      if (!n || n.length < 3) return /* 太短的键（All）只认代码精确匹配 */
      if (!(n in idx)) idx[n] = code
    }
    Object.keys(codes).forEach(function (up) { put(codes[up], codes[up]) })
    if (kind === 'creatures') {
      Object.keys(codes).forEach(function (c) {
        var e = scoreEntry(c)
        if (e && e.en) put(e.en, c)
      })
    } else if (kind === 'regions') {
      Object.keys(codes).forEach(function (c) {
        var pair = REGION_MAP[c]
        if (pair && pair[1]) put(pair[1], c)
        var rd = regions[c]
        if (rd) { put(rd.displayName || '', c); put(rd.nameEn || '', c) }
      })
    }
    ctx.idx[kind] = idx
  })
  return ctx
}

export function trMatch(key, curKind, cross, ctx) {
  var raw = String(key == null ? '' : key).trim()
  if (!raw) return null
  var upper = raw.toUpperCase()
  var n = trNorm(raw)
  var order = [curKind]
  if (cross) TR_KINDS.forEach(function (k) { if (k.key !== curKind) order.push(k.key) })
  var i, codes = ctx.codes, idx = ctx.idx
  for (i = 0; i < order.length; i++) { /* ① 代码精确命中优先 */
    if (codes[order[i]][upper]) return { kind: order[i], code: codes[order[i]][upper], how: 'code' }
  }
  if (!n) return null
  for (i = 0; i < order.length; i++) { /* ② 归一化英文命中 */
    if (idx[order[i]][n]) return { kind: order[i], code: idx[order[i]][n], how: 'en' }
  }
  return null
}

export function trParseTable(text) {
  var rows = []
  String(text == null ? '' : text).replace(/^\uFEFF/, '').split(/\r?\n/).forEach(function (line, i) {
    var s = line.replace(/｜/g, '|').trim()
    if (!s) return
    if (s.charAt(0) === '#' || s.indexOf('//') === 0) return
    var sep = s.indexOf('|')
    if (sep < 0) {
      var tab = s.indexOf('\t')
      if (tab < 0) { rows.push({ line: i + 1, raw: s, key: s, val: '', bad: '缺少分隔符' }); return }
      sep = tab
    }
    var key = s.slice(0, sep).trim(), val = s.slice(sep + 1).trim()
    if (!key) { rows.push({ line: i + 1, raw: s, key: '', val: val, bad: '缺少条目名' }); return }
    rows.push({ line: i + 1, raw: s, key: key, val: val, extra: val.indexOf('|') >= 0 })
  })
  return rows
}

export function trBulkPreview(text, curKind, cross, deps) {
  var rows = trParseTable(text), ctx = trBuildCtx(deps)
  var out = { rows: rows, hits: [], miss: [], skipped: 0, dups: 0, same: 0, byKind: {} }
  var seen = {}
  rows.forEach(function (r) {
    if (r.bad) { out.miss.push(r); return }
    if (!r.val) { out.skipped++; return } /* 中文留空 = 不导入，不当作"清空该条" */
    var m = trMatch(r.key, curKind, cross, ctx)
    if (!m) { out.miss.push(r); return }
    var sig = m.kind + '|' + m.code
    if (seen[sig]) out.dups++; else seen[sig] = 1
    var val = r.val.slice(0, 32)
    var base = (BASE_ZH[m.kind] || {})[m.code] || ''
    var same = (val === base) /* 与内置译名相同 → 不写覆盖，也要在预览里说清楚 */
    if (same) out.same++
    out.hits.push({
      kind: m.kind, code: m.code, val: val, base: base,
      line: r.line, how: m.how, same: same
    })
    out.byKind[m.kind] = (out.byKind[m.kind] || 0) + 1
  })
  return out
}

/* 命中项 → 可提交的 payload：以现有覆盖层为底，值等于出厂值时删掉覆盖（与列表保存同口径） */
export function trBulkPayload(res, translations) {
  var TR = translations || {}
  var buckets = {}
  res.hits.forEach(function (h) {
    var base = (BASE_ZH[h.kind] || {})[h.code] || ''
    if (!h.val || h.val === base) return
    if (!buckets[h.kind]) buckets[h.kind] = {}
    buckets[h.kind][h.code] = h.val
  })
  Object.keys(buckets).forEach(function (kind) {
    var merged = {}
    Object.keys(TR[kind] || {}).forEach(function (c) { merged[c] = TR[kind][c] })
    Object.keys(buckets[kind]).forEach(function (c) { merged[c] = buckets[kind][c] })
    buckets[kind] = merged
  })
  return buckets
}

export function trKindLabel(kind) {
  var hit = TR_KINDS.filter(function (k) { return k.key === kind })[0]
  return (hit && hit.label) || kind
}

/* 某一类的候选条目（译名弹窗的列表）。
 *
 * 每类的来源在旧实现里各不相同，注释保留原委，因为"为什么这里要多补一批"
 * 是这类界面最容易改错的地方：
 *   · regions  —— ① 内置对照表（有出厂中文名）
 *                 ② 导入了区域数据、但表里没有的（模组 / 变体）→ 用 DisplayName 当名，base 留空
 *                 ③ 只出现在存档里、既没导入也没内置译名的 → 也要能加译名，否则永远改不了
 *                 ④ 已有自定义译名的键 → 换存档后条目不能"消失"
 *   · creatures —— 内置表 + 计分表里出现但内置表没有的
 *   · slugcats  —— ① 官方角色（出厂顺序固定，永远在前）
 *                 ② 存档里出现过的（模组角色只能从这里来）
 *                 ③ 已经存过自定义译名的键
 *
 * deps: { regions, translations, result, scoreEntry, scoreTable }
 */
export function trOptions(kind, deps) {
  var d = deps || {}
  var regions = d.regions || {}
  var TR = d.translations || {}
  var result = d.result || null
  var scoreEntry = d.scoreEntry || function () { return null }
  var out = []
  var seen = {}

  function push(code, base, en) {
    var key = String(code || '').trim()
    if (!key || seen[key]) return
    seen[key] = 1
    out.push({ code: key, base: base || '', en: en || '' })
  }

  if (kind === 'regions') {
    Object.keys(BASE_ZH.regions).forEach(function (code) {
      var en = (REGION_MAP[code] && REGION_MAP[code][1]) || ''
      push(code, BASE_ZH.regions[code], en)
    })
    Object.keys(regions).forEach(function (code) {
      var rd = regions[code] || {}
      push(String(code).toUpperCase(), '', rd.displayName || rd.nameZh || '')
    })
    Object.keys(TR.regions || {}).forEach(function (code) { push(code, '', '') })
    ;((result && result.campaigns) || []).forEach(function (c) {
      ;(c.regions || []).forEach(function (r) { push(r.name, '', '') })
      if (c.denRegionAbbr) push(c.denRegionAbbr, '', '')
    })
    out.sort(function (a, b) { return a.code.localeCompare(b.code) })
    return out
  }

  if (kind === 'creatures') {
    Object.keys(CREATURE_ZH).forEach(function (code) {
      var e = scoreEntry(code)
      push(code, CREATURE_ZH[code], (e && e.en) || '')
    })
    var table = (d.scoreTable && d.scoreTable.scores) || {}
    Object.keys(table).forEach(function (code) {
      var e2 = scoreEntry(code)
      push(code, (e2 && e2.zh) || '', (e2 && e2.en) || '')
    })
    out.sort(function (a, b) { return a.code.localeCompare(b.code) })
    return out
  }

  if (kind === 'slugcats') {
    Object.keys(BASE_ZH.slugcats).forEach(function (code) {
      push(code, BASE_ZH.slugcats[code], code)
    })
    var mods = []
    ;((result && result.campaigns) || []).forEach(function (c) {
      if (c && c.slugcat) mods.push(c.slugcat)
    })
    Object.keys(TR.slugcats || {}).forEach(function (code) { mods.push(code) })
    mods.sort(function (a, b) { return String(a).localeCompare(String(b)) })
    /* 模组角色没有出厂中文名，副标题标一句来源，免得看成"漏翻译" */
    mods.forEach(function (code) { push(code, '', '存档内名称') })
    return out
  }

  Object.keys(BASE_ZH[kind] || {}).sort().forEach(function (code) {
    push(code, BASE_ZH[kind][code], '')
  })
  return out
}

/* 已自定义多少条（弹窗顶部那句话，以及分类按钮上的小数字） */
export function trCount(translations, kind) {
  var TR = translations || {}
  if (kind) return Object.keys(TR[kind] || {}).length
  var n = 0
  TR_KINDS.forEach(function (k) { n += Object.keys(TR[k.key] || {}).length })
  return n
}

/* ---------------- 展示名 ---------------- */

/* 多个代码名取公共前缀简写：CicadaA + CicadaB → CicadaA/B */
export function shortEn(keys) {
  if (!keys || !keys.length) return ''
  if (keys.length === 1) return keys[0]
  var p = keys[0]
  keys.forEach(function (k) { while (p && k.indexOf(p) !== 0) p = p.slice(0, -1) })
  return p + keys.map(function (k) { return k.slice(p.length) }).join('/')
}

export function variantLabel(g) {
  var keys = Object.keys(g.variants)
  if (keys.length < 2) return ''
  return keys.map(function (k) {
    var v = CREATURE_VARIANT_ZH[k]
    return (v ? v : k) + ' ' + g.variants[k]
  }).join(' · ')
}

/* 雨眠点形如 RF_S04 / LC_shelter_above：取第一个下划线前的片段作为区域缩写 */
export function denAbbr(denPos) {
  var d = String(denPos == null ? '' : denPos)
  if (!d) return ''
  var i = d.indexOf('_')
  return (i > 0 ? d.slice(0, i) : d).toUpperCase()
}

/* 构造一份「生效译名表」。
 *
 * 参数：
 *   regions      导入的区域完整数据（state.regions），键为大写区域码
 *   regionList   区域摘要列表（RPC `regions` 的返回，数组），用于补模组区域的出厂名
 *   translations 用户覆盖层（_translations.json），形如 { slugcats:{}, regions:{}, ... }
 *
 * 返回的每个函数语义与旧实现逐字一致，尤其 regionInfo/regionLabel 必须返回
 * **覆盖后**的中文名（旧代码是把覆盖写回 REGION_MAP 实现的）。
 *
 * 合并顺序必须与旧代码一致，否则模组区域的标签会变：
 *   出厂值 → regionList 补录（旧 loadRegions 里的 `if (!REGION_MAP[code])`）
 *   → 用户译名覆盖（旧 applyTranslations 里的无条件赋值）
 * 注意"补录"只填空缺、不覆盖已有 —— 旧代码用 `!REGION_MAP[item.code]` 判断，
 * 而 applyTranslations 先跑的话表里已经有该 code（可能是译名），于是不会补。
 * 这里保持同样的"先到先得 + 译名最后无条件覆盖"。 */
export function makeNamebook(opts) {
  var options = opts || {}
  var regions = options.regions || {}
  var regionList = options.regionList || []
  var translations = options.translations || {}

  /* 合并后的四张表：先还原出厂值，再叠覆盖项（顺序与 applyTranslations 一致） */
  var zh = {
    slugcats: Object.assign({}, BASE_ZH.slugcats),
    creatures: Object.assign({}, BASE_ZH.creatures),
    communities: Object.assign({}, BASE_ZH.communities)
  }
  var regionMap = {}
  Object.keys(REGION_MAP).forEach(function (k) {
    regionMap[k] = [REGION_MAP[k][0], REGION_MAP[k][1]]
  })

  Object.keys(BASE_ZH.slugcats).forEach(function (k) { zh.slugcats[k] = BASE_ZH.slugcats[k] })
  Object.keys(BASE_ZH.creatures).forEach(function (k) { zh.creatures[k] = BASE_ZH.creatures[k] })
  Object.keys(BASE_ZH.communities).forEach(function (k) { zh.communities[k] = BASE_ZH.communities[k] })
  Object.keys(translations.slugcats || {}).forEach(function (k) { zh.slugcats[k] = translations.slugcats[k] })
  Object.keys(translations.creatures || {}).forEach(function (k) { zh.creatures[k] = translations.creatures[k] })
  Object.keys(translations.communities || {}).forEach(function (k) { zh.communities[k] = translations.communities[k] })

  Object.keys(BASE_ZH.regions).forEach(function (k) {
    if (!regionMap[k]) regionMap[k] = [BASE_ZH.regions[k], '']
    regionMap[k][0] = BASE_ZH.regions[k]
  })

  /* 模组区域：区域数据里有中文名就补进出厂表（旧 loadRegions 的同一行为）。
     这一步让 regionInfo() 对模组区域也返回 {zh,en}，regionLabel 才会走
     「中文 English」而不是「displayName 代码」那条分支。 */
  regionList.forEach(function (item) {
    if (!item || !item.code || !item.nameZh) return
    var code = String(item.code).toUpperCase()
    if (!regionMap[code]) regionMap[code] = [item.nameZh, item.nameEn || '']
  })

  Object.keys(translations.regions || {}).forEach(function (k) {
    var code = String(k).toUpperCase()
    if (!regionMap[code]) regionMap[code] = [translations.regions[k], '']
    else regionMap[code][0] = translations.regions[k]
  })

  function importedRegion(code) {
    var key = String(code == null ? '' : code).toUpperCase()
    return (regions && regions[key]) || null
  }

  function regionInfo(code) {
    var v = regionMap[String(code == null ? '' : code).toUpperCase()]
    return v ? { zh: v[0], en: v[1] } : null
  }

  /* 内置对照表里有中文名的才算「已识别」；用户自定义译名补进来的条目不算，
     这样能给模组区域加译名，但不会把"没内置译名"这件事糊过去。 */
  function regionIsBuiltin(code) {
    return !!(BASE_ZH.regions && BASE_ZH.regions[String(code == null ? '' : code).toUpperCase()])
  }

  /* 名称优先级：内置/自定义中文 → 导入数据里的区域原名（NameZh / DisplayName）→ 空 */
  function regionZh(code) {
    var i = regionInfo(code)
    if (i && i.zh) return i.zh
    var rd = importedRegion(code)
    return (rd && (rd.nameZh || rd.displayName)) || ''
  }

  function regionEn(code) {
    var i = regionInfo(code)
    if (i && i.en) return i.en
    var rd = importedRegion(code)
    return (rd && rd.displayName) || ''
  }

  /* 统一标签：内置 →「中文 English」；只有中文（自定义译名）→「中文 代码」；
     只有原名 →「原名 代码」；都没有 → 代码本身。 */
  function regionLabel(code) {
    var c = String(code == null ? '' : code).toUpperCase()
    var i = regionInfo(c)
    if (i && i.zh && i.en) return i.zh + ' ' + i.en
    if (i && i.zh) return i.zh + ' ' + c
    var rd = importedRegion(c)
    if (rd && rd.displayName) return rd.displayName + ' ' + c
    return c || '—'
  }

  return {
    regionMap: regionMap,
    zh: zh,
    regionInfo: regionInfo,
    regionIsBuiltin: regionIsBuiltin,
    regionZh: regionZh,
    regionEn: regionEn,
    regionLabel: regionLabel,
    slugZh: function (s) { return zh.slugcats[s] || '' },
    commZh: function (s) { return zh.communities[s] || s },
    creatureZh: function (s) { return zh.creatures[s] || s },
    trCodes: function (kind) { return trCodes(kind, { regions: regions }) }
  }
}
