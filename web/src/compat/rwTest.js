/* `window.__rwTest` —— 回归脚本的唯一接口。
 *
 * 这里只注册**已经接真**的钩子。没实现的（关系图 / 房间卡 / 几何像素）
 * 故意不占位：`baseline.py` 的 contract 节会因此报"缺失"，比"注册一个返回 null
 * 的假钩子"有用得多 —— 后者会让 baseline 全绿但什么都没验证。
 *
 * ⚠️ 形参个数是契约的一部分。`baseline.py` 采集的是 `fn.length`，少写一个形参
 *    就记一次回归。所以：
 *      · **不用 rest 参数**（`(...args)` 的 length 是 0）；
 *      · **不用默认值参数**（`f(a = 1)` 的 length 也是 0）；
 *      · 需要"可选的第 4 个参数"时，用 `arguments` 取，别写进形参
 *        （`reach` 钩子就是这么处理的，旧实现有同样的注释）。
 */

import { regionRoomSets, canonSlugcat } from '../domain/completion.js'
import { regionGraph, reachClosure } from '../domain/reach.js'
import { buildMarkdown } from '../domain/markdown.js'
import { buildRegionOverview } from '../domain/overview.js'
import { BASE_ZH } from '../domain/names.js'
import { useMap } from '../stores/map.js'
import { useRoom, roomLiveBytes, roomLiveCount, roomPrefetchPending, roomCacheClearL1 } from '../stores/room.js'
import { useGraph } from '../stores/graph.js'
import { useEditMap } from '../stores/editmap.js'
import { useExportTip } from '../stores/exportTip.js'
import { roomPaletteOf, applyRoomPalette } from '../domain/roomPalette.js'
import { badgeRadius } from '../domain/roomDraw.js'

/* 扇区数由 Donut 组件每次渲染时写回（旧实现是模块级 lastSlices）。
   不挂在 __rwTest 上：多一个键就多一条契约，会让 baseline 的契约节白红一次。 */
let slices = 0

