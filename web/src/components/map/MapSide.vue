<script setup>
/* 地图右侧栏：手动标记提示 + 配色图例 + 统计 + 房间清单 + 说明。
 *
 * 清单用 `v-html` 拼串而不是 v-for 渲染，是**刻意的**：
 * 这份清单的空白与标签结构已经被 22 个回归脚本按选择器钉死
 * （`.mu-chip[data-focus]` / `[data-nofile]` / `.mu-split` / `#mu-body`），
 * 而且逐字对拍要求 textContent 与旧界面完全相同。Vue 模板会把换行压成空格，
 * 拼串则能保证「一个字都不差」。点击走事件委托，和旧实现同一套。
 */
import { computed } from 'vue'
import { useMap } from '../../stores/map.js'
import { useConfig } from '../../stores/config.js'
import { useUi } from '../../stores/ui.js'
import { tabsFor } from '../../domain/mapModel.js'
import { RG_ITEMS, RG_FALLBACK } from '../../domain/mapPalette.js'

const props = defineProps({
  revision: { type: Number, default: 0 }
})
const emit = defineEmits(['focus', 'room'])

const map = useMap()
const config = useConfig()
const ui = useUi()

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const counts = computed(() => {
  void props.revision
  return map.counts
})
const tabs = computed(() => {
  void props.revision
  return tabsFor(map.model, map.counts)
})
/* 手动标记：`{区域: {房间: 1|-1}}`。有标记才显示那条「还原」栏。 */
const markCount = computed(() => {
  void props.revision
  const all = config.getUi('roomMarks', {}) || {}
  const bucket = all[map.code] || {}
  return Object.keys(bucket).length
})

/* 还原手动标记：要先二次确认（误点一次会把一整片区域的手工标注全清掉）。 */
function resetMarks() {
  ui.confirm({
    title: '还原手动标记',
    text: '把 ' + map.code + ' 的全部手动标记（已探索 / 未探索）清掉，回到「按存档记录」？',
    okText: '清空标记',
    onOk: async () => {
      const all = Object.assign({}, config.getUi('roomMarks', {}) || {})
      delete all[map.code]
      config.patchUi({ roomMarks: all })
      await map.open(map.code)
    }
  })
}

/* 图例：前 10 项里跳过第一项（区域背景），与旧实现 `RG_ITEMS.slice(1, 10)` 一致 */
const legendItems = RG_ITEMS.slice(1, 10).map((it) => ({
  key: it[0],
  label: it[1],
  color: RG_FALLBACK[it[0]]
}))

const statMain = computed(() => {
  void props.revision
  return map.stat.main
})
const statTails = computed(() => {
  void props.revision
  return map.stat.tails
})

const showUnreachLegend = computed(() => {
  void props.revision
  return !!map.mapUnreach
})
const showOtherLegend = computed(() => {
  void props.revision
  return !!(map.model && map.model.showOther())
})
/* P5：只要这一区有"人工标了可达、但算法上本来不认"的房间，就露这一栏 ——
   它是**必须交代**的那一笔账（图上能走、百分比不动）。 */
const reachN = computed(() => {
  void props.revision
  return map.model ? (map.model.nReach || 0) : 0
})
const otherOnMap = computed(() => {
  void props.revision
  return map.derived ? map.derived.otherOnMap : 0
})

/* ---------------- 清单 HTML ---------------- */

const HINT_TAIL = '点房间号居中定位并开卡'

function hintHTML() {
  const m = map.model
  const d = map.derived
  const f = map.listState
  const more = d && d.hiddenUnreach
    ? ' · 另有 <b>' + d.hiddenUnreach + '</b> 间不可达未显示（点「不可达房间显示」查看）'
    : ''
  if (f === 'unseen') return '地图上<b>已探索</b>的房间变暗 · ' + HINT_TAIL + more
  if (f === 'seen') return '地图上<b>未探索</b>的房间变暗 · ' + HINT_TAIL + more
  if (f === 'unreach') {
    return '不在正常流程里会遇到的房间：<b>世界线不存在</b>（剧情/梦境/过去）与<b>这一局走不到</b> · ' +
      HINT_TAIL
  }
  if (f === 'other') return '只有<b>别的角色战役</b>才到得了的房间；不计进完成度 · ' + HINT_TAIL
  return HINT_TAIL + more
}

