/* 区域地图的会话状态 —— 旧界面里那 1548 行 `openMap()` 的状态部分。
 *
 * 拆法：
 *   · **纯逻辑**（画不画 / 分母 / 清单）在 `domain/mapModel.js`，可对拍；
 *   · **取图与状态**在这里，可序列化、能在控制台里看；
 *   · **DOM**（viewBox、拖拽、CSS 变量）在组件里，只做"把状态画出来"。
 *
 * 三个必须守住的约定：
 *
 * 1. **`markRaw` 上的大对象不会触发重渲染**。`model` / `derived` 都是几千个键的对象，
 *    深度响应式代理会让每次 `seen` 判断都走 Proxy。所以它们 markRaw，靠 `rev` 计数
 *    通知视图重算 —— P2 的 `summary` getter 就是没读 `rev`，结果永远返回第一次的对象。
 *
 * 2. **切开关不是改样式，是重新取图**。`hide` 进后端装配，隐藏的房间不参与布局；
 *    所以每次开关变化都要 `reload()`，并且 debounce（连点几下别排三次队）。
 *
 * 3. **取图回来要校验身份**。用户可能已经切到另一个区了，迟到的回调不能把旧图插进
 *    新舞台（旧实现靠 `document.getElementById('geo-stage') !== stage` 判断，
 *    这里用自增的 `openSeq`）。
 */

import { defineStore } from 'pinia'
import { markRaw } from 'vue'

import { useSession } from './session.js'
import { useConfig } from './config.js'
import { useUi } from './ui.js'
import {
  buildMapModel, deriveFromSvg, tabCounts, statText, metaText,
  collectVisited, marksOf, mapSubText, roomNamesFromSvg
} from '../domain/mapModel.js'
import { regionRoomSets } from '../domain/completion.js'
import { regmapSvg, curveOf, annoOf } from '../api/regmap.js'
import { editmapReach } from '../api/editmap.js'
import { bgMapOf, structColor } from '../domain/mapPalette.js'

const ZERO_COUNTS = { total: 0, seen: 0, unseen: 0, unreach: 0, other: 0 }

let visTimer = 0

