/* 区域地图人工编辑器（P2）的会话状态。
 *
 * 这一层只回答四个问题：**现在编辑哪一区 / 人工数据是什么 / 画面长什么样 / 改完怎么落盘**。
 * 鼠标手感（平移、吸附、拖动预览）全在 `MapEditor.vue` 里 —— 那些是几何与事件，进 store
 * 只会让每一次 mousemove 都过一个 action。
 *
 * 四条必须守住的约定
 * ------------------
 *
 * 1. **本地真值 = 用户层**，不是合并层。`editmap_get` 回来的 `rooms` 是"随包 + 用户"
 *    合并后的结果；拿它当本地状态再整份写回，会把随包层的条目复制进用户层，之后
 *    随包层更新就再也透不过来（用户层赢）。所以本地只持有 `user`（本机用户层），
 *    保存时按 `userRooms` 与 `savedRooms` 的差集发增量，删掉的发 `null`。
 *
 * 2. **每次提交都真写盘**。拖动松手 → 写文件 → 重画 SVG（GW 约 70 ms）。不这么做的话
 *    连线不会跟着走（连线由后端按矩形现算），而且一崩就丢。代价是每落一次多一次写盘，
 *    文件几十条记录，可以忽略。
 *
 * 3. **编辑态取图要 `editShowAll`**。编辑器必须看见**所有**房间，包括被勾掉的：
 *    否则勾掉一间之后它就再也不在布局里，点不回来了。所以这里永远传
 *    `{ hide: [], editShowAll: true }`，显隐只当样式（`.rm.is-hidden`）。
 *
 * 4. **不用 `pin`**。编辑器是所见即所得：拖动只挪这一间，其余房间不跟着跳。
 *    `pin`（钉住 + 邻居重排）留给"整理"这种显式动作，P2 还没接。
 */

import { defineStore } from 'pinia'
import { markRaw } from 'vue'

import { useMap } from './map.js'
import { useConfig } from './config.js'
import { useUi } from './ui.js'
import { regmapMap, regmapSvg } from '../api/regmap.js'
import { editmapGet, editmapPut, editmapDrop } from '../api/editmap.js'
import { bgMapOf } from '../domain/mapPalette.js'

const UNDO_MAX = 60

/* 串行化写盘：连续拖动时后一次提交必须等前一次写完，
   否则两次 `editmap_put` 的增量会互相覆盖（读-改-写竞态）。 */
let chain = Promise.resolve()
let renderSeq = 0

function clone(v) {
  return JSON.parse(JSON.stringify(v || {}))
}

function r3(v) {
  const n = Number(v)
  return isFinite(n) ? Math.round(n * 1000) / 1000 : 0
}

