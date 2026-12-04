<script setup>
/* 区域页 —— 排序条 + 全域探索总览 + 未计入区域 + 区域表。
 *
 * 这是 P2 里最大的一块，也是 `check_map.py` 的主战场（`.ov-cell` / `.ov-grid` /
 * `#ov-pick` / `#ov-toggle` 全是它断言的）。DOM 类名与 id 一律照旧。
 *
 * 三条与旧实现等价、但不显然的规则：
 *
 * 1. **排序是"点同一项翻转方向"**，且方向会写进 config（下次打开还是这个顺序）。
 * 2. **完成度列有两种形态**：有分母（cp.pct != null）显示 n / total + 百分比 + 剔除明细；
 *    没分母显示"n 间已访" + —，并用 data-tip 说明是"未点亮 / 仅地图 / 缺数据"哪一种。
 *    这两种形态的 DOM 结构不同（后者多 class="dim"），脚本与截图都依赖它。
 * 3. **来源开关在表格第 11 列**，点一下会改分母并重算全表 —— 这是全项目唯一
 *    "看起来只是点了个小按钮，实际改了所有数字"的操作，所以提示文案必须完整。
 */
import { ref, computed } from 'vue'
import { useSession } from '../stores/session.js'
import { useUi } from '../stores/ui.js'
import { useMap } from '../stores/map.js'
import { useGraph } from '../stores/graph.js'
import { useRegionData } from '../stores/regionData.js'
import SourceChips from '../components/regions/SourceChips.vue'

const session = useSession()
const ui = useUi()
const map = useMap()
const graph = useGraph()
const regionDataStore = useRegionData()

const collapsed = ref(false)

const SORTS = [
  { key: 'code', label: '区域缩写' },
  { key: 'lastCycle', label: '最后更新周期' },
  { key: 'completion', label: '已访房间百分比' }
]

const camp = computed(() => {
  void session.rev
  return session.currentCampaign
})

const ov = computed(() => session.regionOverview)

const sourceCounts = computed(() => {
  void session.rev
  const list = session.sources || []
  return { on: list.filter((s) => s.enabled).length, total: list.length }
})

const withData = computed(() => {
  const c = camp.value
  if (!c) return 0
  return c.regions.filter((r) => r.completion && r.completion.pct != null).length
})

function regionData(code) {
  return session.regions[String(code || '').toUpperCase()] || null
}

/* 能开地图 = 这个区域至少有一层带房间（只有地图矩形、没有 world 的层不算）。 */
function canOpenMap(code) {
  const rd = regionData(code)
  if (!rd) return false
  return (rd.layers || []).some((L) => (L.rooms || []).length > 0)
}

/* 能开关系图 = 至少一个**已点亮**的层带房间（熄灭的来源画不出连通关系）。 */
function gxGraphable(code) {
  const rd = regionData(code)
  if (!rd || !rd.layers) return false
  return rd.layers.some((L) => !!L.enabled && (L.rooms || []).length)
}

/* 地图 / 关系图 / 世界拓扑在 P3–P4 接。先给明确提示，别做成"点了没反应"——
   那会让人以为是 bug。 */
/* 地图入口统一走这里：`.ov-cell[data-map]` / 未踏足 chips / 表格「图」按钮
   三个位置都开同一个弹窗。关系图仍是 P4。 */
function openMap(code) {
  if (!code) return
  map.open(code)
}

function openGraph(code) {
  if (!code) return
  graph.openRegion(code)
}

function notYet(what) {
  ui.showToast(what + '尚未接入')
}

function openPicker() {
  const slugcat = String(session.selected || '')
  const touched = ((camp.value && camp.value.regions) || []).length
  ui.openModal('region-picker', {
    title: '区域选择 · ' + slugcat,
    sub: '默认只统计这个角色进去过的区域（' + touched + ' 个）；其余想看的勾上即可，按角色分别记住。'
  })
}

