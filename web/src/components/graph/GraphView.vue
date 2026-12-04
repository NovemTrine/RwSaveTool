<script setup>
/* 关系图 —— `#gx-stage`。旧界面 1700 行 `openGraph()` / `openWorldGraph()` / `gxBoot()`。
 *
 * 这个组件的模板**只负责壳**：工具栏、画布、缩放条、图例。节点与连线全在 canvas 里，
 * 由 `stores/graph.js` 的 rAF 循环每帧重画 —— 与房间卡（改一次画一次）不同，
 * 物理在持续收敛，逐帧重画是必须的。
 *
 * id / class 沿用旧界面：`#gx-stage` `#gx-canvas` `#gx-legend` `#gx-pct` `#gx-back`
 * `[data-gxview]` `[data-gzoom]` `#gx-orphan` `#gx-reach` `#gx-play` `#gx-start`
 * `#gx-order` `#gx-gap` `#gx-speed` `#gx-settings` `#gx-export`。改一个字母就有脚本静默失败。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useGraph } from '../../stores/graph.js'
import { useMap } from '../../stores/map.js'
import { useUi } from '../../stores/ui.js'
import { useRoom } from '../../stores/room.js'
import { useConfig } from '../../stores/config.js'
import { gxSettleText } from '../../domain/graphModel.js'
import { exportBytes } from '../../api/regmap.js'
import { useExportTip } from '../../stores/exportTip.js'

const props = defineProps({
  world: { type: Boolean, default: false }
})

const graph = useGraph()
const map = useMap()
const ui = useUi()
const config = useConfig()
const tip = useExportTip()

const stageRef = ref(null)
const canvasRef = ref(null)
const panelOpen = ref(false)
const dragging = ref(false)
const hoverName = ref('')
const menuOpen = ref(false)
const menuPos = ref({ x: 0, y: 0 })
const menuNode = ref(-1)

let ro = null
let dragBtn = -1

const legendHTML = computed(() => {
  void graph.rev
  const c = graph.col || {}
  return '<span><i style="background:' + (c.visited || '#e8b04a') + '"></i>已探索</span>' +
    '<span><i style="background:' + (c.unvisited || '#6f8299') + '"></i>未探索</span>' +
    '<span><i style="background:' + (c.gate || '#7aa2ff') + '"></i>业力门</span>' +
    '<span><i style="background:' + (c.shelter || '#f0a35e') + '"></i>庇护所</span>' +
    '<span><i style="background:' + (c.trail || '#2fd39a') + '"></i>光带</span>'
})

const statText = computed(() => {
  const s = graph.stats
  if (!s) return ''
  if (graph.world) {
    return s.rooms + ' 个区域（可达 ' + (s.reach || 0) + '） · ' + s.edges + ' 条通道 · 双击进入区域'
  }
  return s.rooms + ' 间 · ' + s.edges + ' 条 · 双击节点开卡'
})

/* ---------------- 坐标 ---------------- */

function local(ev) {
  const box = canvasRef.value.getBoundingClientRect()
  return { sx: ev.clientX - box.left, sy: ev.clientY - box.top }
}

function onDown(ev) {
  if (ev.button !== 0) return
  ev.preventDefault()
  const p = local(ev)
  dragBtn = ev.button
  graph.down(p.sx, p.sy)
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
}

function onMove(ev) {
  const p = local(ev)
  graph.move(p.sx, p.sy)
}

function onClick(ev) {
  const p = local(ev)
  graph.clickAt(p.sx, p.sy)
}

function onMenu(ev) {
  const p = local(ev)
  const i = graph.nodeAt(p.sx, p.sy)
  if (i < 0) {
    menuOpen.value = false
    return
  }
  menuNode.value = i
  /* 菜单要"贴着节点"：垂直中心对齐节点，水平放在节点右侧；右边放不下就翻到左侧。
     旧实现也是这个规则（`gxPlaceMenu`），回归断言按"中心偏差 < 26px"判。 */
  const MW = 156
  let x = p.sx + 8
  if (x + MW > (stageRef.value ? stageRef.value.clientWidth : 0) - 4) x = p.sx - MW - 8
  menuPos.value = { x: Math.max(2, x), y: p.sy }
  menuOpen.value = true
}

