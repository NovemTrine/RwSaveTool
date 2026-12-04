/* 区域数据弹窗的状态机 —— 搜索词、缓存条、来源改名/移除、两种导入流程。
 *
 * 为什么这些不放在视图里：
 *   弹窗会被「来源」按钮、工具栏的「区域数据」、地图页的来源开关三处打开，
 *   而导入流程会在**同一个 `#modal` 里换三次内容**（起名 → 扫描 → 完成）。
 *   状态放在 store 里，换组件、换入口都不会丢；放在 SFC 里则要每处复制一遍。
 *
 * 一条硬约束：**所有改磁盘的动作都必须「先落盘、再整份重载」**。
 * 层的 `dupOf` / `activeRooms` / `officialAvailable` 是后端装配时算出来的派生值，
 * 前端本地打补丁只会和下次启动对不上（旧实现是 `loadRegions().then(render)`，
 * 这里等价地走 session 的四个动作）。
 */

import { defineStore } from 'pinia'
import { call, hasBridge, errorText } from '../api/bridge.js'
import { useUi } from './ui.js'
import { useSession } from './session.js'
import { useRoom } from './room.js'
import { buildRegionCards, regionQuery } from '../domain/regionData.js'

const EMPTY_CACHE = { loading: false, ok: false, bytes: 0, files: 0, limit: 0, error: '' }
const EMPTY_GAME = { loading: false, ok: false, root: '', regionCount: 0, packs: [], error: '' }