function chipsHTML(list, f) {
  const m = map.model
  const d = map.derived
  if (!list.length) {
    const tail = (f === 'unseen' && d && d.hiddenUnreach)
      ? '（另有 ' + d.hiddenUnreach + ' 间不可达房间未显示）' : ''
    const text = f === 'unseen' ? '图上这些房间都走过了' + tail
      : f === 'seen' ? '这间房一间都还没去过'
        : f === 'unreach' ? '这一局没有走不到的房间'
          : f === 'other' ? '这个角色下没有别的角色的专属房间' : '没有房间'
    return '<div class="mu-none">' + text + '</div>'
  }
  /* 不可达分两组：世界线不存在 / 这一局走不到（需求方要的标签分栏） */
  if (f === 'unreach') {
    const grp = (title, arr) => {
      if (!arr.length) return ''
      return '<div class="mu-split">' + title + ' ' + arr.length + '</div>' +
        arr.map((nm) => '<button class="mu-chip' + (m.isSeen(nm) ? ' seen' : '') +
          '" type="button" data-focus="' + esc(nm) + '">' + esc(nm) + '</button>').join('')
    }
    const st = list.filter((nm) => !!m.storySet[String(nm).toUpperCase()])
    const ur = list.filter((nm) => !m.storySet[String(nm).toUpperCase()])
    return grp('世界线不存在', st) + grp('这一局走不到', ur)
  }
  /* 其他房间：能上图的点一下定位；被声明筛掉的只有名字，点开看房间卡 */
  if (f === 'other') {
    return list.map((nm) => {
      const on = !!d.geoIdx[String(nm).toUpperCase()]
      return '<button class="mu-chip' + (on ? '' : ' nocoord') +
        '" type="button" ' + (on ? 'data-focus' : 'data-nofile') + '="' + esc(nm) + '" ' +
        'title="' + (on ? '别的角色专属，可上图；点开看房间卡'
          : '当前角色下不存在，没有装配进这张图；点开看房间卡') + '">' +
        esc(nm) + '</button>'
    }).join('')
  }
  return list.map((nm) => '<button class="mu-chip' + (m.isSeen(nm) ? ' seen' : '') +
    '" type="button" data-focus="' + esc(nm) + '">' + esc(nm) + '</button>').join('')
}

function extraHTML() {
  const m = map.model
  const d = map.derived
  if (map.listState !== 'all' || (!d.noFile.length && !d.gateNames.length)) return ''
  let extra = ''
  const chipOff = (nm, title) => '<button class="mu-chip nocoord' + (m.isSeen(nm) ? ' seen' : '') +
    '" type="button" data-nofile="' + esc(nm) + '" title="' + esc(title) + '">' +
    esc(nm) + '</button>'

  if (d.noFile.length) {
    extra += '<div class="mu-split">图上没有这 ' + d.noFile.length +
      ' 间（没有地形文件）</div>' +
      d.noFile.map((nm) => chipOff(nm, '没有地形文件，画不到图上；点开可以看房间卡')).join('')
  }
  if (d.gateNames.length) {
    extra += '<div class="mu-split">大门 ' + d.gateNames.length + ' 座' +
      (d.gateOnMap === d.gateNames.length ? '（虚线圈出的那几间）'
        : (d.gateOnMap ? '（图上 ' + d.gateOnMap + ' 座，其余本区没有可连的房间）'
          : '（画不到图上）')) + '</div>' +
      d.gateNames.map((nm) => {
        const on = !!d.geoIdx[String(nm).toUpperCase()]
        return on
          ? '<button class="mu-chip' + (m.isSeen(nm) ? ' seen' : '') +
            '" type="button" data-focus="' + esc(nm) + '" ' +
            'title="在图上定位；点开看房间卡与业力门槛">' + esc(nm) + '</button>'
          : chipOff(nm, '这扇门在本区没有可连的房间，画不进图；点开看房间卡')
      }).join('')
  }
  return extra
}

function noneHintHTML() {
  const d = map.derived
  if (!d) return ''
  if (map.listState === 'all') return ''
  if (!d.noFile.length && !d.gateNames.length) return ''
  const parts = [
    d.noFile.length ? d.noFile.length + ' 间没有地形文件' : '',
    d.gateNames.length ? d.gateNames.length + ' 座大门（' + d.gateOnMap + ' 座在图上）' : ''
  ].filter(Boolean)
  return '<div class="map-none-hint">另有 ' + parts.join(' / ') + '，切到「全部」可以看到。</div>'
}