export const useEditMap = defineStore('editmap', {
  state: () => ({
    active: false,
    loading: false,
    error: '',
    busy: '',

    code: '',
    role: '',
    title: '',

    /* 画面 */
    svg: '',
    seq: 0,
    w: 0,
    h: 0,
    keepView: false,
    scale: 0,          // 布局单位 → SVG 像素
    nodes: [],         // [{name,x,y,w,h}]（含人工坐标的**当前**位置）
    nodeMap: {},       // 同名索引，吸附用

    /* 人工数据（用户层真值） */
    userRooms: {},     // {房号: {x,y,hidden}}
    savedRooms: {},    // 上次写盘后的快照，用来算增量
    hiddenList: [],    // 服务端合并后的"不显示"名单（随包层也可能隐）
    items: [],
    grid: 1,

    /* 来源与诊断 */
    layers: { bundled: 0, user: 0 },
    files: [],
    orphans: [],
    disabled: false,

    /* 交互 */
    selected: '',
    dirty: false,
    touched: false,
    saving: false,
    overlaps: 0,
    editedCount: 0,
    undo: [],
    redo: []
  }),

  getters: {
    /* 给舞台贴 class 用：`{房号: true}` */
    hiddenSet(state) {
      const out = {}
      for (let i = 0; i < state.hiddenList.length; i++) out[state.hiddenList[i]] = true
      return out
    },
    roomNames(state) {
      return state.nodes.map((n) => n.name)
    },
    canUndo: (state) => state.undo.length > 0,
    canRedo: (state) => state.redo.length > 0,
    /* 「已改」= 本机用户层里对这间房有记录 */
    isEdited(state) {
      return (name) => {
        const k = String(name || '').toUpperCase()
        return !!state.userRooms[k]
      }
    }
  },

  actions: {
    /* ---------------- 打开 / 关闭 ---------------- */

    async open() {
      const map = useMap()
      if (!map.code) return false
      this.active = true
      this.code = map.code
      this.role = map.slugcat || ''
      this.title = map.code
      this.error = ''
      this.selected = ''
      this.undo = []
      this.redo = []
      this.userRooms = {}
      this.savedRooms = {}
      const ok = await this.load()
      if (ok) await this.render(true)
      return ok
    },

    close() {
      const map = useMap()
      const had = this.touched
      this.active = false
      this.seq = 0
      this.svg = ''
      this.nodes = []
      this.nodeMap = {}
      this.selected = ''
      this.touched = false
      /* 退出后普通地图**必须**重取一次，不能只在 dirty 时重取：
         `dirty` 在每次提交落盘后就清零了（改动是即时的），按它判断会让
         "保存完就退出"变成一次空操作 —— 被勾掉的房间还画在图上（实测踩到）。 */
      if (map.isOpen && map.code === this.code) map.reloadGeometry(true)
      this.dirty = false
      return had
    },

    /* ---------------- 读 ---------------- */

    async load() {
      const ui = useUi()
      this.loading = true
      this.error = ''
      let r = null
      try {
        r = await editmapGet(this.code, this.role)
      } catch (err) {
        this.loading = false
        this.error = '读不到编辑数据（后端没起来？）'
        return false
      }
      if (!r || !r.ok) {
        this.loading = false
        this.error = '读不到编辑数据：' + ((r && (r.error || r.detail)) || '未知错误')
        return false
      }
      this.grid = Number(r.grid) > 0 ? Number(r.grid) : 1
      this.hiddenList = (r.hidden || []).slice()
      this.items = r.items || []
      this.layers = r.layers || { bundled: 0, user: 0 }
      this.files = r.files || []
      this.orphans = r.orphans || []
      this.disabled = !!r.disabled
      this.userRooms = clone(r.user || {})
      this.savedRooms = clone(r.user || {})
      this.dirty = false
      if (this.disabled) {
        ui.showToast('设置里勾了「只用算法地图」，编辑器改动暂时不会生效')
      }
      return true
    },

    /* 取图：几何 + SVG 一次一对。两个调用共用一个 layout key，各自吃缓存。 */
    async render(keepView) {
      const map = useMap()
      const cfg = useConfig()
      const mine = ++renderSeq
      this.loading = true

      const opts = { hide: [], editShowAll: true }
      if (map.engine) opts.engine = map.engine
      const bg = bgMapOf(cfg.getUi('regmapBgOverride', {}), this.code)
      if (Object.keys(bg).length) opts.bg = bg

      let g = null
      let s = null
      try {
        g = await regmapMap(this.code, this.role, opts)
        s = await regmapSvg({
          code: this.code,
          slugcat: this.role,
          opts,
          width: 2400,
          density: 2,
          curve: map.curveOverride || map.curve,
          anno: map.anno
        })
      } catch (err) {
        if (mine !== renderSeq) return false
        this.loading = false
        this.error = '取图失败（桥接调用出错）'
        return false
      }
      if (mine !== renderSeq || !this.active) return false

      if (!g || !g.ok || !s || !s.ok) {
        this.loading = false
        this.error = '这个区域算不出来：' +
          ((s && (s.error || s.detail)) || (g && (g.error || g.detail)) || '未知错误')
        return false
      }

      const nodes = (g.nodes || []).map((n) => ({
        name: String(n.name || '').toUpperCase(),
        label: n.name,
        x: Number(n.x) || 0,
        y: Number(n.y) || 0,
        w: Number(n.w) || 0,
        h: Number(n.h) || 0
      }))
      const idx = {}
      nodes.forEach((n) => { idx[n.name] = n })
      this.nodes = markRaw(nodes)
      this.nodeMap = markRaw(idx)
      this.svg = s.svg
      this.w = s.w
      this.h = s.h
      this.scale = Number(s.scale) || 0
      this.overlaps = this._overlaps(nodes)
      this.editedCount = Object.keys(this.userRooms).length
      this.keepView = !!keepView
      this.seq++
      this.loading = false
      return true
    },

    /* 重叠对数（只报数，不修）。138 间的 O(n²) 是 9k 次比较，可以在每次重画时算。 */
    _overlaps(nodes) {
      const eps = 0.02
      let count = 0
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i]
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j]
          if (Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > eps &&
              Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > eps) count++
        }
      }
      return count
    },

    /* ---------------- 写 ---------------- */

    _snapshot() {
      return { rooms: clone(this.userRooms), grid: this.grid }
    },

    _pushUndo() {
      this.undo.push(this._snapshot())
      if (this.undo.length > UNDO_MAX) this.undo.shift()
      this.redo = []
    },

    /* 把本地用户层与"上次写盘的样子"做差，只发变了的；删掉的发 null。 */
    _patch() {
      const patch = {}
      const names = new Set(Object.keys(this.userRooms).concat(Object.keys(this.savedRooms)))
      names.forEach((nm) => {
        const now = this.userRooms[nm]
        const was = this.savedRooms[nm]
        if (!now) { patch[nm] = null; return }
        const same = was &&
          Number(was.x) === Number(now.x) && Number(was.y) === Number(now.y) &&
          !!was.hidden === !!now.hidden &&
          ('x' in was) === ('x' in now)
        if (!same) patch[nm] = Object.assign({}, now)
      })
      return patch
    },

    async commit() {
      const ui = useUi()
      const patch = this._patch()
      if (!Object.keys(patch).length) return true

      this.saving = true
      const run = () => editmapPut(this.code, this.role, { rooms: patch, grid: this.grid })
      chain = chain.then(run, run)
      let res = null
      try {
        res = await chain
      } catch (err) {
        res = { ok: false, error: 'bridge_failed' }
      }
      this.saving = false
      if (!res || !res.ok) {
        ui.showToast('保存失败，改动还在内存里，别关窗口')
        this.error = '保存失败：' + ((res && (res.error || res.detail)) || '未知错误')
        return false
      }
      this.savedRooms = clone(this.userRooms)
      this.hiddenList = (res.hidden || []).slice()
      this.orphans = res.orphans || []
      this.dirty = false
      this.touched = true
      /* 落盘后重取一次图：连线由后端按矩形现算，不重画就还是旧线头。 */
      await this.render(true)
      return true
    },

    /* ---------------- 编辑动作 ---------------- */

    setSelected(name) {
      this.selected = String(name || '').toUpperCase()
    },

    /* 拖动落点：`x / y` 是**布局单位**的左上角，已经吸附过。 */
    async moveRoom(name, x, y) {
      const nm = String(name || '').toUpperCase()
      if (!nm) return false
      const rec = Object.assign({}, this.userRooms[nm] || {})
      rec.x = r3(x)
      rec.y = r3(y)
      /* 拖一间被隐掉的房间（编辑器里它照样可见）= 用户想让它回到图上 */
      if (this.hiddenSet[nm]) rec.hidden = false
      else delete rec.hidden
      this._pushUndo()
      this.userRooms[nm] = rec
      this.dirty = true
      return this.commit()
    },

    async toggleHidden(name) {
      const nm = String(name || '').toUpperCase()
      if (!nm) return false
      const on = !this.hiddenSet[nm]
      const rec = Object.assign({}, this.userRooms[nm] || {})
      if (on) {
        rec.hidden = true
        delete rec.x
        delete rec.y
      } else {
        rec.hidden = false
      }
      this._pushUndo()
      this.userRooms[nm] = rec
      this.dirty = true
      return this.commit()
    },

    /* 单间还原：删掉本机记录 → 回到随包层 / 算法位置。 */
    async resetRoom(name) {
      const nm = String(name || '').toUpperCase()
      if (!this.userRooms[nm]) return false
      this._pushUndo()
      delete this.userRooms[nm]
      this.dirty = true
      return this.commit()
    },

    async undoStep() {
      if (!this.undo.length) return false
      this.redo.push(this._snapshot())
      const s = this.undo.pop()
      this.userRooms = s.rooms
      this.grid = s.grid
      this.dirty = true
      return this.commit()
    },

    async redoStep() {
      if (!this.redo.length) return false
      this.undo.push(this._snapshot())
      const s = this.redo.pop()
      this.userRooms = s.rooms
      this.grid = s.grid
      this.dirty = true
      return this.commit()
    },

    /* 网格：只影响之后的拖动，**不重排已存坐标**（改一次密度整张图就跳一次太糟）。 */
    setGrid(v) {
      const n = Number(v)
      if (!(n > 0.05 && n <= 50)) return false
      this.grid = n
      return true
    },

    /* 丢掉本机对这一区的全部编辑（回随包层 / 算法）。 */
    async resetAll() {
      const ui = useUi()
      this._pushUndo()
      let res = null
      try {
        res = await editmapDrop(this.code, this.role)
      } catch (err) {
        res = { ok: false }
      }
      if (!res || !res.ok) {
        ui.showToast('还原失败')
        return false
      }
      this.userRooms = {}
      this.savedRooms = {}
      this.dirty = false
      await this.load()
      await this.render(true)
      ui.showToast('已还原为算法/随包层的地图')
      return true
    },

    /* 显式「保存」：已经没有待写的增量时，就只做一次确认与诊断。 */
    async save() {
      const ui = useUi()
      const ok = await this.commit()
      if (!ok) return false
      const parts = [Object.keys(this.userRooms).length + ' 间人工坐标']
      if (this.hiddenList.length) parts.push(this.hiddenList.length + ' 间不显示')
      if (this.overlaps) parts.push('仍有 ' + this.overlaps + ' 处重叠')
      ui.showToast('已保存 · ' + parts.join(' · '))
      return true
    }
  }
})