function menuSetStart() {
  if (menuNode.value < 0) return
  graph.sel = menuNode.value
  graph.setStart('custom')
  graph.buildSeq()
  menuOpen.value = false
}

function menuOpenCard() {
  const i = menuNode.value
  menuOpen.value = false
  if (i >= 0) graph.openNode(i)
}

function onUp() {
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  dragBtn = -1
  graph.up()
}

function onMoveOnly(ev) {
  if (dragBtn >= 0) return
  const p = local(ev)
  graph.hoverAt(p.sx, p.sy)
  /* 悬停提示：只在压到节点时显示房号（旧实现同样） */
  hoverName.value = graph.hoverName()
}

/* 双击节点：区域拓扑开房间卡，世界拓扑进入那个区域 */
function onDbl(ev) {
  const p = local(ev)
  const i = graph.nodeAt ? graph.nodeAt(p.sx, p.sy) : -1
  if (i < 0) return
  const n = graph.nodeCard(i)
  if (!n) return
  if (props.world) {
    graph.close()
    ui.closeModal()
    map.open(n.name)
    return
  }
  const code = graph.code
  graph.close()
  ui.closeModal()
  /* 静态导入：动态 import 会和一堆静态导入并存，Vite 会警告「拆不出 chunk」
     且首次双击要等一次网络往返（本地回环也要 10+ ms），手感上是「点了没反应」。 */
  useRoom().open(code, n.name)
}

function onWheel(ev) {
  const p = local(ev)
  graph.zoomAt(p.sx, p.sy, Math.pow(1.0016, -ev.deltaY))
}

/* ---------------- 工具栏 ---------------- */

function onBack() {
  const code = graph.code
  graph.close()
  if (code) map.open(code)
  else ui.closeModal()
}

function onView(v) {
  graph.setView(v)
}

function onOrphan(ev) {
  graph.setOrphan(!!ev.target.checked)
}

function onReach(ev) {
  graph.setReach(ev.target.value)
}

function onStart(ev) {
  graph.setStart(ev.target.value)
  graph.buildSeq()
}

function onOrder(ev) {
  if (!graph.opts) return
  graph.opts.order = ev.target.value
  graph.order = ev.target.value
  graph.persist()
  graph.buildSeq()
}

function onGap(ev) {
  if (!graph.opts) return
  graph.opts.gap = Number(ev.target.value)
  graph.gap = graph.opts.gap
  graph.persist()
}

function onSpeed(ev) {
  if (!graph.opts) return
  graph.opts.speed = Number(ev.target.value)
  graph.speed = graph.opts.speed
  graph.persist()
}

function onPlay() {
  graph.playToggle()
}

async function onExport() {
  const info = graph.exportPng(3, {})
  if (!info) {
    ui.showToast('导出失败：图里没有节点')
    return
  }
  try {
    const url = info.toDataURL('image/png')
    const name = (graph.world ? 'world-graph' : 'graph-' + graph.code) + '.png'
    const res = await exportBytes(name, url, 'png')
    if (res && res.ok) tip.show(res, '已导出拓扑图', info.width + '×' + info.height)
    else if (!(res && res.canceled)) ui.showToast('导出失败')
  } catch (err) {
    ui.showToast('导出失败')
  }
}

function onSettings() {
  panelOpen.value = !panelOpen.value
}

/* ---------------- 设置面板 ---------------- */

function optRow(key, label, min, max, step, unit) {
  return { key, label, min, max, step, unit: unit || '' }
}

