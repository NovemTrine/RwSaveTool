/* 会话 store —— 存档、区域数据、来源、解析状态。
 *
 * 这里承载旧界面 state 里"数据类"的那一半：result / regions / sources / selected / tab。
 * 视图类状态（模态框、地图视口、画布参数）留给各自的组件，不进这里。
 *
 * 两个必须注意的点：
 *
 * 1. **大对象要 markRaw。** 区域数据约 2.5 MB、解析结果约 1 MB。Vue 的 reactive 会
 *    递归代理每个嵌套对象，120 个区域 × 每层几十个房间 = 数万个代理，光是建代理
 *    就能让打开存档慢上百毫秒。这些对象只做"整体替换"，不需要细粒度响应。
 *
 * 2. **namebook / scorebook 是派生值，不是状态。** 旧界面靠 applyTranslations()
 *    改写全局字典来让所有渲染读到新名字；这里改成 getter，regions / translations
 *    一变就重建，视图自然重算。这是 P1 那条"不再 mutate 常量表"的直接延续。
 */

import { defineStore } from 'pinia'
import { markRaw, computed } from 'vue'

import { call, hasBridge as bridgeAvailable, bridgeReady, errorText, NATIVE_UNAVAILABLE } from '../api/bridge.js'
import { parseSaveAsync } from '../domain/parser.js'
import { decorateRegions } from '../domain/decorate.js'
import { computeCompletions, canonSlugcat, regionRoomSets } from '../domain/completion.js'
import { buildRegionOverview } from '../domain/overview.js'
import { makeNamebook } from '../domain/names.js'
import { makeScore } from '../domain/score.js'
import { useConfig } from './config.js'

import SCORE_TABLE from '../../../data/creature_score.json'

/* 标签页。与旧界面逐字一致（顺序决定快捷键 1–4）。
   旧标签名 → 新标签名的映射也保留：config 里可能存过已下线的 tab，
   不做映射的话 switch 落空 → 详情区整片空白，看起来像"存档坏了"。 */
export const TABS = [
  ['overview', '概览'],
  ['regions', '区域'],
  ['stats', '统计'],
  ['other', '其他']
]

export const TAB_ALIAS = { collect: 'stats', passages: 'stats', global: 'stats', docs: 'overview' }

export function normalizeTab(tab) {
  const t = TAB_ALIAS[tab] || tab
  return TABS.some((x) => x[0] === t) ? t : 'overview'
}