export function installRwTest(session, config) {
  const T = {}

  const camp = () => session.currentCampaign
  const regionData = (code) => session.regions[String(code || '').toUpperCase()] || null

  /* ---------------- 基础 ---------------- */

  T.ready = function () {
    return !!(session.result && session.result.campaigns && session.result.campaigns.length)
  }

  T.campaign = function (name) {
    return session.result
      ? (session.result.campaigns.filter((c) => c.slugcat === name)[0] || null)
      : null
  }

  T.summary = function () {
    return session.result ? session.result.completionSummary : null
  }

  T.tab = function () {
    return session.tab
  }

  T.tabKeys = function () {
    return ['overview', 'regions', 'stats', 'other']
  }

  T.karma = function (name) {
    const c = T.campaign(name)
    return c ? { karma: c.karma, cap: c.karmaCap, raw: c.karmaRaw, capRaw: c.karmaCapRaw } : null
  }

  T.score = function (name) {
    const c = T.campaign(name)
    if (!c) return null
    const s = session.scorebook.calcScore(c)
    s.groups = session.scorebook.killGroups(c.kills).length
    s.karma = c.karma
    s.karmaCap = c.karmaCap
    return s
  }

  T.markdown = function () {
    if (!session.result) return ''
    return buildMarkdown({
      result: session.result,
      campaign: camp(),
      file: session.file,
      namebook: session.namebook,
      scorebook: session.scorebook,
      fmtBytes: (n) => {
        if (n == null) return '—'
        if (n < 1024) return n + ' B'
        if (n < 1048576) return (n / 1024).toFixed(1) + ' KiB'
        return (n / 1048576).toFixed(2) + ' MiB'
      }
    })
  }

  /* ---------------- 口径与房间集 ---------------- */

  /* 钉死采集上下文：选中战役与严格口径。不钉的话两次采集会差几间房
     （变体区的房间集随战役变化）。只改内存，不写配置。 */
  T.baselinePin = function (slugcat) {
    const list = (session.result && session.result.campaigns) || []
    let pick = null
    if (slugcat) pick = list.filter((c) => c.slugcat === slugcat)[0] || null
    if (!pick && list.length) pick = list[0]
    if (!pick) return null
    session.selected = pick.slugcat
    session.roomStrict = true
    session.recompute()
    return { slugcat: pick.slugcat, campaigns: list.length, strict: session.roomStrict }
  }

  T.setStrict = function (on) {
    session.roomStrict = !!on
    session.recompute()
    return true
  }

  T.roomSets = function (code, slugcat, withDetail) {
    const rd = regionData(code)
    if (!rd) return { missing: true }
    /* strict / 手工排除都要跟着当前开关走。少了它们，脚本在「宽松」下读到的
       仍是严格口径的结果（SE 78 间会读成 77），看起来像分母算错。 */
    const sets = regionRoomSets(rd, slugcat || (camp() || {}).slugcat, {
      strict: session.roomStrict !== false,
      excludedMap: session.excludedMap
    })
    if (!sets) return { missing: true }
    const out = {
      total: sets.total,
      denom: (sets.denom == null ? sets.total : sets.denom),
      structural: sets.structural || {},
      roleDrop: sets.roleDropped || 0,
      manualDrop: sets.manualDropped || 0,
      condDrop: sets.conditionalDropped || 0,
      strict: session.roomStrict !== false,
      conditionalLinkRewrites: sets.conditionalLinkRewrites || 0,
      names: Object.keys(sets.names)
    }
    if (withDetail) {
      out.shelters = Object.keys(sets.shelters || {})
      out.gates = Object.keys(sets.gates || {})
      out.nbr = sets.nbr || {}
    }
    return out
  }

  T.region = function (code, slugcat) {
    const c = T.campaign(slugcat)
    if (!c) return { missing: true }
    const r = (c.regions || []).filter(
      (x) => String(x.name).toUpperCase() === String(code).toUpperCase())[0]
    if (!r) return { missing: true }
    const cp = r.completion || {}
    return {
      pct: cp.pct == null ? null : Math.round(cp.pct * 10) / 10,
      total: cp.total, visited: cp.visited,
      variant: cp.variant || null, condDrop: cp.conditionalDropped || 0,
      roleDrop: cp.roleDropped || 0, manualDrop: cp.manualDropped || 0,
      structDrop: cp.structuralDropped || 0,
      structural: (cp.structuralRooms || []).slice(0, 40),
      strict: session.roomStrict !== false,
      unknown: cp.unknown || 0, layers: cp.layerNames || [],
      unvisited: (cp.unvisited || []).slice(0, 40)
    }
  }

  /* 手动排除一间房（会重算分母）。config.ui.roomExcluded[角色][区域] = [房间] */
  T.exclude = function (code, room, on) {
    const cfg = config
    const table = JSON.parse(JSON.stringify(cfg.getUi('roomExcluded', {}) || {}))
    const cat = canonSlugcat((camp() || {}).slugcat).toUpperCase()
    const key = String(code || '').toUpperCase()
    const name = String(room || '').toUpperCase()
    const bucket = table[cat] || (table[cat] = {})
    const list = bucket[key] || (bucket[key] = [])
    const at = list.indexOf(name)
    if (on !== false) {
      if (at < 0) list.push(name)
    } else if (at >= 0) {
      list.splice(at, 1)
    }
    if (!bucket[key].length) delete bucket[key]
    cfg.patchUi({ roomExcluded: table })
    session.recompute()
    return true
  }

  /* 某间房是否被「手动排除」。只读，不改配置。 */
  T.isExcluded = function (code, room) {
    const table = config.getUi('roomExcluded', {}) || {}
    const cat = canonSlugcat((camp() || {}).slugcat).toUpperCase()
    const list = ((table[cat] || {})[String(code || '').toUpperCase()]) || []
    return list.indexOf(String(room || '').toUpperCase()) >= 0
  }

  /* A-03 闭包：直接给回归脚本调。
     visited 传 null → 用存档里该区域的 roomList；传数组 → 用给的（造边界用例）。
     第 4 个参数（可选）= 「这一局去过的区域码」{PA:1}，用 arguments 取而不是写进形参：
     契约记的是形参个数（3），加一个就变成"契约回归"。 */
  T.reach = function (code, slugcat, visited) {
    const rd = regionData(code)
    if (!rd) return null
    const sets = regionRoomSets(rd, slugcat)
    if (!sets || !sets.total) return null
    let seeds = visited
    if (seeds == null) {
      seeds = []
      const c = T.campaign(slugcat)
      ;((c && c.regions) || []).forEach((r) => {
        if (String(r.name).toUpperCase() === String(code).toUpperCase()) seeds = r.roomList || []
      })
    }
    const crossRegions = arguments.length > 3 ? arguments[3] : null
    const res = reachClosure(regionGraph(sets), seeds, crossRegions, code)
    res.code = code
    res.slugcat = slugcat
    return res
  }

  /* ---------------- 基线数值 ---------------- */

  /* 一次性把所有战役 × 所有区域的数值掏出来。
     不逐个调 campaign()/score()：24 个战役要跨进程往返 24 次，
     既慢又容易和重绘抢跑；一次序列化回来拿到的必然是同一帧。 */
  T.baselineNumbers = function () {
    const res = session.result
    if (!res) return null
    return (res.campaigns || []).map((c) => {
      const s = session.scorebook.calcScore(c)
      return {
        slugcat: c.slugcat,
        score: {
          total: s.total, base: s.base, food: s.food, survives: s.survives,
          deaths: s.deaths, quits: s.quits, minutes: s.minutes,
          killScore: s.killScore, unknownCount: s.unknownCount
        },
        regions: (c.regions || []).map((r) => {
          const m = r.completion || {}
          return {
            code: r.name,
            total: m.total, visited: m.visited, unknown: m.unknown,
            /* 百分比留 3 位：整位会在"改了 0.4%"这种真实变动上装瞎 */
            pct: m.pct == null ? null : Math.round(m.pct * 1000) / 1000,
            shelters: m.sheltersTotal, sheltersVisited: m.sheltersVisited,
            gates: m.gatesTotal, gatesVisited: m.gatesVisited,
            cond: m.conditionalDropped == null ? 0 : m.conditionalDropped,
            role: m.roleDropped == null ? 0 : m.roleDropped,
            manual: m.manualDropped == null ? 0 : m.manualDropped,
            struct: m.structuralDropped == null ? 0 : m.structuralDropped,
            source: m.source, variant: m.variant || null
          }
        })
      }
    })
  }

  /* ---------------- 区域页 ---------------- */

  T.overview = function () {
    const camp0 = camp()
    if (!camp0) return null
    return buildRegionOverview({
      campaign: camp0,
      regions: session.regions,
      regionPick: session.regionPick,
      roomSets: (rd, slugcat) => regionRoomSets(rd, slugcat),
      zhOf: (code) => {
        const rd = regionData(code)
        return (rd && (rd.nameZh || rd.zh)) || ''
      }
    }).stats
  }

  T.pick = function () {
    return session.regionPick || {}
  }

  T.resetPick = function () {
    session.setRegionPick([])
    return true
  }

  T.accessNotes = function () {
    return (session.regionAccess && session.regionAccess.regions) || {}
  }

  T.regionLabelOf = function (code) {
    return session.namebook.regionLabel(code)
  }

  /* 找一个"有数据、但内置对照表里没有"的区域码：译名回归要拿它造用例。 */
  T.modRegionCode = function () {
    const list = session.regionList || []
    for (let i = 0; i < list.length; i++) {
      const c = String(list[i].code || '')
      if (c && !BASE_ZH.regions[c]) return c
    }
    return ''
  }

  /* 击杀扇区数：Donut 组件每次渲染会写回 sliceCount。
     旧实现是全局 `lastSlices`，这里换成模块级共享值，语义一样。 */
  T.sliceCount = function () {
    return slices
  }

  /* ---------------- 地图（P3） ---------------- */

  /* 只负责"打开"，不等异步（旧实现也是同步开、脚本自己轮询 `.rm`）。
     返回 true 而不是 Promise：pywebview 的 evaluate_js 拿到 Promise 会序列化成 null。 */
  T.map = function (code) {
    useMap().open(String(code || '').toUpperCase())
    return true
  }

  /* 模组浮层：回归专用，把后端清单直接灌进去（不点按钮，免得弹资源管理器） */
  T.modFill = function (list) {
    if (window.__rwMapCtx) window.__rwMapCtx.modFill(list)
    return true
  }

  T.modRows = function () {
    return window.__rwMapCtx ? window.__rwMapCtx.modRows() : []
  }

  /* 导出 SVG（当前画布，整图视口）—— 只取文本，不落盘 */
  T.exportSvg = function () {
    return window.__rwMapCtx ? window.__rwMapCtx.exportSvg() : ''
  }

  /* 导出 PNG。`sample=true` 时只光栅化、**不弹另存为**，结果写到
     `window.__rwExportPng` 供脚本轮询（含 480 px 小样，用来证明不是白图）。 */
  T.exportPng = function (scale, sample) {
    window.__rwExportPng = { pending: true }
    if (!window.__rwMapCtx) {
      window.__rwExportPng = { pending: false, ok: false, error: 'no_map' }
      return false
    }
    window.__rwMapCtx.exportPng(scale, {
      sample: !!sample,
      done: (info) => {
        window.__rwExportPng = {
          pending: false,
          ok: !!info.ok,
          w: info.w,
          h: info.h,
          bytes: info.bytes,
          sample: info.sample,
          error: info.error
        }
      }
    })
    return true
  }

  /* 地图的读/写入口（旧 `__rwTest.geoState` / `geoSet` / `geoAnno` / `geoPanel`）。
     注意 `geoState` 的字段名必须与旧实现一致：脚本按 `links` / `inner` / `annos`
     这些键直接比对，改名字会让对拍静默变成"两边都是 undefined"。 */
  T.geoState = function () {
    return window.__rwMapCtx ? window.__rwMapCtx.geoState() : { open: false }
  }

  T.geoSet = function (key, value) {
    if (window.__rwMapCtx) window.__rwMapCtx.setCurve(key, value)
    return true
  }

  T.geoAnno = function (key, on) {
    if (window.__rwMapCtx) window.__rwMapCtx.setAnno(key, on)
    return true
  }

  /* ---------------- 区域地图人工编辑（P2） ----------------
     这几条只驱动**数据路径**（选中 / 移动 / 显隐 / 撤销 / 保存 / 退出），
     不模拟鼠标。鼠标手感（右键平移、6px 吸附阈值、拖动预览）由 `MapEditor` 的
     事件层负责，靠人眼验收 —— 用合成 MouseEvent 测吸附，测到的是"事件派发对不对"，
     不是"吸得准不准"，收益很低。 */
  const editStore = () => useEditMap()

  T.editOpen = function () {
    return editStore().open()
  }

  T.editState = function () {
    const e = editStore()
    const nodes = e.nodes || []
    return {
      active: !!e.active,
      code: e.code,
      role: e.role,
      grid: Number(e.grid) || 0,
      scale: Number(e.scale) || 0,
      rooms: nodes.length,
      edited: Object.keys(e.userRooms || {}).length,
      hidden: (e.hiddenList || []).length,
      overlaps: Number(e.overlaps) || 0,
      selected: e.selected || '',
      selection: (e.selection || []).slice(),
      selCount: (e.selection || []).length,
      tool: e.tool || '',
      marquee: document.querySelectorAll('#geo-edit-stage .ed-marquee').length,
      /* 框选后保留的可拖动区域（SVG 坐标）；null = 没举手 */
      arm: (function () {
        const r = document.querySelector('#geo-edit-stage .ed-arm')
        if (!r || r.getAttribute('display') === 'none') return null
        return {
          x: Number(r.getAttribute('x')), y: Number(r.getAttribute('y')),
          w: Number(r.getAttribute('width')), h: Number(r.getAttribute('height'))
        }
      })(),
      commits: Number(e.commits) || 0,
      dirty: !!e.dirty,
      layers: e.layers || {},
      error: e.error || '',
      /* DOM 侧：图上真的有这么多 `<g class="rm">`，以及它们的标记 */
      els: document.querySelectorAll('#geo-edit-stage .rm[data-room]').length,
      elsHidden: document.querySelectorAll('#geo-edit-stage .rm.is-hidden').length,
      elsEdited: document.querySelectorAll('#geo-edit-stage .rm.is-edited').length,
      elsSel: document.querySelectorAll('#geo-edit-stage .rm.is-sel').length,
      /* P3：有子区域数据的房间数 + 子区域名（「+ 地名」能不能用看它）。
         用 `subs` 而不是让脚本去点按钮试：脚本要能先判断"这个区有没有地名可加"。 */
      subs: (function () {
        const seen = {}
        nodes.forEach((n) => { if (n.sub) seen[n.sub] = 1 })
        return Object.keys(seen).sort()
      })(),
      elsItems: document.querySelectorAll('#geo-edit-stage g.it[data-item]').length
    }
  }

  /* 直接按布局单位落位（跳过鼠标）。吸附由界面负责，这里传的是吸附后的值。 */
  T.editMove = function (name, x, y) {
    return editStore().moveRoom(name, Number(x), Number(y))
  }

  T.editSelect = function (name) {
    editStore().setSelected(name)
    return editStore().selected
  }

  /* ---- B2：工具 / 多选 / 批量 ---- */

  T.editTool = function (id) {
    const el = document.querySelector('#ed-tools .ed-tool[data-tool="' + String(id) + '"]')
    if (!el) return ''
    el.click()
    const on = document.querySelector('#ed-tools .ed-tool.on')
    return on ? on.getAttribute('data-tool') : ''
  }

  /* 按房号列表设选区（mode：'' 替换 / 'add' / 'sub'） */
  T.editSelectMany = function (list, mode) {
    const e = editStore()
    e.selectMany(Array.isArray(list) ? list : [], String(mode || ''))
    return (e.selection || []).slice()
  }

  /* 选区几何（布局单位）：包围盒 —— 脚本用它检查"组内相对位置不变" */
  T.editSelBox = function () {
    const e = editStore()
    const list = (e.selection || []).map((nm) => e.nodeMap[nm]).filter(Boolean)
    if (!list.length) return null
    let x0 = Infinity
    let y0 = Infinity
    let x1 = -Infinity
    let y1 = -Infinity
    list.forEach((n) => {
      x0 = Math.min(x0, n.x)
      y0 = Math.min(y0, n.y)
      x1 = Math.max(x1, n.x + n.w)
      y1 = Math.max(y1, n.y + n.h)
    })
    return { x: x0, y: y0, w: x1 - x0, h: y1 - y0, n: list.length }
  }

  T.editBatchHidden = function (on) {
    return editStore().setHiddenMany(editStore().selection, !!on)
  }

  T.editAlign = function (kind) {
    return editStore().alignSelection(String(kind || ''))
  }

  T.editDistribute = function (axis) {
    return editStore().distributeSelection(String(axis || 'h'))
  }

  /* ---- P3：文本框 / 子区域地名 ----
   *
   * 这些钩子只驱动**数据路径**（add / update / move / remove），鼠标手感
   * （点中、拖动、双击改字）由 `check_edit_p2.py` 用真实事件打 —— 从钩子走捷径
   * 的话，"点不中文字"这类问题永远测不出来。
   */

  T.editItems = function () {
    const e = editStore()
    return {
      n: (e.items || []).length,
      sel: e.selectedItem || '',
      warn: (e.itemWarn || []).slice(),
      hidden: e.itemsHidden,
      bundled: (e.bundledItems || []).slice(),
      list: (e.items || []).map((it) => ({
        id: it.id, kind: it.kind, text: it.text, sub: it.sub || '',
        anchor: it.anchor || '', side: it.side || '',
        dx: ('dx' in it) ? it.dx : null, dy: ('dy' in it) ? it.dy : null,
        size: ('size' in it) ? it.size : null, font: it.font || '',
        show: it.show !== false
      }))
    }
  }

  T.editItemAdd = function (rec) {
    return editStore().addItem(rec || {})
  }

  T.editItemUpdate = function (id, patch) {
    return editStore().updateItem(String(id), patch || {})
  }

  T.editItemMove = function (id, dx, dy) {
    return editStore().moveItem(String(id), dx, dy)
  }

  T.editItemAuto = function (id) {
    return editStore().autoItem(String(id))
  }

  T.editItemDel = function (id) {
    return editStore().removeItem(String(id))
  }

  T.editItemSelect = function (id) {
    return editStore().selectItem(String(id || ''))
  }

  /* 文字在画布上的**屏幕矩形**（脚本用它做"跟着锚房间走"的断言）。
     读 DOM 而不是读 store：这里要验的正是"渲染出来的位置"。 */
  T.editItemBox = function (id) {
    const g = document.querySelector('#geo-edit-stage g.it[data-item="' + String(id) + '"]')
    if (!g) return null
    const r = (g.querySelector('.it-hit') || g).getBoundingClientRect()
    return { l: r.left, t: r.top, w: r.width, h: r.height }
  }

  /* 「颜色和连线」抽屉的开合（B3）。脚本别去点 DOM：抽屉是 `v-show`，
     读 class 才知道真状态；点一次再读可能早了一帧。 */
  T.editColors = function (on) {
    const box = document.getElementById('ed-colors')
    if (!box) return false
    const want = on === undefined ? true : !!on
    const btn = box.querySelector('#ed-colors-toggle')
    if (box.classList.contains('open') !== want && btn) btn.click()
    return box.classList.contains('open')
  }

  /* 单间几何（布局单位）。脚本靠它算"拖动后的应有像素位移"：
     DOM 里的 `rect.hit.x` 是 `pad + (x - x0) * scale`，带一个整体偏移，
     只比较**差值**才不受偏移影响 —— 所以必须知道 x 的布局值。 */
  T.editNode = function (name) {
    const n = editStore().nodeMap[String(name || '').toUpperCase()]
    return n ? { name: n.name, x: n.x, y: n.y, w: n.w, h: n.h } : null
  }

  T.editToggle = function (name) {
    return editStore().toggleHidden(name)
  }

  /* ---- P5：人工重标可达 ----
   * `on` 不给 = 翻转（与界面按钮同一条路）；给了 = 明确设成可达 / 不可达。
   * 返回「设完之后本机用户层里有没有这间」——脚本据此判断"这一次真的写进去了"。 */
  T.editReach = function (name, on) {
    const e = editStore()
    const nm = String(name || '').toUpperCase()
    if (on === undefined || on === null) return e.toggleReach(nm)
    const want = !!on
    if (want === !!e.reachSet[nm]) return true
    return e.toggleReach(nm)
  }

  /* 可达标记的全景读数。`merged` 是画布口径（随包 ∪ 本机），`user` 是本机用户层 ——
     回归要分别验"显示出来了"和"增量只写了本机这一条"。 */
  T.editReachState = function () {
    const e = editStore()
    return {
      n: (e.reachList || []).length,
      merged: (e.reachList || []).slice(),
      user: (e.userReach || []).slice(),
      bundled: (e.bundledReach || []).slice(),
      els: document.querySelectorAll('#ed-list .ed-rm-reach.on').length
    }
  }

  /* 普通地图页的人工可达读数（P5）：`list` 是拿出来当隐藏集依据的那份房号表，
     `els` 是画布上带 `.reach` 的 `<g>` 数，`legend` 是图例那一栏的文本。 */
  T.mapReach = function () {
    const m = useMap()
    const lg = document.getElementById('map-reach-legend')
    return {
      code: m.code,
      role: m.slugcat || '',
      list: (m.reach || []).slice(),
      n: (m.model && m.model.nReach) || 0,
      els: document.querySelectorAll('#geo-stage .rm.reach').length,
      legend: lg ? (lg.textContent || '').trim() : '',
      legendShown: !!(lg && !lg.hidden),
      stat: (m.stat && (m.stat.tails || []).join(' · ')) || ''
    }
  }

  T.editResetRoom = function (name) {
    return editStore().resetRoom(name)
  }

  T.editUndo = function () {
    return editStore().undoStep()
  }

  T.editRedo = function () {
    return editStore().redoStep()
  }

  T.editSave = function () {
    return editStore().save()
  }

  /* 退出编辑器。`mode`：
   *   · `'save'` / `'discard'` —— 直接执行（脚本用），不弹窗；
   *   · 不给 —— 走真实流程（有改动时弹"保存 / 不保存 / 继续编辑"），返回 false，
   *     脚本自己去找 `#confbox` 的按钮 —— 这样"退出会问"这件事本身也被测到。
   */
  T.editExit = function (mode) {
    const e = editStore()
    const m = String(mode || '')
    if (m === 'save') { e._saveAndExit(); return true }
    if (m === 'discard') { e._discardAndExit(); return true }
    return e.exit()
  }

  /* ---- P6：导出 / 导入 ----
   * 三个钩子都走**真实的 store 动作**，只是把"系统文件对话框"换成一个显式路径
   * （`target` / `path`）。对话框没法在回归里点，但别的每一步都是产品代码：
   * 导出 → 冲突分类 → 应用 → 重新 load/render。 */

  /* 导出：`kind` = 'json'（单区）/ 'zip'（整包）；`target` 给了就不弹对话框。 */
  T.editExport = function (kind, target) {
    return editStore().exportAs(String(kind || 'json'), String(target || ''))
  }

  /* 打开导入预览（不写盘）。`path` 给了就跳过对话框。 */
  T.editImportOpen = function (path) {
    return editStore().openImport(String(path || ''))
  }

  /* 预览弹窗的读数：**DOM 上的数字**（不是 store 里的字段），
     这样"四类冲突到底有没有画出来"也被测到。 */
  T.editImportStats = function () {
    const e = editStore()
    const imp = e.imp || {}
    const box = document.getElementById('ed-imp')
    const active = (imp.regions || []).filter((r) => r.code === imp.active)[0] || {}
    const num = (id) => {
      const n = document.getElementById(id)
      if (!n) return -1
      const m = (n.textContent || '').match(/\d+/)
      return m ? Number(m[0]) : -1
    }
    return {
      open: !!box,
      name: imp.name || '',
      kind: imp.kind || '',
      active: imp.active || '',
      codes: (imp.regions || []).map((r) => r.code),
      picked: Object.keys(imp.picked || {}).filter((c) => imp.picked[c]),
      counts: active.counts || {},
      ui: {
        new: num('imp-new'), override: num('imp-override'),
        orphan: num('imp-orphan'), bad: num('imp-bad')
      },
      rows: document.querySelectorAll('#imp-rows .imp-row').length,
      drift: !!document.getElementById('imp-drift'),
      warnDraft: !!document.getElementById('imp-draft'),
      apply: !!document.getElementById('imp-apply'),
      skipOrphans: !!e.impSkipOrphans
    }
  }

  /* 应用。`opts` 可带 `{skipOrphans:false}`（验"孤儿也能硬导进来"）。 */
  T.editImportApply = function (opts) {
    const e = editStore()
    if (opts && typeof opts === 'object' && 'skipOrphans' in opts) {
      e.impSkipOrphans = !!opts.skipOrphans
    }
    return e.applyImport()
  }

  T.editImportClose = function () {
    editStore().closeImport()
    return !editStore().imp
  }

  /* 有没有草稿（磁盘上的 `<CODE>.draft.json`）+ 正式层是否被动过。
     判断"编辑期间不碰正式文件"就靠这两个。 */
  T.editDraft = function () {
    const e = editStore()
    return { hasDraft: !!e.hasDraft, dirty: !!e.dirty, active: !!e.active }
  }

  /* 布局单位 → SVG 像素的换算是否自洽：抽两间房，比较"节点宽度 × scale"与 DOM 里
     `<rect class="hit">` 的宽度。编辑器全靠这个系数把鼠标位移换算回布局单位，
     一旦 `build_svg` 的 pad/scale 公式改了而这里没跟着改，拖动会整体偏移。 */
  T.editScaleProbe = function () {
    const e = editStore()
    const out = { ok: false, scale: Number(e.scale) || 0, rows: [] }
    if (!out.scale) return out
    const names = (e.nodes || []).slice(0, 4)
    names.forEach((n) => {
      const g = document.querySelector('#geo-edit-stage .rm[data-room="' + n.name + '"]')
      const r = g && g.querySelector('rect.hit')
      if (!r) return
      const w = Number(r.getAttribute('width'))
      const h = Number(r.getAttribute('height'))
      out.rows.push({
        name: n.name,
        dw: Math.abs(w - n.w * out.scale),
        dh: Math.abs(h - n.h * out.scale)
      })
    })
    out.ok = out.rows.length > 0 && out.rows.every((x) => x.dw < 0.6 && x.dh < 0.6)
    return out
  }

  T.modPanel = function (on) {
    if (window.__rwMapCtx) window.__rwMapCtx.modPanel(on)
    return true
  }

  T.geoPanel = function (on) {
    if (window.__rwMapCtx) window.__rwMapCtx.panel(on)
    return true
  }

  /* 打开地图并可带一套连线参数（`geo(code, tune)`），给调参脚本用 */
  T.geo = function (code, tune) {
    const m = useMap()
    m.curveOverride = tune || null
    m.open(String(code || '').toUpperCase())
    return true
  }

  /* ---------------- 房间卡（P4） ---------------- */

  const room = useRoom()
  const q = (sel) => document.querySelector(sel)
  const qa = (sel) => document.querySelectorAll(sel).length

  /* 打开房间卡。形参必须正好 2 个：契约记的是 fn.length（旧实现也是 2）。
     layer_id 用 arguments 取，和第 4 个参数的旧约定一致。 */
  T.openRoom = function (code, name) {
    room.open(String(code || '').toUpperCase(), name, arguments.length > 2 ? arguments[2] : null)
    return true
  }

  /* 房间卡的读数。字段名与旧实现逐字一致 —— 脚本按 `beamV` / `exitLinks`
     这些键直接比对，改名字会让对拍静默变成"两边都是 undefined"。 */
  T.roomCard = function () {
    const st = room
    const open = !!st.isOpen
    const info = { open, code: st.code, room: st.room, bound: true }
    if (st.data) {
      info.w = st.data.w
      info.h = st.data.h
      info.cells = st.data.cells.length
      info.air = st.data.cells.split('0').length - 1
      info.border = st.data.border
      info.cameras = st.data.cameras
      info.scale = Math.round(st.view.scale / st.view.fit * 100)
      info.tx = Math.round(st.view.tx)
      info.ty = Math.round(st.view.ty)
      info.solidRuns = st.runs ? st.runs.solid.length : 0
      info.objects = (st.data.objects || []).length
      info.beamV = st.marks ? st.marks.v.length : 0
      info.beamH = st.marks ? st.marks.h.length : 0
      info.ports = st.marks ? st.marks.ports.length : 0
      info.pipeDots = st.marks ? st.marks.dots.length : 0
      info.marks = st.marks ? st.marks.marks.length : 0
      info.markKinds = {}
      if (st.marks) {
        st.marks.marks.forEach((m) => {
          info.markKinds[m[2]] = (info.markKinds[m[2]] || 0) + 1
        })
      }
      info.climb = st.marks ? st.marks.climb.length : 0
      info.climbShown = st.show.climb
      info.marksShown = st.show
      info.portDirs = st.marks ? st.marks.ports.slice(0, 12) : []
    }
    info.sub = (q('#rm-sub') || {}).textContent || ''
    info.title = (q('#rm-title') || {}).textContent || ''
    info.order = st.order.length
    info.index = st.index
    info.pos = (q('#rm-pos') || {}).textContent || ''
    info.prevOff = q('#rm-prev') ? q('#rm-prev').disabled : null
    info.nextOff = q('#rm-next') ? q('#rm-next').disabled : null
    info.nextRoom = st.order[st.index + 1] || ''
    info.prevRoom = st.order[st.index - 1] || ''
    const cv = q('#rm-canvas')
    info.canvas = cv ? [cv.width, cv.height] : [0, 0]
    /* 全屏状态与右栏读数（两栏布局与清单） */
    const cardEl = q('#room-modal .room-card')
    const sideEl = q('#rm-side')
    const bodyEl = q('#rm-body')
    info.full = !!(cardEl && cardEl.classList.contains('full'))
    info.sideShown = !!(sideEl && window.getComputedStyle(sideEl).display !== 'none')
    info.exits = qa('#rm-exits .rm-exit-row')
    info.exitsCounted = st.side.rows || 0
    info.exitsLayer = st.side.layer || null
    info.exitTruncated = !!st.side.truncated
    info.exitsEmpty = qa('#rm-exits .rm-side-empty')
    info.exitsUnknown = qa('#rm-exits .rm-exit-row.is-none')
    /* 悬停高亮的读数：断言「行 i → 格子 i」和徽章真的画出来了 */
    info.hoverExit = st.hover
    info.exitNoCell = st.side.noCell || 0
    info.exitLinks = st.links.map((l) => (l.ok ? 1 : 0))
    info.hoverRowMark = qa('#rm-exits .rm-exit-row.is-mark')
    info.hoverCell = (st.hover >= 0 && st.links[st.hover])
      ? [st.links[st.hover].x, st.links[st.hover].y, st.links[st.hover].ok ? 1 : 0]
      : null
    info.exitNote = (q('#rm-exit-note') || {}).textContent || ''
    info.sideW = sideEl ? sideEl.clientWidth : 0
    info.stageH = q('#rm-stage') ? q('#rm-stage').clientHeight : 0
    info.bodyOverflow = bodyEl ? bodyEl.scrollWidth - bodyEl.clientWidth : 0
    info.cardW = cardEl ? cardEl.clientWidth : 0
    info.cardH = cardEl ? cardEl.clientHeight : 0
    info.viewW = window.innerWidth || 0
    info.viewH = window.innerHeight || 0
    /* 实机视图：开关状态与位图读数 */
    info.style = st.style
    info.styleShown = !!(q('#rm-style') && !q('#rm-style').hidden)
    info.live = st.live
      ? {
          ok: !!st.live.ok, w: st.live.w || 0, h: st.live.h || 0,
          px: st.live.px || 0, ms: st.live.ms || 0, src: st.live.src || '',
          cached: !!st.live.cached
        }
      : null
    info.liveFlag = (q('#rm-live-flag') || {}).textContent || ''
    /* B 档：高密度裁块 */
    info.hi = st.hi
      ? { px: st.hi.px, tx: st.hi.tx, ty: st.hi.ty, tw: st.hi.tw, th: st.hi.th }
      : null
    info.liveFlagOn = !!(q('#rm-live-flag') && q('#rm-live-flag').classList.contains('on'))
    info.liveCached = roomLiveCount()
    info.liveBytes = roomLiveBytes()
    info.prefetchPending = roomPrefetchPending()
    return info
  }

  /* 实机视图有没有盖住出口十字：读每个出口格中心的像素回来自己比色。 */
  T.roomMarkPixels = function () {
    const cv = q('#rm-canvas')
    const st = room
    if (!cv || !st.data || !st.marks) return { ready: false }
    const ctx = cv.getContext('2d')
    const dpr = st.view.dpr
    const s = st.view.scale
    const stage = q('#rm-stage')
    const hex = (window.getComputedStyle(stage).getPropertyValue('--rm-exit') || '').trim() || '#3ae03a'
    const want = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)]
    const out = []
    st.marks.marks.forEach((m) => {
      if (m[2] !== 'exit') return
      const cx = (st.view.tx + (m[0] + 0.5) * s) * dpr
      const cy = (st.view.ty + (m[1] + 0.5) * s) * dpr
      if (cx < 1 || cy < 1 || cx >= cv.width - 1 || cy >= cv.height - 1) {
        out.push({ cell: [m[0], m[1]], off: true, match: false })
        return
      }
      const d = ctx.getImageData(Math.floor(cx), Math.floor(cy), 1, 1).data
      out.push({
        cell: [m[0], m[1]],
        rgb: [d[0], d[1], d[2]],
        match: Math.abs(d[0] - want[0]) < 16 && Math.abs(d[1] - want[1]) < 16 &&
               Math.abs(d[2] - want[2]) < 16
      })
    })
    return { ready: true, expect: want, marks: out, onScreen: out.filter((o) => !o.off).length }
  }

  /* 在房间矩形里均匀取 n×n 个点的 RGB。同一视图下取两次（矢量 / 实机）再比对，
     是「位图真的贴上去了」最直接的证据。 */
  T.roomPixels = function (n) {
    const cv = q('#rm-canvas')
    const st = room
    if (!cv || !st.data) return null
    const ctx = cv.getContext('2d')
    const dpr = st.view.dpr
    const s = st.view.scale
    n = n || 8
    const out = []
    for (let iy = 0; iy < n; iy++) {
      for (let ix = 0; ix < n; ix++) {
        const tx = (ix + 0.5) / n * st.data.w
        const ty = (iy + 0.5) / n * st.data.h
        const px = Math.round((st.view.tx + tx * s) * dpr)
        const py = Math.round((st.view.ty + ty * s) * dpr)
        if (px < 0 || py < 0 || px >= cv.width || py >= cv.height) { out.push(null); continue }
        const d = ctx.getImageData(px, py, 1, 1).data
        out.push([d[0], d[1], d[2]])
      }
    }
    return out
  }

  /* 直接切画法（回归用；界面上的按钮走同一条 setStyle） */
  T.setRoomStyle = function (s) {
    room.setStyle(s)
    return room.style
  }

  /* 立刻结束淡入并重绘。淡入靠 requestAnimationFrame 推进，窗口在后台时 Chromium
     会节流它 —— 采样像素前必须先把 alpha 拉到 1。 */
  T.revealLive = function () {
    return room.reveal()
  }

  /* 清空 L1 内存缓存（逼下一次请求走磁盘，验证 L2 的 SLO） */
  T.clearLiveCache = function () {
    return roomCacheClearL1()
  }

  /* 区域数据弹窗里的「房间渲染缓存」一行。弹窗属于 P5，这里先给稳定的空结构，
     让脚本能读到 `hasButton:false` 而不是 undefined。 */
  T.cacheBar = function () {
    const el = document.getElementById('m-room-cache')
    const btn = document.getElementById('m-room-clear')
    return {
      text: el ? el.textContent : '',
      hasButton: !!btn,
      disabled: !!(btn && btn.disabled)
    }
  }

  /* 放大到 fit 的 mult 倍（回归用：触发 B 档裁块） */
  T.zoomRoom = function (mult) {
    if (!room.data) return false
    return room.zoomTo(mult || 2)
  }

  /* 悬停徽章：在出口格中心偏一点（避开数字笔画）取像素，确认强调色真的画出来了 */
  T.roomBadgePixel = function () {
    const st = room
    if (!st.data || st.hover < 0) return { ready: false }
    const link = st.links[st.hover]
    if (!link || !link.ok) return { ready: false, noCell: true }
    const cv = q('#rm-canvas')
    const ctx = cv.getContext('2d')
    const s = st.view.scale
    const dpr = st.view.dpr
    const cx = st.view.tx + (link.x + 0.5) * s
    const cy = st.view.ty + (link.y + 0.5) * s
    if (cx < 2 || cy < 2 || cx >= st.view.cw - 2 || cy >= st.view.ch - 2) {
      return { ready: false, off: true }
    }
    const R = badgeRadius(s)
    const px = Math.floor((cx + R * 0.7) * dpr)
    const py = Math.floor(cy * dpr)
    const d = ctx.getImageData(px, py, 1, 1).data
    const hex = (window.getComputedStyle(q('#rm-stage')).getPropertyValue('--accent') || '').trim()
    const want = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)]
    return {
      ready: true, cell: [link.x, link.y], radius: Math.round(R),
      match: Math.abs(d[0] - want[0]) < 12 && Math.abs(d[1] - want[1]) < 12 && Math.abs(d[2] - want[2]) < 12,
      actual: [d[0], d[1], d[2]], expect: want
    }
  }

  /* 随机抽 n 个格子，比对画布像素颜色与 cells 的期望值（空气 / 非空气） */
  T.roomSample = function (n) {
    const st = room
    if (!st.data || !st.runs) return { ready: false }
    const cv = q('#rm-canvas')
    const ctx = cv.getContext('2d')
    const w = st.data.w
    const cells = st.data.cells
    const s = st.view.scale
    const dpr = st.view.dpr
    const cs = window.getComputedStyle(q('#rm-stage'))
    const rgb = (v) => {
      v = (v || '').trim()
      if (v.charAt(0) !== '#' || v.length < 7) return null
      return [parseInt(v.substr(1, 2), 16), parseInt(v.substr(3, 2), 16), parseInt(v.substr(5, 2), 16)]
    }
    const air = rgb(cs.getPropertyValue('--rm-air'))
    if (!air) return { ready: false }
    /* 背景结构的格子底色被换过，且可能是管道 / 十字所在的格子，采样时跳过 */
    const skip = {}
    if (st.marks) {
      /* 每行都以 `(` 开头 —— 前面必须留分号，否则 ASI 会把下一行解析成
         对上一行返回值的调用（minify 后表现为 "forEach(...) is not a function"）。 */
      ;(st.marks.climb || []).forEach((p) => { skip[p[0] + ',' + p[1]] = 1 })
      ;(st.marks.dots || []).forEach((p) => { skip[p[0] + ',' + p[1]] = 1 })
      ;(st.marks.ports || []).forEach((p) => { skip[p[0] + ',' + p[1]] = 1 })
      ;(st.marks.marks || []).forEach((m) => { skip[m[0] + ',' + m[1]] = 1 })
    }
    let total = 0
    let hit = 0
    for (let i = 0; i < n; i++) {
      const idx = Math.floor(Math.random() * cells.length)
      const x = idx % w
      const y = Math.floor(idx / w)
      if (skip[x + ',' + y]) continue
      const px = st.view.tx + (x + 0.5) * s
      const py = st.view.ty + (y + 0.5) * s
      if (px < 1 || py < 1 || px >= st.view.cw - 1 || py >= st.view.ch - 1) continue
      const d = ctx.getImageData(Math.floor(px * dpr), Math.floor(py * dpr), 1, 1).data
      const isAir = d[0] === air[0] && d[1] === air[1] && d[2] === air[2]
      total++
      if (isAir === (cells.charAt(idx) === '0')) hit++
    }
    return { ready: true, total, hit, ratio: total ? hit / total : 0 }
  }

  /* 取第一根竖杆的中点像素，确认真的画出了杆子（而不是只建了数据） */
  T.roomBeamPixel = function () {
    const st = room
    if (!st.data || !st.marks || !st.marks.v.length) return { ready: false }
    const cv = q('#rm-canvas')
    const ctx = cv.getContext('2d')
    const s = st.view.scale
    const dpr = st.view.dpr
    const r = st.marks.v[0]
    const px = st.view.tx + (r.k + 0.5) * s
    const py = st.view.ty + (r.from + r.len / 2) * s
    if (px < 2 || py < 2 || px >= st.view.cw - 2 || py >= st.view.ch - 2) return { ready: false, off: true }
    const d = ctx.getImageData(Math.floor(px * dpr), Math.floor(py * dpr), 1, 1).data
    const hex = (window.getComputedStyle(q('#rm-stage')).getPropertyValue('--rm-beam') || '').trim()
    const want = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)]
    return {
      ready: true, len: r.len, col: r.k,
      match: d[0] === want[0] && d[1] === want[1] && d[2] === want[2],
      actual: [d[0], d[1], d[2]], expect: want
    }
  }

  /* 取第一个管道口周围的小方块，统计落在「管道色」上的像素，确认 T 形画出来了 */
  T.roomPortPixel = function () {
    const st = room
    if (!st.data || !st.marks || !st.marks.ports.length) return { ready: false }
    const cv = q('#rm-canvas')
    const ctx = cv.getContext('2d')
    const s = st.view.scale
    const dpr = st.view.dpr
    const p = st.marks.ports[0]
    const cx = st.view.tx + (p[0] + 0.5) * s
    const cy = st.view.ty + (p[1] + 0.5) * s
    const half = Math.ceil(s * 0.55 * dpr)
    const x0 = Math.max(0, Math.floor(cx * dpr) - half)
    const y0 = Math.max(0, Math.floor(cy * dpr) - half)
    const size = Math.min(half * 2, cv.width - x0, cv.height - y0)
    if (size < 4) return { ready: false, off: true }
    const d = ctx.getImageData(x0, y0, size, size).data
    const hex = (window.getComputedStyle(q('#rm-stage')).getPropertyValue('--rm-pipe') || '').trim()
    const want = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)]
    let hit = 0
    for (let i = 0; i < d.length; i += 4) {
      if (Math.abs(d[i] - want[0]) + Math.abs(d[i + 1] - want[1]) + Math.abs(d[i + 2] - want[2]) < 60) hit++
    }
    return { ready: true, hit, want, dir: [p[2], p[3]] }
  }

  /* 取指定种类十字所在格的中心区，统计落在该颜色上的像素 */
  T.roomMarkPixel = function (kind) {
    kind = kind || 'exit'
    const st = room
    if (!st.data || !st.marks) return { ready: false }
    const list = st.marks.marks.filter((m) => m[2] === kind)
    if (!list.length) return { ready: false, none: true }
    const cv = q('#rm-canvas')
    const ctx = cv.getContext('2d')
    const s = st.view.scale
    const dpr = st.view.dpr
    const m = list[0]
    const cx = st.view.tx + (m[0] + 0.5) * s
    const cy = st.view.ty + (m[1] + 0.5) * s
    const half = Math.ceil(s * 0.45 * dpr)
    const x0 = Math.max(0, Math.floor(cx * dpr) - half)
    const y0 = Math.max(0, Math.floor(cy * dpr) - half)
    const size = Math.min(half * 2, cv.width - x0, cv.height - y0)
    if (size < 4) return { ready: false, off: true }
    const d = ctx.getImageData(x0, y0, size, size).data
    const varName = { exit: '--rm-exit', den: '--rm-den', creature: '--rm-creature' }[kind] || '--rm-exit'
    const hex = (window.getComputedStyle(q('#rm-stage')).getPropertyValue(varName) || '').trim()
    const want = [parseInt(hex.substr(1, 2), 16), parseInt(hex.substr(3, 2), 16), parseInt(hex.substr(5, 2), 16)]
    let hit = 0
    for (let i = 0; i < d.length; i += 4) {
      if (Math.abs(d[i] - want[0]) + Math.abs(d[i + 1] - want[1]) + Math.abs(d[i + 2] - want[2]) < 60) hit++
    }
    return { ready: true, hit, want, cell: [m[0], m[1]] }
  }

  /* 房间卡配色：当前主题的生效值 + 用户改过的项 */
  T.roomPalette = function () {
    const el = document.getElementById('rp-modal')
    const custom = config.getUi('roomPalette', {})
    return {
      theme: config.theme,
      palette: roomPaletteOf(custom, config.theme),
      custom,
      open: !!(el && !el.hidden)
    }
  }

  T.resetRoomPalette = function () {
    config.patchUi({ roomPalette: { dark: {}, light: {} } })
    applyRoomPalette({ dark: {}, light: {} }, config.theme)
    room.bump()
    return true
  }

  /* 手动标记（check_graph 用来"标记一间房再回地图看徽标"） */
  T.marks = function () {
    return config.getUi('roomMarks', {}) || {}
  }

  T.setMark = function (code, name, v) {
    const table = JSON.parse(JSON.stringify(config.getUi('roomMarks', {}) || {}))
    const key = String(code || '').toUpperCase()
    const nm = String(name || '').toUpperCase()
    if (!table[key]) table[key] = {}
    if (v === 1 || v === -1) table[key][nm] = v
    else delete table[key][nm]
    if (!Object.keys(table[key]).length) delete table[key]
    config.patchUi({ roomMarks: table })
    return true
  }

  /* ---------------- 关系图（P4-b） ---------------- */

  const graph = useGraph()

  T.openGraph = function (code, room) {
    graph.openRegion(String(code || '').toUpperCase(), room || '')
    return true
  }

  T.openWorld = function () {
    graph.openWorld()
    return true
  }

  T.graph = function () {
    return graph.card()
  }

  T.graphNode = function (i) {
    return graph.nodeCard(i)
  }

  T.biggestGraph = function () {
    return graph.biggestGraph()
  }

  T.reloadGraph = function () {
    return graph.reload()
  }

  /* 导出只光栅化、**不落盘**：结果写到 `window.__rwExportGraph` 供脚本轮询。
     形参必须正好 2 个（契约记的是 fn.length）。 */
  T.exportGraph = function (scale, sample) {
    window.__rwExportGraph = { pending: true }
    const ok = graph.exportPng(scale || 3, {
      sample: !!sample,
      done: (info) => {
        /* 老实现就是 `window.__rwExportGraph = info`：字段名（ok/w/h/bytes/scale/sample）
           被 `check_export.py` 逐字读，别在这里改名，也别把 blob 塞进来（JSON 序列化会炸）。 */
        const out = Object.assign({}, info)
        delete out.blob
        window.__rwExportGraph = out
      }
    })
    if (!ok) {
      window.__rwExportGraph = { pending: false, ok: false, error: 'no_graph' }
    }
    return true
  }

  /* 导出提示卡：脚本直接驱动，不真的落盘 */
  T.exportTip = function (res, label, extra) {
    return useExportTip().show(res, label, extra)
  }

  T.exportTipHidden = function () {
    return !useExportTip().on
  }

  T.exportTipHide = function () {
    useExportTip().hide()
    return true
  }

  window.__rwTest = T
  /* 让 Donut 能把扇区数报回来（不放进 T，避免污染契约表） */
  window.__rwSlices = function (n) { slices = n | 0 }
  return T
}
