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
import {
  editmapGet, editmapPut, editmapDrop, editmapCommitDraft, editmapDropDraft
} from '../api/editmap.js'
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
    origin: [0, 0],    // 换算的另一半：svg = pad + (layout - origin) * scale
    pad: 0,
    curve: {},         // 本次渲染实际生效的曲线参数（拖动时按同一套重算）
    nodes: [],         // [{name,x,y,w,h}]（含人工坐标的**当前**位置）
    nodeMap: {},       // 同名索引，吸附用

    /* 人工数据（用户层真值） */
    userRooms: {},     // {房号: {x,y,hidden}}
    savedRooms: {},    // 上次写盘后的快照，用来算增量
    /* 草稿（P3）：编辑期间只写 `<CODE>.draft.json`，退出时才决定要不要落正式文件。
       `hasDraft` 只表示"磁盘上有草稿"，用来在打开时提示"恢复上次改动"。 */
    hasDraft: false,
    hiddenList: [],    // 服务端合并后的"不显示"名单（随包层也可能隐）
    /* 文本框 / 子区域地名（P3）。`items` 是**合并层**（随包 + 本机），渲染用的就是它；
       `savedItems` 是上次写盘后的快照，用来算增量；`bundledItems` 是本机删不掉的
       那几条（来自随包层 —— 增量层没有"删除随包条目"的表达）。 */
    items: [],
    savedItems: [],
    bundledItems: [],
    selectedItem: '',
    itemWarn: [],      // 自动落位没找到空位的 id（后端算的，只提示）
    itemsHidden: 0,    // 锚房间不在图上的条数
    grid: 1,

    /* 来源与诊断 */
    layers: { bundled: 0, user: 0 },
    files: [],
    orphans: [],
    disabled: false,

    /* 交互 */
    /* 当前工具（B2）。放 store 里而不是组件里：回归脚本要能同步读到，
       读 DOM 的 class 会慢一帧（Vue 的更新是异步的）。 */
    tool: 'move',
    selected: '',
    /* 多选（B2）：`selected` 仍是"主选中"（侧栏详情、单间还原都吃它），
       这里存整个选区。单选时两者一致，所以老断言 `selected` 不受影响。 */
    selection: [],
    dirty: false,
    touched: false,
    saving: false,
    /* 写盘次数（回归用）：批量拖动应该只 +1，不是每间 +1 */
    commits: 0,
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
    selCount: (state) => state.selection.length,
    selSet(state) {
      const out = {}
      for (let i = 0; i < state.selection.length; i++) out[state.selection[i]] = true
      return out
    },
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
      this.items = []
      this.savedItems = []
      this.bundledItems = []
      this.selectedItem = ''
      this.itemWarn = []
      this.itemsHidden = 0
      const ok = await this.load()
      if (ok) await this.render(true)
      return ok
    },

    /* 退出编辑器（会先问"保存吗"）。返回 `true` = 真的退出了。 */
    async exit() {
      const ui = useUi()
      if (!this.active) return true
      /* 没有任何改动：不打扰。`hasDraft` 为真说明磁盘上还躺着上次的草稿，
         那必须问 —— 否则"打开看一眼再退出"会把上次的改动悄悄带进正式层。 */
      if (!this.dirty && !this.hasDraft) {
        this._closeNow()
        return true
      }
      return new Promise((resolve) => {
        ui.confirm({
          title: '保存这次编辑吗？',
          text: '「保存」写入本机编辑文件；「不保存」丢弃这次的全部改动'
            + '（房间位置、显隐、文本框与地名），回到打开编辑器之前的样子。',
          okText: '保存',
          skipText: '不保存',
          cancelText: '继续编辑',
          onOk: () => { this._saveAndExit().then((ok) => { if (ok) resolve(true) }) },
          onSkip: () => { this._discardAndExit().then(() => resolve(true)) },
          onCancel: () => resolve(false)
        })
      })
    },

    async _saveAndExit() {
      const ui = useUi()
      const ok = await this.commit()
      if (!ok) {
        /* 写草稿失败：**不退出**。让人带着"以为存上了"的记忆关掉编辑器是最坏的结果。 */
        ui.showToast('保存失败，没有退出；改动还在编辑器里')
        return false
      }
      const res = await editmapCommitDraft(this.code, this.role)
      if (!res || !res.ok) {
        ui.showToast('写入编辑文件失败：' + ((res && (res.error || res.detail)) || '未知错误'))
        return false
      }
      this.hasDraft = false
      this.savedRooms = clone(this.userRooms)
      this.savedItems = clone(this.items)
      this._closeNow()
      ui.showToast('已保存')
      return true
    },

    async _discardAndExit() {
      const ui = useUi()
      const res = await editmapDropDraft(this.code, this.role)
      if (!res || !res.ok) {
        ui.showToast('丢弃草稿失败：' + ((res && (res.error || res.detail)) || '未知错误'))
        return false
      }
      this.hasDraft = false
      this.userRooms = {}
      this.savedRooms = {}
      this.items = []
      this.savedItems = []
      this.dirty = false
      this._closeNow()
      ui.showToast('已丢弃这次编辑')
      return true
    },

    /* 真正的收尾（不问、不写盘）。卸载时用它 —— 那时候弹窗已经来不及交互了。 */
    _closeNow() {
      const map = useMap()
      const had = this.touched
      this.active = false
      this.seq = 0
      this.svg = ''
      this.nodes = []
      this.nodeMap = {}
      this.selected = ''
      this.selection = []
      this.selectedItem = ''
      this.touched = false
      /* 退出后普通地图**必须**重取一次，不能只在 dirty 时重取：
         `dirty` 在每次提交后就清零了（改动即时写进草稿），按它判断会让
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
      this.items = clone(r.items || [])   // 深拷贝：下面要就地改条目
      this.savedItems = clone(this.items)
      this.bundledItems = (r.bundledItems || []).slice()
      this.layers = r.layers || { bundled: 0, user: 0 }
      this.files = r.files || []
      this.orphans = r.orphans || []
      this.disabled = !!r.disabled
      this.userRooms = clone(r.user || {})
      this.savedRooms = clone(r.user || {})
      this.savedItems = clone(r.userItems || this.items)
      this.hasDraft = !!r.draft
      this.dirty = false
      if (this.disabled) {
        ui.showToast('设置里勾了「只用算法地图」，编辑器改动暂时不会生效')
      } else if (this.hasDraft) {
        /* 上次没在退出时做选择（关窗口 / 崩溃）。改动还在草稿里，直接接着用 ——
           比弹一个"要不要恢复"更少打扰，而且用户随时能在退出时选择丢弃。 */
        ui.showToast('已恢复上次未保存的改动（退出时可选择保存或丢弃）')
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
        h: Number(n.h) || 0,
        /* 子区域名（P3）：加地名时按它挑默认锚房间，「子区域」下拉也用它去重。
           没有子区域数据的区（如 GW）这里是空串 —— 那时侧栏只给「+ 文本框」。 */
        sub: String((n.anno && n.anno.sub) || '')
      }))
      const idx = {}
      nodes.forEach((n) => { idx[n.name] = n })
      this.nodes = markRaw(nodes)
      this.nodeMap = markRaw(idx)
      this.svg = s.svg
      this.w = s.w
      this.h = s.h
      this.scale = Number(s.scale) || 0
      this.origin = Array.isArray(s.origin) ? s.origin : [0, 0]
      this.pad = Number(s.pad) || 0
      this.curve = s.curve || {}
      this.itemWarn = (s.itemWarn || []).slice()
      this.itemsHidden = Number(s.itemsHidden) || 0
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
      return { rooms: clone(this.userRooms), items: clone(this.items), grid: this.grid }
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

    /* items 的增量：`{id: {...} | null}`。与 rooms 同一套思路 ——
       用户层只留"本机改过的那几条"，整份发送会把随包层的条目复制进用户层。 */
    _itemsPatch() {
      const now = {}
      this.items.forEach((it) => { if (it && it.id) now[String(it.id)] = it })
      const out = {}
      let any = false
      const ids = new Set(Object.keys(now).concat(this.savedItems.map((x) => String(x && x.id))))
      ids.forEach((id) => {
        if (!id) return
        const a = now[id]
        const b = this.savedItems.find((x) => String(x && x.id) === id)
        if (!a) { out[id] = null; any = true; return }
        /* 逐字段比：拖动只改 dx/dy，不该因为一次重排把整条都重发 ——
           它们最后都会落盘，但"没变就不发"能让 items 的增量仍然只含真改动。 */
        if (!b || JSON.stringify(a) !== JSON.stringify(b)) { out[id] = Object.assign({}, a); any = true }
      })
      return any ? out : null
    },

    async commit() {
      const ui = useUi()
      const patch = this._patch()
      const its = this._itemsPatch()
      if (!Object.keys(patch).length && !its) return true

      const payload = { rooms: patch, grid: this.grid }
      if (its) payload.items = its
      this.saving = true
      /* **写草稿**（P3）：正式文件在整个编辑过程中一个字节都不动。
         退出时 `exit()` 会问"保存吗"，保存才 `commitDraft()` 落正式文件。 */
      const run = () => editmapPut(this.code, this.role, payload, true)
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
      this.commits++
      this.hasDraft = true
      this.savedRooms = clone(this.userRooms)
      this.savedItems = clone(this.items)
      this.hiddenList = (res.hidden || []).slice()
      this.orphans = res.orphans || []
      this.dirty = false
      this.touched = true
      /* 落盘后重取一次图：连线由后端按矩形现算，不重画就还是旧线头。 */
      await this.render(true)
      return true
    },

    /* ---------------- 编辑动作 ---------------- */

    /* 当前工具（B2 / P3）。四个都在用了，别再加"还没做的就先挡住"那种分支 ——
       挡住的代价是快捷键按下去毫无反应，比给一句提示更糟。 */
    setTool(id) {
      const ok = ['move', 'marquee', 'text', 'hand']
      if (ok.indexOf(String(id)) < 0) return false
      this.tool = String(id)
      return true
    },

    /* 单选：`mode` 用来配合 Shift / Alt（B2 的选框与清单都用它）
       - 'add'    追加
       - 'sub'    减选
       - 其它     替换
       `selected` 始终指向"最后点的那一间"，选区为空时清空。 */
    setSelected(name, mode) {
      const nm = String(name || '').toUpperCase()
      /* 选房间就放下文字选中：两边都高亮时，右栏两处属性同时亮着，
         Delete 删谁说不清（门禁里也查不到这种"看起来都对"的歧义）。 */
      this.selectedItem = ''
      if (!nm) {
        this.selected = ''
        this.selection = []
        return
      }
      const cur = this.selection.slice()
      const at = cur.indexOf(nm)
      if (mode === 'add') {
        if (at < 0) cur.push(nm)
      } else if (mode === 'sub') {
        if (at >= 0) cur.splice(at, 1)
        if (this.selected === nm) this.selected = cur.length ? cur[cur.length - 1] : ''
        this.selection = cur
        return
      } else {
        this.selection = [nm]
        this.selected = nm
        return
      }
      this.selection = cur
      this.selected = nm
    },

    /* 整批替换选区（选框用：一次给全量，避免逐间 toggle） */
    selectMany(list, mode) {
      this.selectedItem = ''
      const names = []
      ;(list || []).forEach((x) => {
        const nm = String(x || '').toUpperCase()
        if (nm && names.indexOf(nm) < 0) names.push(nm)
      })
      if (mode === 'add' || mode === 'sub') {
        const cur = this.selection.slice()
        if (mode === 'add') {
          names.forEach((nm) => { if (cur.indexOf(nm) < 0) cur.push(nm) })
        } else {
          const drop = {}
          names.forEach((nm) => { drop[nm] = true })
          for (let i = cur.length - 1; i >= 0; i--) if (drop[cur[i]]) cur.splice(i, 1)
        }
        this.selection = cur
        this.selected = cur.length ? cur[cur.length - 1] : ''
        return cur.length
      }
      this.selection = names
      this.selected = names.length ? names[names.length - 1] : ''
      return names.length
    },

    /* 批量摆位：`pos = {房号: {x, y}}`（布局单位）。**一次** pushUndo + **一次** commit —
       写盘与重画都只做一遍，几十间房也是 70–110 ms。 */
    async applyPositions(pos) {
      const keys = Object.keys(pos || {})
      if (!keys.length) return false
      this._pushUndo()
      keys.forEach((k) => {
        const nm = String(k || '').toUpperCase()
        const p = pos[k] || {}
        const rec = Object.assign({}, this.userRooms[nm] || {})
        if (Number.isFinite(Number(p.x))) rec.x = r3(p.x)
        if (Number.isFinite(Number(p.y))) rec.y = r3(p.y)
        /* 拖动被隐掉的房间 = 用户想让它回到图上（与 moveRoom 同一约定） */
        if (rec.hidden && Number.isFinite(Number(rec.x)) && Number.isFinite(Number(rec.y))) {
          rec.hidden = false
        }
        this.userRooms[nm] = rec
      })
      this.dirty = true
      return this.commit()
    },

    /* 批量显隐（B2 的"显示 / 不显示"）。空数组 = 无操作，不会白写一次盘。 */
    async setHiddenMany(list, on) {
      const names = (list || []).map((x) => String(x || '').toUpperCase())
        .filter((nm) => nm && !this._isGate(nm))
      const todo = names.filter((nm) => !!this.hiddenSet[nm] !== !!on)
      if (!todo.length) return false
      this._pushUndo()
      todo.forEach((nm) => {
        const rec = Object.assign({}, this.userRooms[nm] || {})
        if (on) {
          rec.hidden = true
          delete rec.x
          delete rec.y
        } else {
          rec.hidden = false
        }
        this.userRooms[nm] = rec
      })
      this.dirty = true
      return this.commit()
    },

    /* 六向对齐：对的是**选区包围盒**的边（不是画布、不是主选中）。
       一次 applyPositions = 一次写盘 + 一次重画。 */
    async alignSelection(kind) {
      const list = (this.selection || []).map((nm) => this.nodeMap[nm]).filter(Boolean)
      if (list.length < 2) return false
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
      const bw = x1 - x0
      const bh = y1 - y0
      const pos = {}
      list.forEach((n) => {
        let x = n.x
        let y = n.y
        if (kind === 'left') x = x0
        else if (kind === 'hcenter') x = x0 + (bw - n.w) / 2
        else if (kind === 'right') x = x0 + bw - n.w
        else if (kind === 'top') y = y0
        else if (kind === 'vcenter') y = y0 + (bh - n.h) / 2
        else if (kind === 'bottom') y = y0 + bh - n.h
        pos[n.name] = { x, y }
      })
      return this.applyPositions(pos)
    },

    /* 等距分布：两端固定，中间按**间隙相等**排（房间宽窄不一，按中心排会看起来不匀）。 */
    async distributeSelection(axis) {
      const list = (this.selection || []).map((nm) => this.nodeMap[nm]).filter(Boolean)
      if (list.length < 3) return false
      const horiz = axis !== 'v'
      const sorted = list.slice().sort((a, b) => (horiz ? a.x - b.x : a.y - b.y))
      const first = sorted[0]
      const last = sorted[sorted.length - 1]
      const span = horiz ? (last.x + last.w) - first.x : (last.y + last.h) - first.y
      let used = 0
      sorted.forEach((n) => { used += horiz ? n.w : n.h })
      const gap = (span - used) / (sorted.length - 1)
      let cur = horiz ? first.x : first.y
      const pos = {}
      sorted.forEach((n) => {
        pos[n.name] = horiz ? { x: cur, y: n.y } : { x: n.x, y: cur }
        cur += (horiz ? n.w : n.h) + gap
      })
      return this.applyPositions(pos)
    },

    /* 批量还原：删掉这些房间的本机记录，回到随包层 / 算法位置。 */    async resetMany(list) {
      const names = (list || []).map((x) => String(x || '').toUpperCase())
      const todo = names.filter((nm) => !!this.userRooms[nm])
      if (!todo.length) return false
      this._pushUndo()
      todo.forEach((nm) => { delete this.userRooms[nm] })
      this.dirty = true
      return this.commit()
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

    /* 门**不能**隐藏：后端第四类筛选写明"门不参与"（`model.py`），
       藏了也不会少画一间，写进文件反而让人以为生效了。这里直接拒。 */
    _isGate(name) {
      return String(name || '').toUpperCase().indexOf('GATE_') === 0
    },

    async toggleHidden(name) {
      const nm = String(name || '').toUpperCase()
      if (!nm || this._isGate(nm)) return false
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
      if (s.items) this.items = s.items
      this.grid = s.grid
      this.dirty = true
      return this.commit()
    },

    async redoStep() {
      if (!this.redo.length) return false
      this.undo.push(this._snapshot())
      const s = this.redo.pop()
      this.userRooms = s.rooms
      if (s.items) this.items = s.items
      this.grid = s.grid
      this.dirty = true
      return this.commit()
    },

    /* ---------------- 文本框 / 子区域地名（P3） ----------------
     *
     * 三种落位状态，别混：
     *   · **没有 `dx`/`dy`** → 自动落位（后端扫空位，房间动它跟着动）；
     *   · **有 `dx`/`dy`**   → 用户摆过的显式位置（后端不再避让）；
     *   · **没有 `anchor`**  → 自由文本框，`dx`/`dy` 就是绝对布局坐标。
     *
     * 所以"拖动一条文字"= 给它写上显式的 dx/dy；"还原"= 把这两个字段删掉，
     * 回到自动落位。这也是 `updateItem` 允许 patch 值为 `undefined` 的原因。
     */

    selectItem(id) {
      const key = String(id || '')
      this.selectedItem = key
      /* 与房间选区互斥：同时选着一间房和一条文字，右栏两处都在高亮，
         键盘 Delete 该删谁就说不清了。 */
      if (key) {
        this.selected = ''
        this.selection = []
      }
      return key
    },

    /* 生成一个没被占用的 id。用 `t` / `s` 前缀 + 递增，人看文件时能一眼分出类型。 */
    _nextItemId(prefix) {
      const used = {}
      this.items.forEach((it) => { if (it && it.id) used[String(it.id)] = true })
      let n = 1
      while (used[prefix + n]) n++
      return prefix + n
    },

    itemById(id) {
      const key = String(id || '')
      return this.items.find((x) => String(x && x.id) === key) || null
    },

    /* 随包层的条目删不掉（增量层没有"删除随包条目"的表达，与房间只能"还原"同理）。 */
    isBundledItem(id) {
      return this.bundledItems.indexOf(String(id || '')) >= 0
    },

    /* 新建。`rec` 里给了 `anchor` 就是"绑在房间上的注释/地名"，没给就是自由文本。 */
    async addItem(rec) {
      const draft = Object.assign({ kind: 'text' }, rec || {})
      const id = this._nextItemId(draft.kind === 'subLabel' ? 's' : 't')
      const it = Object.assign({ text: '文字', show: true }, draft, { id })
      this._pushUndo()
      this.items = this.items.concat([it])
      this.selectedItem = id
      this.selected = ''
      this.selection = []
      this.dirty = true
      await this.commit()
      return id
    },

    /* 改一条。`patch` 里的 `undefined` = 删掉这个字段（"还原成自动落位"就靠它）。 */
    async updateItem(id, patch) {
      const key = String(id || '')
      const at = this.items.findIndex((x) => String(x && x.id) === key)
      if (at < 0) return false
      const next = Object.assign({}, this.items[at], patch || {})
      Object.keys(next).forEach((k) => { if (next[k] === undefined) delete next[k] })
      this._pushUndo()
      this.items.splice(at, 1, next)
      this.dirty = true
      return this.commit()
    },

    /* 拖动落点 → 显式 dx/dy。`dx/dy` 是**布局单位**，由调用方按新增的锚点算好。 */
    async moveItem(id, dx, dy) {
      const patch = {}
      if (Number.isFinite(Number(dx))) patch.dx = r3(dx)
      if (Number.isFinite(Number(dy))) patch.dy = r3(dy)
      if (!Object.keys(patch).length) return false
      return this.updateItem(id, patch)
    },

    /* 回到自动落位：删掉 dx / dy / align，只留 anchor + side。 */
    async autoItem(id) {
      return this.updateItem(id, { dx: undefined, dy: undefined, align: undefined })
    },

    async removeItem(id) {
      const ui = useUi()
      const key = String(id || '')
      if (this.isBundledItem(key)) {
        ui.showToast('这条来自随包层，只能改或隐藏，删不掉')
        return false
      }
      const at = this.items.findIndex((x) => String(x && x.id) === key)
      if (at < 0) return false
      this._pushUndo()
      this.items.splice(at, 1)
      if (this.selectedItem === key) this.selectedItem = ''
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
      this.items = []
      this.savedItems = []
      this.selectedItem = ''
      this.hasDraft = false
      this.dirty = false
      await this.load()
      await this.render(true)
      ui.showToast('已还原为算法/随包层的地图')
      return true
    },

    /* 「保存」：把草稿写进正式编辑文件（可以继续编辑；之后的改动又是新草稿）。 */
    async save() {
      const ui = useUi()
      const ok = await this.commit()
      if (!ok) return false
      if (this.hasDraft) {
        const res = await editmapCommitDraft(this.code, this.role)
        if (!res || !res.ok) {
          ui.showToast('写入编辑文件失败：' + ((res && (res.error || res.detail)) || '未知错误'))
          return false
        }
        this.hasDraft = false
        /* 正式层换了（草稿删了），缓存键跟着变；重取一次让图与磁盘对齐 */
        await this.render(true)
      }
      const parts = [Object.keys(this.userRooms).length + ' 间人工坐标']
      if (this.hiddenList.length) parts.push(this.hiddenList.length + ' 间不显示')
      if (this.items.length) parts.push(this.items.length + ' 条文字')
      if (this.overlaps) parts.push('仍有 ' + this.overlaps + ' 处重叠')
      ui.showToast('已保存 · ' + parts.join(' · '))
      return true
    }
  }
})