export const useSession = defineStore('session', {
  state: () => ({
    /* ---- 存档 ---- */
    result: null,
    selected: null,
    tab: 'overview',
    file: { name: '—', size: 0 },

    /* ---- 区域与来源 ---- */
    regions: markRaw({}),
    regionList: [],
    sources: [],
    sourcePresets: [],
    /* 区域页的排序 / 口径 / 手动挑选。全部持久化到 config.ui。 */
    regionSort: 'code',
    regionSortDir: 'asc',
    roomStrict: true,
    regionPick: {},
    hideDupSources: true,
    /* 击杀页：扇形图前 N 种（持久化）与明细表是否展开（仅本次会话，与旧实现一致） */
    killsTopN: 8,
    killTable: false,

    /* 重算代数。
     *
     * result 与 regions 都是 markRaw（见文件头），所以**改它们内部不会触发渲染**。
     * 来源开关、口径切换、译名变化都会原地改写 completion，视图却看不见。
     * 用一个自增计数当"失效信号"：视图 computed 里读一次 `session.rev` 即可。
     * 比起把 1 MB 的解析结果变成深层响应式（数万个代理），这个代价可以忽略。 */
    rev: 0,
    translations: {},
    regionAccess: { regions: {} },
    regionReach: { regions: {} },

    /* ---- 环境 ---- */
    hasBridge: false,
    dataDir: '',
    defaultSaveDir: '',
    slots: [],
    ready: false,

    /* ---- 界面阶段：drop / loading / result / error ---- */
    staged: 'drop',
    progress: { stage: '准备中', pct: 0, detail: '—' },
    error: null,

    /* 当前解析句柄，用于取消 */
    _parseHandle: null
  }),

  getters: {
    /* 生效译名表（含用户覆盖 + 模组区域补录）。regions / translations 变则重建。 */
    namebook(state) {
      return makeNamebook({
        regions: state.regions,
        regionList: state.regionList,
        translations: state.translations
      })
    },

    /* 计分函数组：绑定到"生效生物译名"，改译名就换一组，不会漏算。 */
    scorebook(state) {
      return makeScore({
        table: SCORE_TABLE,
        creatureZh: this.namebook.zh.creatures
      })
    },

    campaigns: (state) => (state.result && state.result.campaigns) || [],

    currentCampaign(state) {
      if (!state.result || !state.selected) return null
      return this.campaigns.find((c) => c.slugcat === state.selected) || null
    },

    /* 注意 `void state.rev`：`completionSummary` 是**每次重算换一个新对象**，
       而它挂在 markRaw 的 result 上。getter 如果只依赖 `state.result` 的引用，
       Pinia 会缓存第一次的结果，之后永远返回旧对象 —— 表现为
       「区域表数字变了，meta 卡还写着 0 / 232 有分母」。
       这个坑只有对拍能抓到，肉眼看着像"算错了"。 */
    summary(state) {
      void state.rev
      return (state.result && state.result.completionSummary) || null
    },

    /* 手工排除表：{角色:{区域:[房间]}} → 某角色的某区域 → {房间:1} */
    excludedMap(state) {
      const cfg = useConfig()
      const table = cfg.getUi('roomExcluded', {}) || {}
      return (code) => {
        const cat = canonSlugcat(state.selected).toUpperCase()
        const bucket = table[cat] || {}
        const list = bucket[String(code || '').toUpperCase()] || []
        const out = {}
        for (const n of list) out[String(n).toUpperCase()] = 1
        return out
      }
    },

    strictEnabled(state) {
      return state.roomStrict !== false
    },

    /* 区域页「全域探索总览」。口径见 domain/overview.js 的注释。
     * roomSets 走注入，避免 domain 层互相 import 成环。 */
    regionOverview(state) {
      void state.rev
      const camp = this.currentCampaign
      if (!camp) return null
      return buildRegionOverview({
        campaign: camp,
        regions: state.regions,
        regionPick: state.regionPick,
        /* 必须带上 ctx：`applyConditional` 的 strict 默认是 true，
           不传就等于"总览永远按严格口径算"，切到宽松时总览的数字不动。
           这也是 `__rwTest.roomSets` 之前读到 77/77 的原因（宽松该是 78）。 */
        roomSets: (rd, slugcat) => regionRoomSets(rd, slugcat, {
          strict: this.strictEnabled,
          excludedMap: this.excludedMap
        }),
        zhOf: (code) => {
          const rd = state.regions[String(code || '').toUpperCase()]
          return (rd && (rd.nameZh || rd.zh)) || ''
        }
      })
    }
  },

  actions: {
    /* ---------------- 启动 ---------------- */
    async init() {
      /* 关键：Vue 挂载可能早于 pywebview 注入 `window.pywebview.api`。
         旧界面靠 `pywebviewready` 事件触发 initDesktop，而 Vue 是在 DOMContentLoaded
         就挂载的，直接查 `hasBridge()` 会拿到 false，表现为"工具栏不出现、槽位是空的"。
         所以先等一次（已就绪时立即返回）。 */
      await bridgeReady(3000)
      this.hasBridge = bridgeAvailable()
      await useConfig().load()

      if (!this.hasBridge) {
        this.ready = true
        return
      }

      /* 这几条互不依赖，并行发出去；任一失败都不该挡住界面。 */
      this._loadAppInfo()
      this._loadRegionTables()
      this._loadConfigExtras()
      this._loadTranslations()
      this.refreshSlots()
      await this.loadRegions()
      this.ready = true
    },

    async _loadAppInfo() {
      try {
        const info = await call('app_info')
        this.dataDir = (info && info.dataDir) || ''
        this.defaultSaveDir = (info && info.defaultSaveDir) || ''
      } catch (err) { /* 纯装饰信息，失败不提示 */ }
    },

    async _loadRegionTables() {
      try {
        const rr = await call('region_reach')
        if (rr && rr.regions) this.regionReach = markRaw(rr)
      } catch (err) { /* 可选数据 */ }
      try {
        const acc = await call('region_access')
        if (acc && acc.regions) this.regionAccess = markRaw(acc)
      } catch (err) { /* 可选数据 */ }
    },

    async _loadConfigExtras() {
      /* 归位到 tab：config 里可能存着旧标签名 */
      const cfg = useConfig()
      this.tab = normalizeTab(cfg.getUi('tab', 'overview'))
      /* 区域页的四个选项。取值方式与旧 state 一致：
         regionSort 默认 code、方向默认 asc；roomStrict 默认 true（严格）。 */
      this.regionSort = cfg.getUi('regionSort', 'code')
      this.regionSortDir = cfg.getUi('regionSortDir', 'asc') === 'desc' ? 'desc' : 'asc'
      this.roomStrict = cfg.getUi('roomStrict', true) !== false
      this.hideDupSources = cfg.getUi('hideDupSources', true) !== false
      const pick = cfg.getUi('regionPick', null)
      this.regionPick = pick && typeof pick === 'object' ? markRaw(pick) : {}
      this.killsTopN = Number(cfg.getUi('killsTopN', 8)) || 8
    },

    async _loadTranslations() {
      if (!this.hasBridge) return
      try {
        const data = await call('translations')
        this.translations = markRaw(data && typeof data === 'object' ? data : {})
      } catch (err) {
        this.translations = markRaw({})
      }
    },

    async refreshSlots() {
      if (!this.hasBridge) return
      try {
        const slots = await call('list_slots')
        this.slots = Array.isArray(slots) ? slots : []
      } catch (err) {
        this.slots = []
      }
    },

    /* 区域数据：先拿摘要列表，再逐个取详情。
     * 120 个并发 RPC 是旧界面的做法，传输约 2.5 MB。保持并发（串行要 10 秒以上），
     * 单个失败只丢那一个区域，不影响整体。 */
    async loadRegions() {
      if (!this.hasBridge) return
      /* 先取来源注册表：它决定 chips 的开关初始态、`来源 N / M` 计数，
         以及 computeCompletions 里的 activeSources / totalSources。
         旧 loadRegions() 也是先 loadSources() 再取区域，顺序不能反。 */
      try {
        const res = await call('sources')
        if (res && res.ok) {
          this.sources = markRaw(res.sources || [])
          if (res.presets && res.presets.length) this.sourcePresets = markRaw(res.presets)
        }
      } catch (err) { /* 没有来源表也要能看存档 */ }
      try {
        const list = await call('regions')
        this.regionList = markRaw(Array.isArray(list) ? list : [])
      } catch (err) {
        this.regionList = []
        return
      }
      const dict = {}
      await Promise.all(this.regionList.map(async (item) => {
        try {
          const detail = await call('region_detail', item.code)
          if (detail && detail.ok && detail.region) dict[item.code] = detail.region
        } catch (err) { /* 单个区域坏掉不该拖垮全部 */ }
      }))
      this.regions = markRaw(dict)
      /* 区域数据到达后，已经解析好的存档要重算一次（旧实现同样如此） */
      if (this.result) this.recompute()
    },

    /* ---------------- 打开存档 ---------------- */
    async openByPath(path) {
      if (!this.hasBridge) {
        this.showError('无法读取存档', '当前不在桌面程序中运行，无法直接读取路径。', '')
        return
      }
      this.file = { name: String(path).split(/[\\/]/).pop(), size: 0 }
      this._showLoading()
      try {
        const res = await call('read_save', path)
        if (!res || !res.ok) {
          this.showError('无法读取存档', (res && res.error) || '未知错误', '')
          return
        }
        this.file = { name: res.name, size: res.size }
        this.parse(res.text)
      } catch (err) {
        this.showError('无法读取存档', errorText(err), '')
      }
    },

    async pickSave() {
      if (!this.hasBridge) return
      try {
        const res = await call('pick_save')
        if (!res || res.canceled) return
        if (!res.ok) {
          this.showError('无法读取存档', res.error || '未知错误', '')
          return
        }
        this.file = { name: res.name, size: res.size }
        this._showLoading()
        this.parse(res.text)
      } catch (err) {
        this.showError('无法读取存档', errorText(err), '')
      }
    },

    /* 拖放 / 文件选择：浏览器里也能用（不依赖原生桥） */
    openFile(file) {
      if (!file || file.size === 0) {
        this.showError('空文件', '这个文件大小为 0，无法解析。', '')
        return
      }
      if (file.size > 128 * 1024 * 1024) {
        this.showError('文件过大', '该文件超过 128 MiB，解析会占用较多内存。请确认它确实是雨世界存档。', '')
        return
      }
      this.file = { name: file.name, size: file.size }
      this._showLoading()

      const reader = new FileReader()
      reader.onprogress = (e) => {
        if (!e.lengthComputable) return
        /* 读取阶段只占进度条前 11%，与旧实现一致（09 段是解析） */
        const pct = Math.min(11, (e.loaded / e.total) * 11)
        this.progress = {
          stage: '读取文件',
          pct,
          detail: `${formatBytes(e.loaded)} / ${formatBytes(e.total)}`
        }
      }
      reader.onerror = () => {
        this.showError('读取失败', '无法读取该文件，可能权限不足或文件已损坏。',
          reader.error ? `${reader.error.name}: ${reader.error.message}` : '')
      }
      reader.onload = () => this.parse(reader.result)
      reader.readAsText(file, 'utf-8')
    },

    _showLoading() {
      this.error = null
      this.staged = 'loading'
      this.progress = { stage: '准备中', pct: 0, detail: '—' }
    },

    /* 解析入口。Worker 优先，失败降级主线程（解析器内部处理）。 */
    parse(raw) {
      if (this._parseHandle) this._parseHandle.cancel()
      this._showLoading()
      this._parseHandle = parseSaveAsync(raw, {
        onProgress: (stage, pct, detail) => {
          this.progress = { stage: stage || '解析中', pct: pct || 0, detail: detail || '—' }
        },
        onDone: (res) => {
          this._parseHandle = null
          this.finish(res)
        },
        onError: (msg, stack) => {
          this._parseHandle = null
          this.showError('解析失败', msg, stack)
        },
        onFallback: (reason) => {
          this.progress = { stage: '解析数据段', pct: 15, detail: reason || '正在主线程解析…' }
        }
      })
    },

    cancelParse() {
      if (this._parseHandle) this._parseHandle.cancel()
      this._parseHandle = null
      this.staged = 'drop'
      this.progress = { stage: '准备中', pct: 0, detail: '—' }
    },

    /* 解析完成后的完整处理链，逐字对应旧界面的 finish()。 */
    finish(res) {
      res.meta.fileName = this.file ? this.file.name : '—'
      res.meta.fileSize = this.file ? this.file.size : 0
      decorateRegions(res, this.namebook)
      this._compute(res)

      this.result = markRaw(res)
      this.tab = 'overview'
      const cur = res.progression && res.progression.currentSlugcat
      const exists = res.campaigns.some((c) => c.slugcat === cur)
      this.selected = exists ? cur : (res.campaigns[0] && res.campaigns[0].slugcat) || null
      this.staged = 'result'
      this.error = null
    },

    /* 重算（译名/区域数据/严格口径变化后调用）。不改 selected / tab。 */
    recompute() {
      if (!this.result) return
      decorateRegions(this.result, this.namebook)
      this._compute(this.result)
    },

    _compute(res) {
      computeCompletions(res, {
        regionData: (code) => this.regions[String(code || '').toUpperCase()] || null,
        strict: this.strictEnabled,
        excludedMap: this.excludedMap,
        regionCount: Object.keys(this.regions).length,
        sources: this.sources
      })
      /* 通知视图：result / regions 是 markRaw，原地改动不会触发渲染。 */
      this.rev++
    },

    setTab(tab) {
      this.tab = normalizeTab(tab)
      useConfig().patchUi({ tab: this.tab })
    },

    /* ---------------- 区域页 ---------------- */

    /* 点同一项 = 翻转方向；换一项 = 用该项的默认方向（完成度看高的在前，其余看低的在前）。
       与旧 renderDetail 里的 data-sort 处理逐字一致。 */
    setRegionSort(key) {
      if (this.regionSort === key) {
        this.regionSortDir = this.regionSortDir === 'asc' ? 'desc' : 'asc'
      } else {
        this.regionSort = key
        this.regionSortDir = key === 'completion' ? 'desc' : 'asc'
      }
      useConfig().patchUi({ regionSort: this.regionSort, regionSortDir: this.regionSortDir })
    },

    setStrict(v) {
      this.roomStrict = !!v
      useConfig().patchUi({ roomStrict: this.roomStrict })
      this.recompute()
    },

    /* 点亮 / 熄灭一个来源。
     *
     * 这是全项目**唯一会改变分母**的交互，必须同时改三处，漏一处就会"表变了图没变"：
     *   1. 注册表 sources（决定 `来源 N / M` 计数与持久化）
     *   2. 每个区域的 layers[].enabled（决定 regionRoomSets 取哪些层）
     *   3. regionList 里同名的摘要项（chips 与"参与计算房间数"读它）
     * 最后 recompute() 重算所有 completion。
     *
     * 返回 Promise 而不是即发即忘：后端 regmap 重算时会自己读配置算筛选
     * （`bridge._regmap_filters`），不等落盘就会出现"图还是旧口径"的竞态。 */
    async toggleSource(id) {
      if (!id) return
      const next = !this.sourceOn(id)
      const s = this.sources.find((x) => x.id === id)
      if (s) s.enabled = next
      else this.sources.push({ id, name: id, kind: 'mod', enabled: next, order: 999 })

      for (const code of Object.keys(this.regions)) {
        const rd = this.regions[code]
        ;(rd.layers || []).forEach((L) => {
          if ((L.sourceId || L.id) === id) L.enabled = next
        })
      }
      this.regionList.forEach((item) => {
        ;(item.layers || []).forEach((L) => {
          if ((L.sourceId || L.id) === id) L.enabled = next
        })
      })
      this._refreshActiveRooms()
      this.recompute()

      if (this.hasBridge) {
        try {
          await call('set_source_enabled', id, next)
        } catch (err) { /* 落盘失败不该回滚界面：下次启动会以配置为准 */ }
      }
    },

    sourceOn(id) {
      const s = this.sources.find((x) => x.id === id)
      if (s) return !!s.enabled
      /* 注册表里没有时，以任一层的开关为准（旧 sourceOn 同此） */
      for (const code of Object.keys(this.regions)) {
        for (const L of this.regions[code].layers || []) {
          if ((L.sourceId || L.id) === id) return !!L.enabled
        }
      }
      return false
    },

    /* ---------------- 译名：保存整表 ----------------
     *
     * 只提交调用方传来的那几类，其余分类由后端保持原样（`translations.save` 的约定）。
     * 返回的整表直接替换 state.translations —— namebook 是 getter，替换后会重建，
     * 但 result / regions 都是 markRaw，必须显式 recompute() 才会把新名字铺到视图上。
     */
    async saveTranslations(payload) {
      if (!this.hasBridge) {
        /* 浏览器模式：只在本次会话生效（旧实现同样） */
        this.translations = markRaw(Object.assign({}, this.translations, payload || {}))
        this.rev++
        this.recompute()
        return this.translations
      }
      const res = await call('save_translations', payload || {})
      const table = {}
      Object.keys(res || {}).forEach((k) => { if (k !== 'ok') table[k] = res[k] })
      this.translations = markRaw(table)
      this.rev++
      this.recompute()
      return table
    },

    /* ---------------- 来源与区域数据的增删改 ----------------
     * 这四个动作都会改磁盘上的 region_data，所以一律「先落盘，再整份重载」。
     * 不要在本地打补丁：层的 dupOf / activeRooms / officialAvailable 都是后端装配时
     * 算出来的派生值，前端自己改一遍必然与下次启动不一致。
     */
    async renameSource(sourceId, name) {
      const res = await call('rename_source', sourceId, name)
      if (!res || !res.ok) throw new Error((res && res.error) || '改名失败')
      await this.loadRegions()
      return res
    },

    async deleteLayer(code, layerId) {
      const res = await call('delete_layer', code, layerId)
      if (!res || !res.ok) throw new Error((res && res.error) || '移除失败')
      await this.loadRegions()
      return res
    },

    async deleteRegion(code) {
      const res = await call('delete_region', code)
      if (!res || !res.ok) throw new Error((res && res.error) || '删除失败')
      await this.loadRegions()
      return res
    },

    async deleteSource(sourceId) {
      const res = await call('delete_source', sourceId)
      if (!res || !res.ok) throw new Error((res && res.error) || '删除失败')
      await this.loadRegions()
      return res
    },

    /* 「重复来源：已折叠 / 已显示」—— 与区域表 chips 用同一个 config 键 */
    setHideDupSources(v) {
      this.hideDupSources = !!v
      useConfig().patchUi({ hideDupSources: this.hideDupSources })
    },

    /* 重算每个区域「参与计算的房间并集」。展示用（chips 的房间数、来源计数），
       不参与分母 —— 分母由 regionRoomSets 现算。 */
    _refreshActiveRooms() {
      for (const code of Object.keys(this.regions)) {
        const rd = this.regions[code]
        const active = {}
        const list = []
        ;(rd.layers || []).forEach((L) => {
          if (!L.enabled || L.mapOnly) return
          list.push(L.sourceId || L.id)
          ;(L.rooms || []).forEach((room) => { active[String(room.name).toUpperCase()] = 1 })
        })
        rd.activeRooms = Object.keys(active).length
        rd.activeSources = list
        const sum = this.regionList.find((x) => x.code === code)
        if (sum) {
          sum.activeRooms = rd.activeRooms
          sum.activeSources = list
        }
      }
    },

    /* 手动指定总览统计哪些区域（按角色记）。空列表 = 删掉这个角色的条目。 */
    setRegionPick(list) {
      const slugcat = String(this.selected || '')
      const next = Object.assign({}, this.regionPick)
      const arr = (list || []).map((x) => String(x).toUpperCase()).sort()
      if (arr.length) next[slugcat] = arr
      else delete next[slugcat]
      this.regionPick = markRaw(next)
      useConfig().patchUi({ regionPick: next })
      this.rev++
    },

    /* ---------------- 击杀页 ---------------- */

    setKillsTopN(n) {
      const v = Math.max(1, parseInt(n, 10) || 8)
      this.killsTopN = v
      useConfig().patchUi({ killsTopN: v })
    },

    toggleKillTable() {
      this.killTable = !this.killTable
    },

    selectCampaign(slugcat) {
      this.selected = slugcat
    },

    showError(title, msg, stack) {
      this.error = { title: title || '出错了', msg: msg || '', stack: stack || '' }
      this.staged = 'error'
      this.progress = { stage: '准备中', pct: 0, detail: '—' }
    },

    reset() {
      if (this._parseHandle) this._parseHandle.cancel()
      this._parseHandle = null
      this.result = null
      this.selected = null
      this.file = { name: '—', size: 0 }
      this.staged = 'drop'
      this.error = null
      this.tab = 'overview'
      this.progress = { stage: '准备中', pct: 0, detail: '—' }
    }
  }
})

/* 与旧实现同名的格式化（只在这里用，域层不需要） */
export function formatBytes(n) {
  if (n == null) return '—'
  if (n < 1024) return n + ' B'
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KiB'
  return (n / 1048576).toFixed(2) + ' MiB'
}