/* ---------------- 表格行 ---------------- */
const rows = computed(() => {
  void session.rev
  const c = camp.value
  if (!c || !c.regions.length) return []

  const dir = session.regionSortDir === 'asc' ? 1 : -1
  const list = c.regions.slice()
  list.sort((a, b) => {
    if (session.regionSort === 'lastCycle') {
      const va = a.lastCycle == null ? -1 : a.lastCycle
      const vb = b.lastCycle == null ? -1 : b.lastCycle
      return (va - vb) * dir
    }
    if (session.regionSort === 'completion') {
      const pa = (a.completion && a.completion.pct != null) ? a.completion.pct : -1
      const pb = (b.completion && b.completion.pct != null) ? b.completion.pct : -1
      if (pa !== pb) return (pa - pb) * dir
      return String(a.name).localeCompare(String(b.name))
    }
    return String(a.name).localeCompare(String(b.name)) * dir
  })

  const maxRooms = Math.max.apply(null, c.regions.map((r) => r.roomsVisited || 0).concat([1]))
  const cycle = c.cycle
  const ghostMap = {}
  Object.keys(c.ghosts || {}).forEach((k) => { ghostMap[String(k).toUpperCase()] = c.ghosts[k] })

  return list.map((r) => {
    const cp = r.completion || {}
    const barW = Math.round((r.roomsVisited || 0) / maxRooms * 100)

    let comp = null
    if (cp.pct != null) {
      const sub = []
      if (cp.variant) sub.push('变体 ' + cp.variant)
      /* 来源名最多列 3 个：分层导入后一个区域可能有十几个来源，全列会把表格撑宽 */
      if (cp.layerNames && cp.layerNames.length > 1) {
        const ln = cp.layerNames
        sub.push(ln.length > 3
          ? ln.slice(0, 3).join(' + ') + ' 等 ' + ln.length + ' 个来源'
          : ln.join(' + '))
      }
      if (cp.conditionalDropped) sub.push('条件房间 −' + cp.conditionalDropped)
      if (cp.roleDropped) sub.push('角色专属 −' + cp.roleDropped)
      if (cp.manualDropped) sub.push('手动排除 −' + cp.manualDropped)
      if (cp.unknown) sub.push('来源未知 ' + cp.unknown)
      comp = {
        has: true,
        visited: cp.visited,
        total: cp.total,
        pctText: cp.pct.toFixed(1) + '%',
        barW: Math.max(1, Math.min(100, cp.pct)).toFixed(1) + '%',
        sub: sub.join(' · '),
        tip: ''
      }
    } else {
      const tip = cp.reason === 'disabled'
        ? '这个区域的数据源都被熄灭了：点亮「数据」列里的来源才会计算分母'
        : (cp.reason === 'maponly'
          ? '这个区域只有地图数据，没有房间清单（world 文件），不能作为分母'
          : '尚未导入该区域的房间数据，无法计算百分比；当前只显示已访房间数')
      comp = {
        has: false,
        visited: r.roomsVisited || 0,
        pctText: '—',
        barW: barW + '%',
        sub: '',
        tip
      }
    }

    const away = (cycle != null && r.lastCycle != null) ? (cycle - r.lastCycle) : null

    let tag
    if (cp.source === 'import') tag = { cls: 'ok', text: '已导入' }
    else if (cp.reason === 'disabled') tag = { cls: 'warn', text: '未点亮' }
    else if (cp.reason === 'maponly') tag = { cls: 'warn', text: '仅地图' }
    else tag = { cls: 'off', text: '缺数据' }

    return {
      name: r.name,
      code: String(r.name).toUpperCase(),
      zh: r.zh || '未识别',
      en: r.en || '',
      matched: !!r.regionMatched,
      canMap: canOpenMap(r.name),
      canGraph: gxGraphable(r.name),
      comp,
      lastCycle: r.lastCycle == null ? '—' : r.lastCycle,
      away,
      shelter: cp.sheltersTotal ? cp.sheltersVisited + ' / ' + cp.sheltersTotal : '—',
      gate: cp.gatesTotal ? cp.gatesVisited + ' / ' + cp.gatesTotal : '—',
      swarm: r.swarmRooms || 0,
      pearl: ((r.objectTypes && r.objectTypes.DataPearl) || 0) || '—',
      echo: ghostMap[String(r.name).toUpperCase()] || 0,
      tag
    }
  })
})

const hasRegion = computed(() => !!(camp.value && camp.value.regions.length))

const stats = computed(() => ov.value && ov.value.stats)