const listHTML = computed(() => {
  void props.revision
  const d = map.derived
  if (!d) {
    return '<div class="map-unvisited"><div class="mu-head"><span class="mu-none">' +
      '正在算布局…</span></div></div>'
  }
  const c = map.counts
  const tabsHtml = tabs.value.map((t) =>
    '<button class="sort-btn' + (map.listState === t[0] ? ' on' : '') +
    '" type="button" data-mu="' + t[0] + '">' + t[1] + ' <b>' + t[2] + '</b></button>'
  ).join('')
  const body = chipsHTML(map.listState === 'other' ? map.model.otherList : map.model.byTab(d.mapNames, map.listState), map.listState)
  return '<div class="map-unvisited">' +
    '<div class="mu-head mu-tabs">' + tabsHtml +
    '<span class="mu-spacer"></span>' +
    '<button class="btn ghost" type="button" id="mu-copy">复制这份</button>' +
    '<button class="btn ghost" type="button" id="mu-toggle">' +
    (map.listCollapsed ? '展开' : '收起') + '</button>' +
    '</div>' +
    '<div class="mu-hint" id="mu-hint">' + hintHTML() + '</div>' +
    '<div class="mu-body' + (map.listCollapsed ? ' collapsed' : '') + '" id="mu-body">' +
    body + extraHTML() + '</div>' +
    noneHintHTML() +
    '</div>'
})

/* ---------------- 交互（事件委托，和旧实现同一套） ---------------- */

/* 切标签后**同步**把清单写进 DOM。
 *
 * 为什么要手动干一次（Vue 本来会渲染）：`check_map` 在同一个 `evaluate_js` 里
 * 「点「全部」→ 立刻找 `[data-focus^="GATE_"]`」。Vue 的 patch 排在微任务里，
 * 而整段脚本是一次任务，所以同步读到的还是旧清单 —— 表现为"大门条目找不到"。
 * 旧实现是 innerHTML 同步重绘，没有这个问题。
 *
 * 这里重算出来的 HTML 与 `listHTML` 是同一批纯函数产生的，随后 Vue 的 patch
 * 会用同样的内容覆盖一次，肉眼与断言都看不出差别。 */
function syncListDom() {
  const box = document.getElementById('mu-body')
  const d = map.derived
  if (!box || !d) return
  const f = map.listState
  const list = f === 'other' ? map.model.otherList : map.model.byTab(d.mapNames, f)
  box.innerHTML = chipsHTML(list, f) + extraHTML()
  const hint = document.getElementById('mu-hint')
  if (hint) hint.innerHTML = hintHTML()
  Array.prototype.forEach.call(document.querySelectorAll('[data-mu]'), (b) => {
    b.classList.toggle('on', b.getAttribute('data-mu') === f)
  })
}

function onListClick(ev) {
  const t = ev.target
  if (!t || !t.closest) return

  const tab = t.closest('[data-mu]')
  if (tab) {
    map.setTab(tab.getAttribute('data-mu'))
    syncListDom()
    return
  }
  const chip = t.closest('[data-focus]')
  if (chip) {
    /* 先定位再开卡（沿用方块图时代的约定：点房号 = 找到它 + 看它长什么样）。
       卡片会盖住图，关掉卡片时地图停在这间房上、还带着高亮。 */
    const nm = chip.getAttribute('data-focus')
    emit('focus', nm)
    emit('room', nm)
    return
  }
  const nf = t.closest('[data-nofile]')
  if (nf) {
    emit('room', nf.getAttribute('data-nofile'))
    return
  }
  if (t.closest('#mu-copy')) {
    copyList()
    return
  }
  if (t.closest('#mu-toggle')) {
    map.toggleCollapsed()
  }
}

function copyList() {
  const d = map.derived
  if (!d) return
  const list = map.model.byTab(d.mapNames, map.listState)
  if (!list.length) {
    toast('这份列表是空的')
    return
  }
  const text = list.join('\n')
  const done = () => toast('已复制 ' + list.length + ' 个房间号')
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done, () => toast('复制失败'))
    return
  }
  const ta = document.createElement('textarea')
  ta.value = text
  document.body.appendChild(ta)
  ta.select()
  try { document.execCommand('copy'); done() } catch (e) { toast('复制失败') }
  document.body.removeChild(ta)
}