const optRows = [
  optRow('settle', '布局速度', 0.35, 1.6, 0.05),
  optRow('dragPull', '拖动拉力', 1, 4, 0.1, '×'),
  optRow('center', '向心力', 0, 1, 0.01),
  optRow('repel', '排斥力', 0, 20, 0.5),
  optRow('link', '吸引力', 0, 1, 0.01),
  optRow('dist', '连线长度', 30, 500, 5),
  optRow('size', '节点大小', 0.1, 5, 0.1),
  optRow('line', '连线粗细', 0.1, 5, 0.1),
  optRow('textFade', '文本透明度', -3, 3, 0.1)
]

const colRows = [
  ['visited', '已探索'], ['unvisited', '未探索'], ['gate', '业力门'],
  ['shelter', '庇护所'], ['current', '当前节点'], ['trail', '光带'], ['line', '连线']
]

function optValue(key) {
  return graph.opts ? graph.opts[key] : 0
}

function optLabel(row) {
  const v = optValue(row.key)
  if (row.key === 'settle') return gxSettleText(v)
  return v + row.unit
}

function onOpt(key, ev) {
  if (!graph.opts) return
  graph.opts[key] = Number(ev.target.value)
  graph.persist()
  if (key === 'center' || key === 'repel' || key === 'link' || key === 'dist') {
    graph.applyForceNow()
  }
  graph.reheat(0.8)
  graph.changed()
}

function optFlag(key) {
  return graph.opts ? graph.opts[key] : 0
}

function onFlag(key, ev) {
  if (!graph.opts) return
  graph.opts[key] = ev.target.checked ? 1 : 0
  graph.persist()
  graph.changed()
}

function colValue(key) {
  return (graph.col && graph.col[key]) || '#888888'
}

function onColor(key, ev) {
  const theme = config.theme === 'light' ? 'light' : 'dark'
  const table = JSON.parse(JSON.stringify(config.getUi('graphColors', {}) || {}))
  if (!table[theme]) table[theme] = {}
  table[theme][key] = ev.target.value
  config.patchUi({ graphColors: table })
  if (graph.col) graph.col[key] = ev.target.value
  graph.applyColors()
  graph.rev++
  graph.changed()
}

/* ---------------- 生命周期 ---------------- */

function boot() {
  if (!canvasRef.value || !stageRef.value) return
  graph.attach(canvasRef.value, stageRef.value)
}

/* 换图（openRegion / openWorld 再来一次）时组件是被复用的，onMounted 不会再跑。
   不重新 attach 的话新 G 的 cw/ch 永远是 0 —— 表现为画布 1px 高、fit 出 k=0、导出 4×4。 */
watch(() => graph.bootSeq, () => {
  /* 换图时面板要收回：旧实现每次 openModal 都重建 body，`#gx-panel` 一定从隐藏开始。
     不重置的话脚本"点一下打开"会变成"点一下关掉"。 */
  panelOpen.value = false
  menuOpen.value = false
  nextTick(() => requestAnimationFrame(() => boot()))
})

onMounted(async () => {
  await nextTick()
  /* 弹窗刚插入时 clientHeight 还是 0，等一帧再量 */
  requestAnimationFrame(() => {
    boot()
    const st = stageRef.value
    if (st && window.ResizeObserver) {
      ro = new ResizeObserver(() => graph.resize())
      ro.observe(st)
    }
    window.addEventListener('resize', onResize)
  })
})

function onResize() {
  graph.resize()
}

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onMove)
  window.removeEventListener('mouseup', onUp)
  window.removeEventListener('resize', onResize)
  if (ro) { ro.disconnect(); ro = null }
  graph.close()
})

/* 切主题时重取配色（旧实现从 config 读，不改 opts） */
watch(() => config.theme, () => {
  if (graph.isOpen) graph.applyColors()
})
</script>