export const useRegionData = defineStore('regionData', {
  state: () => ({
    /* 搜索词（旧实现放在 state.regionFilter，只活一次会话 —— 这里同样不持久化） */
    filter: '',
    cache: Object.assign({}, EMPTY_CACHE),
    game: Object.assign({}, EMPTY_GAME),
    /* 来源命名对话框：{ mode, title, sub, value, confirmText, allowEmpty, payload } */
    dialog: null,
    /* 导入流程：{ phase, title, sub, text, items, tone, payload } */
    job: null
  }),

  getters: {
    /* 过滤后的区域卡片（模板直接用） */
    cards(state) {
      const session = useSession()
      void session.rev
      const q = state.filter
      const list = session.regionList || []
      const namebook = session.namebook
      const sources = session.sources || []
      const hideDup = session.hideDupSources !== false
      return buildRegionCards(list, { query: q, namebook, sources, hideDup })
    },

    totalRegions() {
      const session = useSession()
      void session.rev
      return (session.regionList || []).length
    },

    shownRegions() {
      return this.cards.length
    },

    searching(state) {
      return regionQuery(state.filter) !== ''
    }
  },

  actions: {
    /* ---------------- 打开 / 关闭 ---------------- */

    async open() {
      const ui = useUi()
      const session = useSession()
      ui.openModal('region-data', {
        title: '区域数据',
        sub: '导入一次即长期可用 · 只读取模组目录，不写入任何文件'
      })
      /* 旧 openRegionsModal 会先 loadRegions() 再渲染。这里只在"还没有数据"时重载，
         否则每开一次弹窗就要重发 120 个 RPC（约 2.5 MB）。 */
      if (session.hasBridge && !(session.regionList || []).length) {
        try { await session.loadRegions() } catch (err) { /* 读不到就让列表空着 */ }
      }
      this.loadGameHint()
      this.refreshCache()
    },

    setFilter(text) {
      this.filter = String(text || '')
    },

    clearFilter() {
      this.filter = ''
    },

    /* ---------------- 房间渲染缓存 ---------------- */

    async refreshCache() {
      if (!hasBridge()) {
        this.cache = Object.assign({}, EMPTY_CACHE, { ok: false, error: '浏览器预览模式下不可用' })
        return
      }
      this.cache = Object.assign({}, this.cache, { loading: true })
      try {
        const res = await call('room_cache_info')
        if (!res || res.ok === false) {
          this.cache = Object.assign({}, EMPTY_CACHE, { ok: false, error: errorText(res) })
          return
        }
        this.cache = {
          loading: false,
          ok: true,
          bytes: res.bytes || 0,
          files: res.files || 0,
          limit: res.limit || 0,
          error: ''
        }
      } catch (err) {
        this.cache = Object.assign({}, EMPTY_CACHE, { ok: false, error: errorText(err) })
      }
    },

    clearCache() {
      const ui = useUi()
      const files = this.cache.files || 0
      ui.confirm({
        title: '清理房间渲染缓存',
        text: '将删除 ' + files + ' 张已缓存的房间图（只删 _roomcache，不动导入的区域数据）。' +
          '清理后再次打开房间需要重新渲染一次，之后照旧很快。',
        okText: '清理',
        onOk: async () => {
          try {
            const res = await call('room_cache_clear')
            if (!res || res.ok === false) {
              ui.showToast('清理失败：' + errorText(res))
              return
            }
            /* 前端两级缓存一起清：整图 L1 + 放大裁块。当前正显示的这张故意保留
               （见 room.dropCaches 的注释），用户看到的效果是「空间回来了，画面没变」。 */
            useRoom().dropCaches()
            ui.showToast('已清理 ' + (res.removed || 0) + ' 张房间图')
            this.refreshCache()
          } catch (err) {
            ui.showToast('清理失败：' + errorText(err))
          }
        }
      })
    },

    /* ---------------- 游戏目录提示 ---------------- */

    async loadGameHint() {
      if (!hasBridge()) {
        this.game = Object.assign({}, EMPTY_GAME, { ok: false })
        return
      }
      try {
        const info = await call('game_info')
        if (info && info.ok) {
          this.game = {
            loading: false,
            ok: true,
            root: info.root || '',
            regionCount: info.regionCount || 0,
            packs: info.packs || [],
            error: ''
          }
        } else {
          this.game = Object.assign({}, EMPTY_GAME, { ok: false })
        }
      } catch (err) {
        this.game = Object.assign({}, EMPTY_GAME, { ok: false, error: errorText(err) })
      }
    },

    openDataDir() {
      const ui = useUi()
      call('open_data_dir').then((res) => {
        ui.showToast(res && res.ok ? '已打开：' + res.path : ('打开失败：' + ((res && res.error) || '未知')))
      }).catch(() => ui.showToast('浏览器模式不支持'))
    },

    /* ---------------- 来源管理 ---------------- */

    /* 起名对话框。rename 与 import 共用一套 UI（旧实现就是 `askSourceName` 一个函数）。 */
    askSourceName(opts) {
      const o = opts || {}
      const ui = useUi()
      this.dialog = {
        mode: o.mode || 'import',
        title: o.title || '来源名称',
        sub: o.sub || '',
        value: o.value || '',
        confirmText: o.confirmText || '确定',
        allowEmpty: o.allowEmpty !== false,
        payload: o.payload || {}
      }
      ui.openModal('source-name', {
        title: this.dialog.title,
        sub: this.dialog.sub,
        narrow: true
      })
    },

    closeSourceDialog() {
      this.dialog = null
      useUi().closeModal()
      /* 取消导入 = 回到区域数据列表（旧实现是直接 closeModal，再开一次才回来；
         这里回到列表更符合"我只是点错了"的预期，且不改变任何数据）。 */
      if (this.job) this.job = null
      this.open()
    },

    renameLayer(sourceId, current) {
      this.askSourceName({
        mode: 'rename',
        title: '重命名来源',
        sub: '只改显示名称，不影响已经导入的数据',
        value: current || '',
        confirmText: '保存',
        allowEmpty: false,
        payload: { sourceId }
      })
    },

    /* 对话框点「确定」。抛出/吞掉的错误一律 toast 出来 —— 失败静默等于按钮坏了。 */
    async confirmSourceName(name) {
      const ui = useUi()
      const session = useSession()
      const d = this.dialog
      if (!d) return
      const value = String(name || '').trim()
      if (!d.allowEmpty && !value) {
        ui.showToast('请填写来源名称')
        return
      }
      this.dialog = null

      if (d.mode === 'rename') {
        ui.closeModal()
        try {
          await session.renameSource(d.payload.sourceId, value)
          ui.showToast('已改名为「' + value + '」')
        } catch (err) {
          ui.showToast('改名失败：' + errorText(err))
        }
        this.open()
        return
      }

      this.beginModScan(value)
    },

    /* ---------------- 导入：模组目录 ---------------- */

    beginModImport() {
      if (!hasBridge()) {
        useUi().showToast('浏览器模式不支持导入本地目录')
        return
      }
      this.askSourceName({
        mode: 'import',
        title: '导入模组区域数据',
        sub: '先给这份数据起来源名，再选模组目录',
        confirmText: '选择模组目录…',
        value: ''
      })
    },

    async beginModScan(sourceName) {
      const ui = useUi()
      this.job = {
        phase: 'scan',
        title: '导入模组目录',
        sub: '正在扫描…',
        text: '扫描模组目录中…',
        items: [],
        payload: { name: sourceName || '' }
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      try {
        const res = await call('pick_mod_dir', sourceName || null)
        this.afterModImport(res, sourceName || '')
      } catch (err) {
        this.fail(errText(err))
      }
    },

    afterModImport(res, sourceName) {
      const ui = useUi()
      if (!res || res.canceled) {
        /* 取消选目录 = 什么也没发生，回到列表 */
        this.job = null
        this.open()
        return
      }
      if (res.needConfirm) {
        this.job = {
          phase: 'confirm',
          title: '确认覆盖',
          sub: '新数据明显少于现有数据',
          text: '可能是导错了文件或是不完整的版本。',
          tone: 'warn',
          items: (res.shrink || []).map((s) => s.code + '：现有 ' + s.old + ' 间 → 新数据 ' + s.new + ' 间'),
          payload: { name: sourceName, path: res.path, force: true }
        }
        ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
        return
      }
      if (!res.ok) {
        const failed = (res.failed || []).map((f) => f.code + '：' + f.error)
        this.job = {
          phase: 'error',
          title: '导入失败',
          sub: '',
          text: failed.length ? '' : (res.error || '未知错误'),
          tone: 'bad',
          items: failed,
          payload: null
        }
        ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
        return
      }

      const saved = res.saved || []
      this.job = {
        phase: 'done',
        title: '导入完成',
        sub: (res.mods || []).map((m) => m.name + (m.version ? ' v' + m.version : '')).join('、') +
          ' · 只读扫描，未修改模组目录',
        text: res.sourceName ? ('来源「' + res.sourceName + '」') : '已写入缓存',
        tone: 'ok',
        items: saved.map((s) => {
          const st = s.stats || {}
          return s.code + ' · 房间 ' + (st.rooms || 0) + ' · 庇护所 ' + (st.shelters || 0) +
            ' · 大门 ' + (st.gates || 0) + (st.partial ? ' · 仅地图（无 world 文件，不参与分母）' : '')
        }),
        warnings: res.warnings || [],
        payload: null
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      this.reloadAfterImport()
    },

    /* 覆盖确认后重试（走 import_mod_path，不再弹目录框） */
    async forceModImport() {
      const ui = useUi()
      const p = (this.job && this.job.payload) || {}
      if (!p.path) return
      this.job = {
        phase: 'scan',
        title: '导入模组目录',
        sub: '正在扫描…',
        text: '扫描中…',
        items: [],
        payload: p
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      try {
        const res = await call('import_mod_path', p.path, true, p.name || null)
        this.afterModImport(res, p.name || '')
      } catch (err) {
        this.fail(errorText(err))
      }
    },

    /* ---------------- 导入：游戏原版 ---------------- */

    async beginOfficialImport() {
      const ui = useUi()
      if (!hasBridge()) {
        ui.showToast('浏览器模式不支持导入本地目录')
        return
      }
      this.job = {
        phase: 'scan',
        title: '导入游戏原版数据',
        sub: '正在扫描游戏目录…',
        text: '从游戏本体读取原版 / DLC 区域数据（只读）…',
        items: [],
        payload: {}
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      try {
        const res = await call('import_official_path', null, false)
        this.afterOfficialImport(res)
      } catch (err) {
        this.fail(errorText(err))
      }
    },

    afterOfficialImport(res) {
      const ui = useUi()
      if (!res || res.canceled) {
        this.job = null
        this.open()
        return
      }
      if (res.needConfirm) {
        this.job = {
          phase: 'confirm-official',
          title: '确认覆盖',
          sub: '官方数据明显少于已导入数据',
          text: '可能是导错了文件或是不完整的版本。',
          tone: 'warn',
          items: (res.shrink || []).map((s) => s.code + '：现有 ' + s.old + ' 间 → 新数据 ' + s.new + ' 间'),
          payload: {}
        }
        ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
        return
      }
      if (!res || !res.ok) {
        /* 没找到游戏目录：给一个手动指定的入口（旧实现同样） */
        this.job = {
          phase: 'no-game',
          title: '没找到游戏目录',
          sub: (res && res.error) || '',
          text: '请手动指定雨世界安装目录（含 RainWorld_Data 文件夹那一层）。',
          tone: 'warn',
          items: [],
          payload: {}
        }
        ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
        return
      }
      this.officialDone(res)
    },

    async forceOfficialImport() {
      const ui = useUi()
      this.job = {
        phase: 'scan', title: '导入游戏原版数据', sub: '正在扫描游戏目录…',
        text: '读取中…', items: [], payload: {}
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      try {
        const res = await call('import_official_path', null, true)
        this.afterOfficialImport(res)
      } catch (err) {
        this.fail(errorText(err))
      }
    },

    async pickGameDir() {
      const ui = useUi()
      try {
        const r = await call('pick_game_dir')
        if (r && r.canceled) return
        if (!r || !r.ok) {
          ui.showToast((r && r.error) || '目录无效')
          return
        }
        /* pick_game_dir 会写 gamePath，然后照常走一次导入 */
        this.beginOfficialImport()
      } catch (err) {
        ui.showToast(errorText(err))
      }
    },

    officialDone(res) {
      const ui = useUi()
      const saved = res.saved || []
      const byPack = {}
      saved.forEach((item) => {
        const pack = item.label || '官方'
        byPack[pack] = (byPack[pack] || 0) + 1
      })
      this.job = {
        phase: 'done-official',
        title: '官方数据已导入',
        sub: (res.root || '') + ' · 共 ' + saved.length + ' 个区域',
        text: '这些数据作为源文件层保存；模组附加的房间会作为独立层叠加，不会覆盖它们。',
        tone: 'ok',
        items: Object.keys(byPack).map((k) => k + ' ' + byPack[k] + ' 区'),
        warnings: res.warnings || [],
        payload: null
      }
      ui.openModal('region-import', { title: this.job.title, sub: this.job.sub, narrow: true })
      this.reloadAfterImport()
    },

    fail(message) {
      this.job = {
        phase: 'error', title: '导入失败', sub: '', text: String(message || '未知错误'),
        tone: 'bad', items: [], payload: null
      }
      useUi().openModal('region-import', { title: this.job.title, sub: '', narrow: true })
    },

    /* 导入完成后：重载区域数据并回到列表页（旧实现 `loadRegions()` + `openRegionsModal()`） */
    async reloadAfterImport() {
      const session = useSession()
      try { await session.loadRegions() } catch (err) { /* 列表空着也比卡住好 */ }
    },

    finishImport() {
      this.job = null
      this.open()
    },

    /* ---------------- 删除 ---------------- */

    removeLayer(code, layerId) {
      const ui = useUi()
      const session = useSession()
      ui.confirm({
        title: '移除来源层',
        text: '只移除 ' + code + ' 的这一个来源层？（不影响模组目录与存档）',
        okText: '移除',
        onOk: async () => {
          try {
            await session.deleteLayer(code, layerId)
            ui.showToast('已移除该来源层')
          } catch (err) {
            ui.showToast('移除失败：' + errorText(err))
          }
        }
      })
    },

    removeRegion(code) {
      const ui = useUi()
      const session = useSession()
      ui.confirm({
        title: '移除区域数据',
        text: '删除区域 ' + code + ' 的导入数据？（不影响模组目录与存档）',
        okText: '移除全部',
        onOk: async () => {
          try {
            await session.deleteRegion(code)
            ui.showToast('已删除 ' + code)
          } catch (err) {
            ui.showToast('删除失败：' + errorText(err))
          }
        }
      })
    },

    /* 清来源：模组数据是按区域存的，一个模组常散在几十个层里。
     * 先算影响面给人看，确认后跨区域一次清干净（旧实现同样先 preview）。 */
    clearSource(sourceId, name) {
      const ui = useUi()
      const session = useSession()
      call('preview_source_delete', sourceId).then((res) => {
        if (!res || !res.ok) {
          ui.showToast((res && res.error) || '预览失败')
          return
        }
        const regs = (res.regions || []).map((x) => x.code)
        let msg = '删除来源「' + (name || sourceId) + '」的全部数据？区域 ' +
          (res.regions || []).length + ' 个 · 层 ' + res.layerCount + ' 个 · 房间 ' +
          res.roomCount + ' 间。其它层里指向这些房间的邻居/出口会一并清掉。'
        if ((res.emptyRegions || []).length) {
          msg += '以下区域会被删空并整份移除：' + res.emptyRegions.join(' / ') + '。'
        }
        void regs
        ui.confirm({
          title: '清空来源',
          text: msg,
          okText: '删除来源',
          onOk: async () => {
            try {
              const r2 = await session.deleteSource(sourceId)
              ui.showToast('已删除 ' + (r2.layers || 0) + ' 层 / ' + (r2.rooms || 0) + ' 间房' +
                (r2.refs ? '，清理引用 ' + r2.refs + ' 处' : ''))
            } catch (err) {
              ui.showToast('删除失败：' + errorText(err))
            }
          }
        })
      }).catch((err) => ui.showToast('预览失败：' + errorText(err)))
    }
  }
})