function toast(msg) {
  ui.showToast(msg)
}
</script>

<template>
  <aside class="map-side" id="map-side">
    <!-- B4：来源条 + 工具栏从画布上方搬进来了（RegionMap 用这个 slot 塞）。
         顺序刻意放在最上面：切来源/开不可达都是"先定口径再看图"的动作。 -->
    <slot name="top"></slot>

    <div v-if="markCount" class="map-marks"><span>手动标记 {{ markCount }} 间</span><button class="btn ghost" id="map-mark-reset" type="button" @click="resetMarks">还原</button></div>

    <div class="geo-legend">
      <span v-for="it in legendItems" :key="it.key">
        <i :style="{ background: 'var(--rg-' + it.key + ',' + it.color + ')' }"></i>{{ it.label }}
      </span>
    </div>

    <div class="map-legend">
      <span><i style="background:transparent;border:1.4px solid var(--accent)"></i>已探索</span>
      <span id="map-unreach-legend" :hidden="!showUnreachLegend" title="不在正常流程里会遇到的房间（世界线不存在 / 这一局走不到）"><i class="lg-unreach"></i>不可达 <b id="map-unreach-n">{{ counts.unreach }}</b></span>
      <span id="map-other-legend" :hidden="!showOtherLegend" title="只有别的角色战役才到得了的房间"><i class="lg-other"></i>其他房间 <b id="map-other-n">{{ otherOnMap }}</b></span>
      <span id="map-reach-legend" :hidden="!reachN" title="人工在「编辑地图」里标成可达的房间：图上按可达画，完成度仍按算法算（不计入分母）"><i class="lg-reach"></i>人工可达 <b id="map-reach-n">{{ reachN }}</b></span>
      <span id="map-stat">{{ statMain }}<template v-if="statTails.length"><br>{{ statTails.join(' · ') }}</template></span>
    </div>

    <!-- eslint-disable-next-line vue/no-v-html -->
    <div id="map-list" v-html="listHTML" @click="onListClick"></div>

    <details class="geo-note-box">
      <summary>这张图是怎么画的</summary>
      <div class="geo-note">
        <b>算出来的</b>：房间按真实尺寸画地形，房间之间用三次贝塞尔连线，
        线压在房间上面，进到房间里的那一段半透明。<br>
        <b>已探索</b>的房间有一圈高亮框（跟随存档，手动标记也算）。<br>
        <b>不可达</b>（默认不显示）：这一局从已探索处走不到的房间，默认<b>不参与排版</b>
        ——地图按剩下的房间重新摆位，画布收紧，连接线也不会留下悬空的线头。
        点工具栏「不可达房间显示」才把它们放回图上，放回来就是<b>普通房间</b>
        （不压暗、不加虚线），整张图会重排一次；右侧图例多一栏、房间清单多一个「不可达」标签页。
        它算的是「从已探索的地方出发走不到」，所以刚起步的存档会显得很多——
        这一层只影响显示，不动完成度百分比。<br>
        <b>大门</b>（<code>GATE_*</code>）画成虚线圈出的小房间，贴在区域边界那间房上，
        点开房间卡能看业力门槛；门不计进「N 间」的完成度。<br>
        <b>人工可达</b>（图例里那一栏）：在「编辑地图」里把一间<b>算法上算不可达</b>
        的房间标成可达后，它按普通房间画在图上、带一圈虚线框。
        <b>这一层只改显示</b> —— 完成度百分比仍按算法算，所以会出现「图上能走、
        统计里仍算不可达」。要改口径得翻配置里的后门（默认关），别指望它改分母。<br>
        <b>水 / 酸液 / 沙</b>按房间设置画：水在岩壁下面（只有空的格子才显色），
        沙从沙面往下堆满。<br>
        <b>可通行色（含子区域色）与背景结构色</b>不手调：从区域调色板提取；
        点「设置」可以单独改本区的色卡、连线与杆子。<br>
        <b>放大 2 倍以上</b>会自动换一版更细的矢量图。<br>
        点房间开布局卡 · 滚轮缩放 · 拖拽平移 · 双击空白复位。
      </div>
    </details>
  </aside>
</template>