<template>
  <div class="gx-wrap">
    <div class="gx-tools">
      <button class="btn ghost" id="gx-back" type="button" title="回到这个区域的地图"
        :style="{ display: world ? 'none' : '' }" @click="onBack">← 地图</button>
      <span class="gx-playgrp" :style="{ display: world ? 'none' : '' }">
        <button class="btn primary" id="gx-play" type="button" @click="onPlay">{{ graph.playing ? '❚❚ 暂停' : '▶ 播放' }}</button>
        <label class="gx-lab">起点<select id="gx-start" :value="graph.start" @change="onStart">
          <option value="gate">业力门</option>
          <option value="shelter">庇护所</option>
          <option value="den">存档雨眠点</option>
          <option value="custom">选中节点</option>
        </select></label>
        <label class="gx-lab">顺序<select id="gx-order" :value="graph.order" @change="onOrder">
          <option value="geo">就近</option>
          <option value="name">房间号</option>
          <option value="deg">度数优先</option>
        </select></label>
        <label class="gx-lab">间隔<input type="range" id="gx-gap" min="30" max="600" step="10"
          :value="graph.gap" @input="onGap"><b id="gx-gap-v">{{ graph.gap }}ms</b></label>
        <label class="gx-lab">速度<select id="gx-speed" :value="String(graph.speed)" @change="onSpeed">
          <option value="0.5">0.5×</option>
          <option value="1">1×</option>
          <option value="1.5">1.5×</option>
          <option value="2">2×</option>
          <option value="3">3×</option>
        </select></label>
      </span>
      <span class="gx-lab">筛选</span>
      <button class="gx-view" :class="{ on: graph.filter === 'all' }" type="button"
        data-gxview="all" @click="onView('all')">全部</button>
      <button class="gx-view" :class="{ on: graph.filter === 'visited' }" type="button"
        data-gxview="visited" @click="onView('visited')">已探索</button>
      <button class="gx-view" :class="{ on: graph.filter === 'unvisited' }" type="button"
        data-gxview="unvisited" @click="onView('unvisited')">未探索</button>
      <label class="gx-lab"><input type="checkbox" id="gx-orphan" :checked="!!graph.orphan"
        @change="onOrphan">孤立房间</label>
      <label class="gx-lab" id="gx-reach-wrap" :hidden="!world">可达<select id="gx-reach"
        :value="graph.reachMode" @change="onReach">
          <option value="reach">只显示可达</option>
          <option value="ghost">可达+灰显</option>
          <option value="all">全部</option>
        </select></label>
      <span class="gx-stats">{{ statText }}</span>
      <button class="btn ghost" id="gx-settings" type="button" @click="onSettings">设置</button>
      <button class="btn ghost" id="gx-export" type="button"
        title="导出整张拓扑图为 PNG（约 4×，含全部标签；不受当前缩放影响）"
        @click="onExport">导出 PNG</button>
    </div>

    <div class="gx-stage" id="gx-stage" ref="stageRef" :class="{ dragging }">
      <canvas id="gx-canvas" ref="canvasRef"
        @mousedown="onDown" @mousemove="onMoveOnly" @click="onClick"
        @contextmenu.prevent="onMenu" @dblclick="onDbl" @wheel.prevent="onWheel"></canvas>
      <div class="gx-zoom">
        <button type="button" data-gzoom="out" title="缩小" @click="graph.zoomAt(0, 0, 1 / 1.4)">−</button>
        <span id="gx-pct">{{ graph.pct }}</span>
        <button type="button" data-gzoom="in" title="放大" @click="graph.zoomAt(0, 0, 1.4)">+</button>
        <button type="button" data-gzoom="fit" title="缩放回全图" @click="graph.resetZoom()">复位</button>
      </div>
      <div class="gx-legend" id="gx-legend" v-html="legendHTML"></div>
      <div class="gx-tip" id="gx-tip" :class="{ on: !!hoverName }">{{ hoverName }}</div>
      <div class="gx-menu" id="gx-menu" v-show="menuOpen"
        :style="{ left: menuPos.x + 'px', top: menuPos.y + 'px', transform: 'translateY(-50%)' }">
        <button type="button" data-gxmenu="start" @click="menuSetStart">设为起点</button>
        <button type="button" data-gxmenu="card" @click="menuOpenCard">打开房间卡</button>
      </div>
      <div class="gx-panel" id="gx-panel" v-if="panelOpen">
        <div class="gx-sec open">
          <button type="button" class="gx-sec-h">力<i>▾</i></button>
          <div class="gx-sec-b">
            <div v-for="row in optRows.slice(0, 6)" :key="row.key" class="gx-row sl">
              <div class="gx-rl">
                <label>{{ row.label }}</label>
                <b :data-gxval="row.key">{{ optLabel(row) }}</b>
              </div>
              <input type="range" :data-gxopt="row.key" :min="row.min" :max="row.max"
                :step="row.step" :value="optValue(row.key)" @input="onOpt(row.key, $event)">
            </div>
          </div>
        </div>
        <div class="gx-sec open">
          <button type="button" class="gx-sec-h">显示<i>▾</i></button>
          <div class="gx-sec-b">
            <div v-for="row in optRows.slice(6)" :key="row.key" class="gx-row sl">
              <div class="gx-rl">
                <label>{{ row.label }}</label>
                <b :data-gxval="row.key">{{ optLabel(row) }}</b>
              </div>
              <input type="range" :data-gxopt="row.key" :min="row.min" :max="row.max"
                :step="row.step" :value="optValue(row.key)" @input="onOpt(row.key, $event)">
            </div>
            <div class="gx-row">
              <label title="默认关：名字只跟缩放走 —— 放大一起出现、缩小一起消失。打开后按「名字间距」逐间让位">名字挨挤时自动让位（A）</label>
              <input type="checkbox" data-gxflag="labelCrowd" :checked="!!optFlag('labelCrowd')"
                @change="onFlag('labelCrowd', $event)">
            </div>
            <div data-gxdep="labelCrowd" :style="{ display: optFlag('labelCrowd') ? '' : 'none' }">
              <div class="gx-row sl">
                <div class="gx-rl">
                  <label title="两个节点近于这个屏幕距离时，只留连接多的那个名字；0 = 从不隐藏">名字间距</label>
                  <b data-gxval="labelGap">{{ optValue('labelGap') }}px</b>
                </div>
                <input type="range" data-gxopt="labelGap" min="0" max="60" step="2"
                  :value="optValue('labelGap')" @input="onOpt('labelGap', $event)">
              </div>
              <div class="gx-row">
                <label>逐个淡出名字</label>
                <input type="checkbox" data-gxflag="labelFade" :checked="!!optFlag('labelFade')"
                  @change="onFlag('labelFade', $event)">
              </div>
            </div>
            <div class="gx-row">
              <label title="打开后图不会停，会一直微微飘（费一点 CPU）">保持微动</label>
              <input type="checkbox" data-gxflag="idle" :checked="!!optFlag('idle')"
                @change="onFlag('idle', $event)">
            </div>
            <div class="gx-row">
              <label>箭头</label>
              <input type="checkbox" data-gxflag="arrow" :checked="!!optFlag('arrow')"
                @change="onFlag('arrow', $event)">
            </div>
            <div class="gx-row">
              <label>孤立房间</label>
              <input type="checkbox" data-gxflag="orphan" :checked="!!optFlag('orphan')"
                @change="onFlag('orphan', $event)">
            </div>
            <div class="gx-row">
              <label title="关掉时：拖完松手，节点会被弹簧拉回原位">拖动后固定</label>
              <input type="checkbox" data-gxflag="pin" :checked="!!optFlag('pin')"
                @change="onFlag('pin', $event)">
            </div>
          </div>
        </div>
        <div class="gx-sec open">
          <button type="button" class="gx-sec-h">状态颜色<i>▾</i></button>
          <div class="gx-sec-b">
            <div class="gx-cols">
              <div v-for="c in colRows" :key="c[0]" class="gx-row">
                <label>{{ c[1] }}</label>
                <input type="color" :data-gxcol="c[0]" :value="colValue(c[0])"
                  @input="onColor(c[0], $event)">
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