export const useMap = defineStore('map', {
  state: () => ({
    /* 打开态。**不能叫 `open`**：会和 action `open()` 撞名，执行 `this.open = true`
       时把 action 覆盖成布尔值 —— 表现为"第一次能开地图，关掉之后就再也开不了"。
       这个坑只会在第二次打开时炸，第一次完全正常，所以只有连续开两次的脚本抓得到。 */
    isOpen: false,
    code: '',
    slugcat: '',
    title: '',
    sub: '',
    rd: null,

    /* 取图 */
    loading: true,
    error: '',
    svg: '',
    svgSeq: 0,
    keepView: false,
    w: 0,
    h: 0,
    links: 0,
    bytes: 0,
    rooms: 0,
    gates: 0,
    meta: '',

    /* 模型（markRaw） */
    model: null,
    derived: null,
    counts: ZERO_COUNTS,
    stat: { main: '正在算布局…', tails: [] },
    /* 重排发令枪：`runVis` 每真的开跑一次 +1。
       `#geo-stage[data-vis-seq]` 由 MapStage 透出来 —— check_archive_ui 靠它判断
       「这一下确实触发了重排」，进而知道什么时候可以开始等落地。少了它脚本只能
       猜时序，读到的会是上一版的节点数（表现为「勾选后一间都没多出来」）。 */
    visSeq: 0,
    /* 重排期间的表头提示。旧实现在这两处写死在 `#geo-meta` 里：
       可见范围变了 → 「正在按可见范围重排…」；来源开关 → 「正在按新来源重排…」。
       `wait_settle()` 判定「还没落地」看的就是 meta 里有没有「正在」。 */
    busyNote: '',
    rev: 0,

    /* 交互状态 */
    mapUnreach: false,
    mapOtherRooms: false,
    listState: 'unseen',
    listCollapsed: false,
    visitedSeq: 0,

    /* 来源切换 */
    srcBusy: false,
    visBusy: false,

    /* 人工重标可达（P5）：编辑文件里那几间"其实到得了"的房号。
       **必须在建模型之前拿到** —— 它决定 `hideList`（哪些房间进布局），
       等 `regmap_svg` 回包就晚了（`hide` 已经发出去了）。 */
    reach: [],

    /* 高清层 */
    hiLoaded: false,
    hiBusy: false,

    /* 配色回包 */
    bgGroups: [],
    geoAir: '',
    regionColors: true,

    /* 连线 / 引擎 / 标注的**会话值**。
       为什么不从 config 回填：旧界面在启动时把这三项读丢了（见 §P3 的性能笔记：
       `initDesktop` 的 config 回调里 `currentCampaign()` 在存档未打开时抛错，
       导致 `regionPick` 之后的十几项配置全部没应用）。迁移的第一原则是"行为不变"，
       所以这里也从空值起步、改了才写回 config —— 与旧界面逐字一致。
       回填这件事单独列为待办，因为它会改变所有设过这三项的用户的出图结果。 */
    curve: {},
    engine: '',
    anno: null,
    /* 回归/调试用：本次打开生效的连线参数（不落盘）。旧 `geo(code, tune)` 同此语义。 */
    curveOverride: null,

    /* 一次打开内自增，用来丢弃迟到的回调 */
    openSeq: 0
  }),

  actions: {
    /* ---------------- 打开 / 关闭 ---------------- */

    async open(code, opts) {
      const session = useSession()
      const ui = useUi()
      const key = String(code || '').toUpperCase()
      if (!key) return false

      this._reset()
      this.code = key
      this.openSeq++

      const rd = session.regions[key]
      if (!rd) {
        ui.showToast('该区域没有导入数据')
        return false
      }
      this.rd = markRaw(rd)

      const slugcat = (session.currentCampaign && session.currentCampaign.slugcat) || ''
      this.slugcat = slugcat
      this.title = '区域地图 · ' + key

      /* 房间清单走 regionRoomSets：与区域表、完成度同一口径（含变体与条件房间剔除）。
         算不出来时给一个明确的空态，而不是一张空白画布。 */
      const sets = regionRoomSets(rd, slugcat, this._ctx())
      if (!sets || !sets.total) {
        const why = (sets === null) ? '来源被全部熄灭' : '只有地图、没有房间清单'
        const err = '该区域暂时算不出房间清单（' + why + '）。\n去「区域数据」里点亮一个来源再试。'
        this.error = err
        this.loading = false
        ui.openModal('region-map', { title: this.title, sub: '', full: true })
        this.isOpen = true
        return false
      }

      const vis = collectVisited(session.currentCampaign, key)

      /* 弹窗先开、模型紧跟着同步建好（中间**不许有 await**，否则首帧会拿
         `model === null` 渲染，`MapSide` 的 `tabsFor()` 直接抛错、整个弹窗白屏）。
         `reach` 不在这条路上等：它只决定"人工标了可达的那几间要不要进布局"，
         绝大多数区域根本没有编辑文件 —— 为了它把首屏推迟几百毫秒不值得。 */
      this.isOpen = true
      ui.openModal('region-map', { title: this.title, sub: '', full: true })

      const seq0 = this.openSeq
      const model = this._mkModel(vis)
      this.model = markRaw(model)
      this.listState = model.listState
      this.sub = mapSubText(rd, model.sets, slugcat)
      ui.modal.sub = this.sub

      await this.reload(false)
      /* 首屏之后再补 reach：真的标了可达才重排一次（那几间才会从隐藏集里出来）。 */
      this.loadReach().then((list) => {
        if (seq0 !== this.openSeq || !this.isOpen || !list.length) return false
        return this._applyReach()
      }).catch(() => {})
      return true
    },

    close() {
      this.openSeq++
      this.isOpen = false
      this.svg = ''
      this.model = null
      this.derived = null
      this.rd = null
    },

    _reset() {
      this.isOpen = false
      this.error = ''
      this.svg = ''
      this.svgSeq = 0
      this.w = 0
      this.h = 0
      this.links = 0
      this.bytes = 0
      this.rooms = 0
      this.gates = 0
      this.meta = ''
      this.model = null
      this.derived = null
      this.counts = ZERO_COUNTS
      this.stat = { main: '正在算布局…', tails: [] }
      /* 注意：`mapUnreach` / `mapOtherRooms` / `listState` / `listCollapsed`
         **不在 open 时重置**。它们在旧实现里是会话级内存态（`state.mapUnreach` 等），
         换一个区再打开会保留上一轮的开关 —— 基准脚本正是靠这一点先开开关、
         再逐个区取指纹。第一版把它们清成默认，结果每个区都按"全画"出图，
          指纹整体偏移（GW 76→72、LM 103→95）。 */
      this.srcBusy = false
      this.visBusy = false
      this.reach = []
      this.hiLoaded = false
      this.hiBusy = false
      this.bgGroups = []
      this.geoAir = ''
      this.regionColors = true
      this.loading = true
      this.sub = ''
      this.slugcat = ''
      this.code = ''
      this.rev++
    },

    _ctx() {
      const session = useSession()
      const denom = useConfig().getUi('reachAffectsDenom') === true
      return {
        strict: session.strictEnabled,
        excludedMap: session.excludedMap,
        /* 后门（P5，默认关）：开关打开时人工可达才进分母。这里与建模型用的是
           同一份 `reach` 与同一个开关，否则"画布口径"与"分母口径"会分叉。 */
        reach: denom ? this.reachMap() : null,
        reachDenom: denom
      }
    },

    /* `reach` 的 `{房号: 1}` 形态（`regionRoomSets` 与 `buildMapModel` 都能吃） */
    reachMap() {
      const out = {}
      ;(this.reach || []).forEach((nm) => { out[String(nm).toUpperCase()] = 1 })
      return out
    },

    /* 按当前状态建一份地图模型（打开 / 切来源 / reach 变化都走这里） */
    _mkModel(vis) {
      const session = useSession()
      const v = vis || collectVisited(session.currentCampaign, this.code)
      return buildMapModel({
        rd: this.rd,
        slugcat: this.slugcat,
        regionCode: this.code,
        visited: v.visited,
        visitedCodes: v.codes,
        ghosts: (session.currentCampaign && session.currentCampaign.ghosts) || {},
        roomMarks: marksOf(useConfig().getUi('roomMarks', {}), this.code),
        mapUnreach: this.mapUnreach,
        mapOtherRooms: this.mapOtherRooms,
        muFilter: this.listState,
        manualReach: this.reach,
        strictCtx: this._ctx()
      })
    },

    /* 取人工重标可达的房号表（P5）。窄得只有一张表 —— 它要在**取图之前**到位。 */
    async loadReach() {
      if (!this.code) {
        this.reach = []
        return []
      }
      let r = null
      try {
        r = await editmapReach(this.code, this.slugcat)
      } catch (err) {
        r = null
      }
      this.reach = (r && r.ok && Array.isArray(r.reach)) ? r.reach.slice() : []
      return this.reach
    },

    /* 编辑器里改过 reach（或刚退出编辑器）→ 重取一份、重建模型、按新隐藏集重排。
       为什么必须重建模型：`reach` 改的是**前端**的 hideList（不像 `hidden` 那样由
       后端装配期剔除），不重建的话「标了可达」的房间仍然进不了布局。 */
    async refreshReach() {
      if (!this.isOpen || !this.rd) return false
      await this.loadReach()
      return this._applyReach()
    },

    /* 按当前 `reach` 重建模型并重排（`refreshReach` / `open()` 的后半段共用）。 */
    _applyReach() {
      if (!this.isOpen || !this.rd) return false
      const model = this._mkModel()
      if (!model) return false
      this.model = markRaw(model)
      /* 重建后标签页可能变了（比如"不可达"栏空了）—— 与 `open()` 一样要把
         store 的 `listState` 对齐模型算出来的那个，否则清单会筛一个不存在的标签。 */
      this.listState = model.listState
      this.sub = mapSubText(this.rd, model.sets, this.slugcat)
      useUi().modal.sub = this.sub
      this.rev++
      return this.reloadGeometry(true)
    },

    /* ---------------- 取图 ---------------- */

    async reload(keepView) {
      const cfg = useConfig()
      const seq = this.openSeq
      this.loading = true
      this.error = ''

      const opts = {}
      if (this.engine) opts.engine = this.engine
      const bg = bgMapOf(cfg.getUi('regmapBgOverride', {}), this.code)
      if (Object.keys(bg).length) opts.bg = bg
      /* 隐藏集**每次都重新算**：它进后端装配阶段，少传一次就会出现
         「改完曲率，隐藏的房间又长回来」。 */
      opts.hide = this.model ? this.model.hideList() : []

      let r = null
      try {
        r = await regmapSvg({
          code: this.code,
          slugcat: this.slugcat,
          opts,
          density: this.hiLoaded ? 4 : 2,
          curve: this.curveOverride || this.curve,
          anno: this.anno
        })
      } catch (err) {
        if (seq !== this.openSeq) return false
        this.loading = false
        this.error = '桥接调用失败（后端没起来？）'
        return false
      }
      if (seq !== this.openSeq) return false

      if (!r || !r.ok) {
        this.loading = false
        this.error = '这个区域算不出来：' + ((r && (r.error || r.detail)) || '未知错误') +
          '\n可能是房间文件缺失或区域没有可排布的房间'
        return false
      }

      this.svg = r.svg
      this.w = r.w
      this.h = r.h
      this.links = r.links || 0
      this.bytes = r.bytes || 0
      this.rooms = r.rooms || 0
      this.gates = r.gates || 0
      this.bgGroups = markRaw(r.groups || [])
      this.regionColors = r.regionColors !== false
      const head = (r.groups || []).find((g) => !g.sub)
      this.geoAir = head ? (head.auto || head.air || '') : ''

      this.keepView = !!keepView
      this.svgSeq++
      this.loading = false
      this.refreshDerived(' · ' + this.links + ' 边 · ' + (this.bytes / 1024).toFixed(0) + ' KB')
      return true
    },

    /* 布局（不是颜色）变了之后重来一版，并尽量保住当前缩放。
       高清层要重铺缩略图，所以先清 `hiLoaded` 让后端回默认层。 */
    async reloadGeometry(keepView) {
      /* 发令枪挪到这里：可见范围重排、来源切换、定位自动开开关三条路都走这里，
         脚本只要看 `data-vis-seq` 就知道「重排已经开跑」。 */
      this.visSeq++
      this.hiLoaded = false
      const ok = await this.reload(keepView !== false)
      return ok
    },

    /* 定位一间**此刻不在图上**的房间：先把对应开关打开、重排，再交给舞台去居中。
       旧实现同样这么做 —— 不给这一步的话，从区域拓扑 / 搜索跳到一间不可达房
       会表现为「点了没反应」（它在 hideList 里，根本没进过布局）。 */
    async revealRoom(name) {
      const m = this.model
      const up = String(name || '').toUpperCase()
      if (!m || !m.sets || !m.sets.names[up]) return false
      if (m.hideList().indexOf(up) < 0) return false
      this.mapUnreach = true
      m.setFlags({ mapUnreach: true })
      /* 「其他房间」依附这个按钮：只亮按钮它还是不出来 */
      if (m.otherSet[up]) {
        this.mapOtherRooms = true
        m.setFlags({ mapOtherRooms: true })
      }
      this.rev++
      await this.reloadGeometry(true)
      return true
    },

    /* ---------------- 派生（清单 / 分母 / 表头） ---------------- */

    refreshDerived(extra) {
      if (!this.model || !this.svg) {
        this.derived = null
        this.counts = ZERO_COUNTS
        this.stat = { main: '正在算布局…', tails: [] }
        this.rev++
        return
      }
      const names = roomNamesFromSvg(this.svg)
      const derived = deriveFromSvg(this.model, names)
      this.derived = markRaw(derived)
      this.counts = tabCounts(this.model, derived)
      this.stat = statText(this.model, derived, this.counts, this.model.echoCount)
      this.meta = metaText(this.counts, derived, extra || this._extra())
      this.rev++
    },

    _extra() {
      if (!this.links) return ''
      return ' · ' + this.links + ' 边 · ' + (this.bytes / 1024).toFixed(0) + ' KB'
    },

    /* 每个房间该带哪些 class（`seen` / `unreach` / `struct`）。
       组件拿到这个表再往 SVG 上贴 —— 不从 DOM 反读，避免双缓冲期间数两遍。 */
    roomClasses() {
      const out = {}
      if (!this.model) return out
      const m = this.model
      /* 只有图上真有的房间才需要标；遍历房间集即可（几十到几百个）。 */
      Object.keys(m.sets.names || {}).forEach((k) => {
        const seen = m.isSeen(k)
        const gate = !!(m.sets.gates && m.sets.gates[k])
        const other = !gate && !!m.otherSet[k]
        const unreach = !gate && !!m.unreachSet[k] && !other
        out[k] = {
          seen,
          /* 未探索不压暗，只在清单切标签时按 `data-filter` 临时压暗 —— 旧实现同此 */
          dim: !seen,
          gate,
          other,
          unreach,
          /* P5：人工重标可达（且算法上本来不认）—— 专属虚线框 + 提示 */
          reach: !!m.reachSet[k]
        }
      })
      return out
    },

    /* ---------------- 开关 ---------------- */

    setUnreach(on) {
      const next = !!on
      if (next === this.mapUnreach) return
      this.mapUnreach = next
      this.model.setFlags({ mapUnreach: next })
      /* 关掉时如果清单正停在「不可达 / 其他房间」，先退回未探索：那两个标签马上就要
         消失，不退回会出现"清单在筛一个不存在的标签页"（其他房间依附这个按钮）。 */
      if (!next && (this.listState === 'unreach' || this.listState === 'other')) {
        this.listState = 'unseen'
      }
      this.scheduleVis()
    },

    setOther(on) {
      const next = !!on
      if (next === this.mapOtherRooms) return
      this.mapOtherRooms = next
      this.model.setFlags({ mapOtherRooms: next })
      if (!next && this.listState === 'other') this.listState = 'unseen'
      this.scheduleVis()
    },

    /* 切换可见集要重排（0.6–2.6 s），所以 debounce 220 ms；
       上一版还没回来就再排一次，不并发。 */
    scheduleVis() {
      if (visTimer) clearTimeout(visTimer)
      visTimer = setTimeout(() => {
        visTimer = 0
        this.runVis()
      }, 220)
    },

    async runVis() {
      if (!this.isOpen) return
      this.visitedSeq++
      if (this.visBusy) {
        this.scheduleVis()
        return
      }
      this.visBusy = true
      this.busyNote = '正在按可见范围重排…'
      const ok = await this.reloadGeometry(true)
      this.busyNote = ''
      this.visBusy = false
      if (!ok) {
        this.meta = this._extra() ? this.counts.total + ' 间' + this._extra() : ''
        useUi().showToast('重排失败，已保留上一版')
      }
    },

    /* 三项设置：**曲率与引擎**改了就写回 config（旧界面同此），但启动时不回填。
       注意 `regmapAnno` 自 1.5.0（B3）起**既不读也不写**配置：
       标注开关整段删了，`anno` 冻结为 `{sub:1, labels:1}`，只剩运行时入口
       （`setAnno` ← `__rwMapCtx.setAnno` ← `check_regmap_anno --shot`）。
       老配置里的那个键留在用户机器上不迁移 —— 读它才是"界面改不了却仍生效"的暗配置。 */
    setCurve(next) {
      this.curve = Object.assign({}, next || {})
      useConfig().patchUi({ regmapCurve: this.curve })
      return this.reloadGeometry(true)
    },

    setEngine(engine) {
      this.engine = engine || ''
      useConfig().patchUi({ regmapEngine: this.engine })
      return this.reloadGeometry(true)
    },

    setAnno(next) {
      this.anno = next === null ? null : Object.assign({}, next || {})
      return this.reloadGeometry(true)
    },

    setTab(f) {
      if (f === this.listState) return
      this.listState = f
      this.rev++
    },

    toggleCollapsed() {
      this.listCollapsed = !this.listCollapsed
      this.rev++
    },

    /* ---------------- 来源开关 ---------------- */

    async toggleSrc(id) {
      const session = useSession()
      const ui = useUi()
      if (this.srcBusy || !id) return
      const next = !session.sourceOn(id)
      this.srcBusy = true
      this.busyNote = '正在按新来源重排…'
      this.rev++

      await session.toggleSource(id)

      /* 一个来源都不剩就没有分母了：把这下点回去，别让界面停在空状态 */
      if (!regionRoomSets(this.rd, this.slugcat, this._ctx())) {
        ui.showToast('至少要留一个来源，否则这区没有房间清单')
        await session.toggleSource(id)
        this.busyNote = ''
        this.srcBusy = false
        this.rev++
        return
      }

      const vis = collectVisited(useSession().currentCampaign, this.code)
      const model = this._mkModel(vis)
      if (model) {
        this.model = markRaw(model)
        this.sub = mapSubText(this.rd, model.sets, this.slugcat)
        useUi().modal.sub = this.sub
      }

      this.hiLoaded = false /* 房间集变了，之前的高清层作废 */
      const ok = await this.reload(true)
      this.busyNote = ''
      this.srcBusy = false
      if (!ok) ui.showToast('这个来源组合算不出图，已保留上一版')
      this.rev++
      /* `next` 只为可读性保留：真正的开关状态由 session 负责 */
      void next
    },

    /* ---------------- 主题色（只改 CSS 变量，不重新取图） ---------------- */

    /* 把「背景取色」刷到已插入的 SVG 上：只改每间房 `<g>` 的两个 CSS 变量，
       0 请求、0 重排。为什么不在后端做：改色走重取图会让布局缓存作废，
       1–2 秒 + 地图重排（V1.24 之前的实际表现）。 */
    applyBgDom(svgEl, override) {
      if (!svgEl || !this.regionColors) return
      /* `override` 是面板正在编辑的那份（还没落盘）；不传时才读配置。
         早先只读配置，结果是"拖取色器没反应，松手才变"——因为它要等 patchUi。 */
      const ov = override || bgMapOf(useConfig().getUi('regmapBgOverride', {}), this.code)
      const bysub = {}
      this.bgGroups.forEach((g) => { bysub[g.sub || ''] = g })
      const nodes = svgEl.querySelectorAll('.rm[data-sub]')
      for (let i = 0; i < nodes.length; i++) {
        const el = nodes[i]
        const sub = el.getAttribute('data-sub') || ''
        const g = bysub[sub]
        const hex = ov[sub] || (g && (g.auto || g.air))
        if (!hex || !/^#[0-9A-Fa-f]{6}$/.test(hex)) continue
        el.style.setProperty('--rg-air', hex)
        /* 结构色：用户改过的组按新色派生；没改过的沿用后端回传的派生值 */
        const st = ov[sub]
          ? structColor(hex)
          : (g && (g.autoStruct || g.struct))
        if (st) el.style.setProperty('--rg-cg', st)
      }
    },

    /* 高清层判断：放大到 2.2 倍才值得再要一份。由舞台在缩放后调用。 */
    async maybeHiRes(currentRatio) {
      if (this.hiLoaded || this.hiBusy || !this.svg) return
      if (!(currentRatio > 2.2)) return
      const cfg = useConfig()
      const seq = this.openSeq
      this.hiBusy = true
      const opts = {}
      if (this.engine) opts.engine = this.engine
      const bg = bgMapOf(cfg.getUi('regmapBgOverride', {}), this.code)
      if (Object.keys(bg).length) opts.bg = bg
      opts.hide = this.model ? this.model.hideList() : []

      let r = null
      try {
        r = await regmapSvg({
          code: this.code,
          slugcat: this.slugcat,
          opts,
          density: 4,
          curve: this.curve,
          anno: this.anno
        })
      } catch (err) {
        this.hiBusy = false
        return
      }
      this.hiBusy = false
      if (seq !== this.openSeq || !r || !r.ok) return

      this.svg = r.svg
      this.w = r.w
      this.h = r.h
      this.bytes = r.bytes || this.bytes
      this.links = r.links || this.links
      this.keepView = true
      this.svgSeq++
      this.hiLoaded = true
      this.refreshDerived(' · 高清 ' + (this.bytes / 1024).toFixed(0) + ' KB')
    }
  }
})
