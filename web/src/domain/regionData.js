/* 区域数据弹窗的**纯展示模型** —— 把 `session.regionList` 的摘要条目
 * 摊成「区域卡片 → 层行」的扁平结构，模板只负责画。
 *
 * 为什么单独抽一层：
 *   1. 这份列表的每一行都是「同一个来源在多个区域里的不同投影」。哪个字段是
 *      `rooms` 计数、哪个是 `roomCount`、`dupOf` 指向谁，混淆一次就是"来源点不亮"。
 *      摊平在一处，改口径只改这里。
 *   2. 搜索匹配的归一化规则（小写 + 去空白与连字符）必须与旧实现逐字一致，
 *      否则 `GWold` / `DSL` 这种驼峰缩写会搜不到 —— 那是用户最先发现的那类问题。
 *
 * 与旧 `regionCard()` / `regionMatches()` 的对应关系写在每个函数上方。
 */

/* 搜索归一化：只做「小写 + 去空白与连字符」。
 * 区域缩写本身就是 `GWold` / `DSL` 这种驼峰，硬拆词反而会把 `SI` 搜成一片。 */
export function regionQuery(text) {
  return String(text || '').trim().toLowerCase().replace(/[\s_-]/g, '')
}

/* `regionMatches(item)` 的组件版：haystack 里的字段与旧实现一一对应
 * （code / nameZh / nameEn / 内置中文 / 内置英文）。 */
export function regionMatches(item, query, namebook) {
  var q = regionQuery(query)
  if (!q) return true
  var code = String((item && item.code) || '').toUpperCase()
  var info = (namebook && namebook.regionInfo(code)) || null
  var hay = [
    code,
    item && item.nameZh,
    item && item.nameEn,
    info && info.zh,
    info && info.en
  ].map(function (x) {
    return String(x || '').toLowerCase().replace(/[\s_-]/g, '')
  }).join('|')
  return hay.indexOf(q) >= 0
}

function layerName(L) {
  return L.sourceName || L.label || L.id || ''
}

/* 单个区域 → 卡片模型。
 * opts: { namebook, sources, hideDup }
 * 返回 null 表示这个区域被搜索过滤掉了。
 */
export function buildRegionCard(item, opts) {
  var o = opts || {}
  var layers = (item && item.layers) || []
  var hideDup = !!o.hideDup
  var namebook = o.namebook || null
  var sources = o.sources || []

  function dupName(id) {
    var s = sources.filter(function (x) { return x.id === id })[0]
    return s ? (s.name || id) : (id || '')
  }

  var onCount = layers.filter(function (L) { return L.enabled }).length
  var tags = [{ cls: onCount ? 'ok' : 'off', text: onCount + ' / ' + layers.length + ' 个来源点亮' }]
  if (item.activeRooms) tags.push({ cls: '', text: '参与计算 ' + item.activeRooms + ' 间' })

  var meta = [layers.length + ' 个来源']
  if (layers.length > 1) meta.push('并集 ' + (item.unionRooms || 0) + ' 间')

  var rows = []
  layers.forEach(function (L) {
    /* №8：默认收起重复层（和主界面的 chips 用同一个开关），关掉才显示，便于排查 */
    if (L.dupOf && hideDup) return

    var sub = []
    sub.push((L.rooms || 0) + ' 间')
    sub.push(L.kind === 'official' ? '官方' : '模组')
    if (L.hasWorldFile === false) sub.push('仅地图（无 world 文件）')
    else sub.push('完整清单')
    if (L.upToDate === false) sub.push('源文件已变化')
    if (L.dupOf) sub.push('与「' + dupName(L.dupOf) + '」重复·已折叠')

    var name = layerName(L)
    rows.push({
      id: L.id,
      sourceId: L.sourceId || L.id,
      code: item.code,
      name: name,
      rooms: L.rooms || 0,
      dup: !!L.dupOf,
      /* 类名与旧实现逐字一致：`check_sources` / `check_denom` 靠 `.src-chip` 定位 */
      cls: 'src-chip' + (L.enabled ? ' on' : '') + ' k-' + (L.sourceKind || 'mod') +
        (L.mapOnly ? ' maponly' : '') + (L.dupOf ? ' dup' : ''),
      tip: name + (L.dupOf
        ? '：与「' + dupName(L.dupOf) + '」内容重复，已默认折叠'
        : (L.mapOnly ? '：仅地图（无 world 文件），不参与分母' : '：点击切换是否参与计算')),
      sub: sub.join(' · '),
      /* 几何图只需要房间数据，跟 map_image 有没有无关 —— 所以按钮只看 rooms */
      canMap: (L.rooms || 0) > 0
    })
  })

  var info = namebook ? namebook.regionInfo(item.code) : null
  var dispZh = (item && (item.nameZh || (info && info.zh))) || ''
  var dispEn = (item && (item.nameEn || (info && info.en))) || ''

  return {
    code: item.code,
    zh: dispZh,
    en: dispEn,
    title: dispZh || dispEn || item.code,
    meta: meta,
    tags: tags,
    layers: rows,
    hasLayers: layers.length > 0
  }
}

/* 整份列表（含过滤）。
 * `list` 是 `session.regionList`；`opts` 同上，另外接受 `query`。 */
export function buildRegionCards(list, opts) {
  var o = opts || {}
  var out = []
  ;(list || []).forEach(function (item) {
    if (!regionMatches(item, o.query, o.namebook)) return
    out.push(buildRegionCard(item, o))
  })
  return out
}

/* 「房间渲染缓存」那一行的文案。旧实现是拼 innerHTML，这里只算文本，
 * 由组件决定哪一段加粗 —— 但**必须保持 `X MB` 与 `N 张` 相邻可读**，
 * 回归脚本就是在这段 textContent 里找 `MB` / `张` / `0 张`。 */
export function cacheText(cache) {
  var c = cache || {}
  if (c.loading) return '房间渲染缓存 · 统计中…'
  if (!c.ok) return '房间渲染缓存 · 读不到占用（' + (c.error || '未知') + '）'
  var mb = (c.bytes || 0) / 1048576
  var n = c.files || 0
  return '房间渲染缓存 · ' + (mb < 0.1 ? '不足 0.1' : mb.toFixed(1)) + ' MB · ' + n + ' 张'
}

export function cacheLimitText(cache) {
  var c = cache || {}
  if (c.loading || !c.ok) return ''
  return '（上限 ' + Math.round((c.limit || 0) / 1048576) + ' MB，超出自动淘汰最旧）'
}