const untouchedChips = computed(() => {
  const list = (ov.value && ov.value.untouched) || []
  return list.map((code) => {
    const rd = regionData(code)
    return {
      code,
      zh: (rd && (rd.nameZh || rd.zh)) || '',
      canMap: canOpenMap(code)
    }
  })
})

const ovBarW = computed(() => {
  const s = stats.value
  if (!s) return '0.6%'
  return Math.max(0.6, Math.min(100, s.pctRaw)).toFixed(1) + '%'
})
</script>

<template>
  <div v-if="!hasRegion" class="empty">没有区域状态数据。</div>
  <template v-else>
    <!-- 排序 + 三个全局开关 -->
    <div class="sortbar"><span>排序</span>
      <button
        v-for="s in SORTS" :key="s.key" class="sort-btn" :class="{ on: session.regionSort === s.key }"
        type="button" :data-sort="s.key" @click="session.setRegionSort(s.key)"
      >{{ s.label }}<span v-if="session.regionSort === s.key" class="dir">{{ session.regionSortDir === 'asc' ? '↑' : '↓' }}</span></button>
      <span style="margin-left:6px;color:var(--dim)">点击同一项切换升降序</span>
      <button id="src-manage" class="sort-btn" type="button" style="margin-left:auto" data-tip="管理数据来源：改名、点亮/熄灭、移除。点亮状态会影响所有区域的完成度分母。" @click="regionDataStore.open()">来源 {{ sourceCounts.on }} / {{ sourceCounts.total }}</button>
      <button id="reach-mode" class="sort-btn" type="button" style="margin-left:8px" data-tip="完成度分母口径。严格：只算当前角色能到的房间（会标出剔除了几间）；宽松：所有房间都算" @click="session.setStrict(session.roomStrict !== true)">口径：{{ session.roomStrict === false ? '宽松' : '严格' }}</button>
      <button id="world-graph" class="btn ghost world-btn" type="button" data-tip="把整张地图画成拓扑图：一个区域一个点，业力门是连线" @click="graph.openWorld()">◈ 世界拓扑</button>
    </div>

    <!-- 全域探索总览 -->
    <div v-if="stats && stats.regions" class="ov-box">
      <div class="ov-head">
        <div>
          <div class="ov-big">全域探索 {{ stats.pctRaw.toFixed(1) }}%</div>
          <div class="ov-stat">已踏足 <b>{{ stats.touched }}</b> 个区域 · <b>{{ stats.touchedVisited }}</b> / <b>{{ stats.touchedTotal }}</b> 间 = <b>{{ stats.touchedPctRaw.toFixed(1) }}%</b> · 已走遍 <b>{{ stats.full }}</b> 个</div>
          <div class="ov-stat">计入 <b>{{ stats.regions }}</b> 个区域（有活动 <b>{{ stats.touched }}</b> + 手动 <b>{{ stats.added }}</b>）· 合计 <b>{{ stats.visited }}</b> / <b>{{ stats.total }}</b> 间<template v-if="stats.skipped"> · <b>{{ stats.skipped }}</b> 个手动区域缺数据未计入</template><template v-if="stats.imported > stats.regions + stats.skipped"> · 另有 <b>{{ stats.imported - stats.regions - stats.skipped }}</b> 个区域未计入</template></div>
          <div class="ov-hint">默认只统计该角色进去过的区域，用「区域选择」可以再加 · 点格子打开该区域地图</div>
        </div>
        <button id="ov-pick" class="btn ghost" type="button" @click="openPicker">区域选择 {{ stats.regions }} / {{ stats.imported }}</button>
        <button id="ov-toggle" class="btn ghost" type="button" @click="collapsed = !collapsed">{{ collapsed ? '展开' : '收起' }}</button>
      </div>
      <div class="ov-bar"><i :style="{ width: ovBarW }"></i></div>
      <div id="ov-grid" class="ov-grid" :class="{ collapsed }">
        <button
          v-for="o in ov.cells" :key="o.code" :class="o.cls" type="button"
          :data-map="o.code" :data-tip="o.tip" @click="openMap(o.code)"
        ><b>{{ o.code }}</b><span class="ov-p">{{ o.shown }}<i>%</i></span><span class="ov-mini"><i :style="{ width: o.barW + '%' }"></i></span></button>
      </div>
    </div>

    <!-- 口径说明。这段文字是产品的一部分：它解释了分母怎么来的 -->
    <div class="format-note" style="margin-bottom:10px">完成度分母 = <b>点亮来源</b>的房间并集（{{ withData }} / {{ camp.regions.length }} 个区域有分母，{{ sourceCounts.on }} / {{ sourceCounts.total }} 个来源点亮）。点「数据」列里的来源可以单独点亮/熄灭，右上角「来源」按钮可改名或移除。「仅地图」的来源没有 world 文件，不参与分母；「来源未知」= 存档里去过的房间但没有任何已导入来源认领，<b>不计入分母</b>。角色有专属地图版本时（圣徒 / 工匠 / 矛大师…）分母自动换成该版本清单，行内标「变体 xxx」；「条件房间 −N」= 只对别的角色存在（EXCLUSIVEROOM）或对本角色隐藏（HIDEROOM）的房间，已从分母剔除。「最后更新周期」是该区域状态最后一次被刷新的周期；「距今」= 本战役周期 − 最后更新周期。</div>

    <details v-if="untouchedChips.length" class="untouched-box">
      <summary>还有 {{ untouchedChips.length }} 个导入区域没有计入（默认只统计这个角色进去过的区域）· 点开可看全部房间号</summary>
      <div class="untouched-chips"><button v-for="u in untouchedChips" :key="u.code" class="mu-chip" :class="{ nocoord: !u.canMap }" type="button" :data-map="u.code" @click="openMap(u.code)">{{ u.code }}{{ u.zh ? ' ' + u.zh : '' }}</button></div>
    </details>

    <div class="table-wrap">
      <table class="reg-table">
        <thead><tr><th>区域</th><th>名称（中文 / English）</th><th>完成度</th><th style="text-align:right">最后更新</th><th style="text-align:right">距今</th><th style="text-align:right">庇护所</th><th style="text-align:right">大门</th><th style="text-align:right">蝠蝇房</th><th style="text-align:right">珍珠</th><th style="text-align:right">回响</th><th>数据</th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.name">
            <td><span class="region-code">{{ r.name }}</span><button v-if="r.canMap" class="sort-btn" style="margin-left:6px;padding:2px 7px" type="button" :data-map="r.code" @click="openMap(r.code)">图</button><button v-if="r.canGraph" class="sort-btn" style="margin-left:4px;padding:2px 7px" type="button" :data-graph="r.code" @click="openGraph(r.code)">关系</button></td>
            <td class="region-name" :class="{ unrec: !r.matched }"><div class="rn-zh">{{ r.zh }}</div><div v-if="r.en" class="rn-en">{{ r.en }}</div></td>
            <td>
              <div v-if="r.comp.has" class="comp">
                <div class="comp-top"><span><b>{{ r.comp.visited }}</b> / {{ r.comp.total }}</span><span class="pct">{{ r.comp.pctText }}</span></div>
                <div class="comp-bar"><span :style="{ width: r.comp.barW }"></span></div>
                <div v-if="r.comp.sub" class="numsub">{{ r.comp.sub }}</div>
              </div>
              <div v-else class="comp dim" :data-tip="r.comp.tip">
                <div class="comp-top"><span><b>{{ r.comp.visited }}</b> 间已访</span><span class="pct">{{ r.comp.pctText }}</span></div>
                <div class="comp-bar"><span :style="{ width: r.comp.barW }"></span></div>
              </div>
            </td>
            <td class="num">{{ r.lastCycle }}</td>
            <td class="num"><template v-if="r.away == null">—</template><template v-else-if="r.away === 0"><span style="color:var(--teal)">本周期</span></template><template v-else>{{ r.away }}</template></td>
            <td class="num">{{ r.shelter }}</td>
            <td class="num">{{ r.gate }}</td>
            <td class="num">{{ r.swarm }}</td>
            <td class="num">{{ r.pearl }}</td>
            <td class="num">{{ r.echo }}</td>
            <td><SourceChips :code="r.name" :fallback="r.tag" /></td>
          </tr>
        </tbody>
      </table>
    </div>
  </template>
</template>
