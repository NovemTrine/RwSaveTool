<script setup>
/* 区域地图本体 —— `#geo-wrap`。
 *
 * 旧界面这里是一个 1548 行、含 55 个内嵌函数的 `openMap()`。拆成三层后：
 *   · 纯逻辑（画不画 / 分母 / 清单）在 `domain/mapModel.js`（有对拍）；
 *   · 取图与状态在 `stores/map.js`；
 *   · 本文件只负责「把状态摆成 DOM」与把点击转成 action。
 *
 * 有一条从旧实现继承来的硬约定：**工具栏按钮的相邻顺序不能改**。
 * `#geo-pal` 的下一个兄弟必须是 `#geo-open-mod` —— 回归脚本按这个位置断言
 * 「打开模组文件夹紧挨着设置」。所以下面连注释都别插在它们之间。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useMap } from '../../stores/map.js'
import { useRoom } from '../../stores/room.js'
import { useGraph } from '../../stores/graph.js'
import { useUi } from '../../stores/ui.js'
import { useExportTip } from '../../stores/exportTip.js'
import { useConfig } from '../../stores/config.js'
import { useEditMap } from '../../stores/editmap.js'
import { paletteOf, RG_ITEMS } from '../../domain/mapPalette.js'
import { svgTextFor, pngFromSvg, blobToDataUrl, mapBaseName } from '../../domain/mapExport.js'
import { modDirs, exportBytes } from '../../api/regmap.js'

import MapStage from './MapStage.vue'
import MapSide from './MapSide.vue'
import MapSrcBar from './MapSrcBar.vue'
import MapPalette from './MapPalette.vue'
import MapModPop from './MapModPop.vue'
import MapEditor from './MapEditor.vue'

const map = useMap()
const room = useRoom()
const graph = useGraph()
const ui = useUi()
const tip = useExportTip()
const config = useConfig()
const edit = useEditMap()

const wrap = ref(null)
const stageRef = ref(null)
const palRef = ref(null)
const modRef = ref(null)
const palOpen = ref(false)
const modOpen = ref(false)

const stageClasses = computed(() => {
  void map.rev
  return map.roomClasses()
})

/* ---------------- 色卡变量 ---------------- */

function setVar(name, value) {
  if (!wrap.value) return
  if (value) wrap.value.style.setProperty(name, value)
  else wrap.value.style.removeProperty(name)
}

function paintPalette() {
  if (!wrap.value) return
  const pal = paletteOf(config.getUi('regmapColors', {}), map.code)
  RG_ITEMS.forEach((it) => {
    /* `c`（背景结构）只在用户改过时才下发：默认留空，让每间房的 `--rg-cg` 生效 */
    const v = it[0] === 'c' ? pal.c : pal[it[0]]
    setVar('--rg-' + it[0], v || null)
  })
}

function applyBg() {
  const el = stageRef.value && stageRef.value.svgEl()
  if (!el) return
  const ov = palRef.value ? palRef.value.currentBg() : null
  map.applyBgDom(el, ov)
}

watch(() => [map.code, map.svgSeq], () => {
  nextTick(() => {
    paintPalette()
    applyBg()
  })
}, { immediate: true })

/* ---------------- 工具按钮 ---------------- */

function togglePal() {
  palOpen.value = !palOpen.value
  if (palOpen.value) modOpen.value = false
}

async function toggleMod() {
  if (modOpen.value) {
    modOpen.value = false
    return
  }
  palOpen.value = false
  modOpen.value = true
  try {
    const res = await modDirs(map.code)
    if (res && res.ok) {
      modRef.value && modRef.value.fill(res.items || res.dirs || [])
    } else {
      modRef.value && modRef.value.fill([])
    }
  } catch (err) {
    modRef.value && modRef.value.fill([])
  }
}

function onStageClickRoom(name) {
  /* 点房间（地图方块或侧栏房号）＝ 定位 + 开卡，沿用旧约定：
     卡片盖在图上，关掉卡片时地图停在这间房上、还带着高亮。 */
  room.open(map.code, name)
}

async function focusRoom(name) {
  /* 先问一句「它现在在图上有吗」：没有就把开关打开重排一版（不可达 / 其他房间
     默认是不进布局的）。这条 await 不能省 —— 不重排的话下面 focusRoom 找不到节点，
     提示会变成「这间没地形」，用户以为数据坏了。 */
  await map.revealRoom(name)
  const ok = stageRef.value && stageRef.value.focusRoom(name)
  if (!ok) {
    ui.showToast(/^GATE_/i.test(name)
      ? '这扇门在本区没有可连的房间，画不进图；房间卡可以直接看'
      : (name + ' 没有地形文件，图上画不出来'))
  }
  return !!ok
}

function openGraph() {
  /* 复用同一个 #modal：旧实现也是 openModal(..., full) 换内容，关掉拓扑后
     「← 地图」再 openMap 回来。 */
  graph.openRegion(map.code)
}

/* ---------------- 人工编辑（P2） ---------------- */

async function openEditor() {
  palOpen.value = false
  modOpen.value = false
  const ok = await edit.open()
  if (!ok && edit.error) ui.showToast(edit.error)
}

/* ---------------- 导出 PNG ---------------- */

async function exportPng(scale, opts) {
  const o = opts || {}
  const el = stageRef.value && stageRef.value.svgEl()
  if (!el || !wrap.value) {
    if (o.done) o.done({ ok: false, error: 'no_svg' })
    ui.showToast('图还没画完，稍等一下再导')
    return { ok: false, error: 'no_svg' }
  }
  const text = svgTextFor(el, wrap.value, map.w, map.h, true)
  const sheet = getComputedStyle(wrap.value).getPropertyValue('--rg-sheet').trim() || '#3D4448'
  const info = await pngFromSvg(text, map.w, map.h, scale || 2, sheet, o)
  if (!info.ok) {
    if (o.done) o.done(info)
    ui.showToast(info.error === 'no_toblob' ? '这个环境不支持导出 PNG' : 'PNG 生成失败')
    return info
  }
  if (o.sample && !o.upload) {
    /* 回归只要小样，不弹另存为 */
    if (o.done) o.done(info)
    return info
  }
  try {
    const url = await blobToDataUrl(info.blob)
    const res = await exportBytes(mapBaseName(map.code, map.rd) + '.png', url, 'png')
    if (res && res.ok) {
      tip.show(res, '已导出 PNG 地图', info.w + '×' + info.h)
    } else if (!(res && res.canceled)) {
      ui.showToast('导出失败')
    }
    if (o.done) o.done(info)
    return info
  } catch (err) {
    ui.showToast('导出失败')
    if (o.done) o.done({ ok: false, error: 'upload_failed' })
    return { ok: false, error: 'upload_failed' }
  }
}

/* ---------------- 回归钩子 ---------------- */

function publishCtx() {
  window.__rwMapCtx = {
    /* 用 getter 而不是快照：房间卡的「在地图上定位」要按 `ctx.code === code` 判断
       "地图是不是已经在那个区了"，快照会在换区后过期。 */
    get code() { return map.code },
    order: map.derived ? map.model.byTab(map.derived.mapNames, map.listState) : [],
    focus: focusRoom,
    svgEl: () => (stageRef.value ? stageRef.value.svgEl() : null),
    exportPng,
    exportSvg: () => {
      const el = stageRef.value && stageRef.value.svgEl()
      return el && wrap.value ? svgTextFor(el, wrap.value, map.w, map.h, false) : ''
    },
    modPanel: (on) => {
      modOpen.value = !!on
      if (on) palOpen.value = false
      return modOpen.value
    },
    panel: (on) => {
      palOpen.value = !!on
      if (on) modOpen.value = false
      if (on && palRef.value) palRef.value.refreshPanel()
      return palOpen.value
    },
    setCurve: (key, value) => (palRef.value ? palRef.value.applyCurve(key, value) : null),
    setAnno: (key, on) => (palRef.value ? palRef.value.applyAnno(key, on) : null),
    geoState: () => {
      const el = stageRef.value ? stageRef.value.svgEl() : null
      return {
        open: !!el,
        stage: !!stageRef.value,
        svg: !!el,
        rooms: document.querySelectorAll('#geo-stage .rm').length,
        roomsWithName: document.querySelectorAll('#geo-stage .rm[data-room]').length,
        seen: document.querySelectorAll('#geo-stage .rm.seen').length,
        unreach: document.querySelectorAll('#geo-stage .rm.unreach').length,
        other: document.querySelectorAll('#geo-stage .rm.struct').length,
        links: document.querySelectorAll('#geo-stage .ln').length,
        inner: document.querySelectorAll('#geo-stage .ln.in').length,
        bars: document.querySelectorAll('#geo-stage .rm path[style*="--rg-b"],#geo-stage .rm path[style*="--rg-p"]').length,
        solids: document.querySelectorAll('#geo-stage .rm path[style*="--rg-solid"]').length,
        annos: document.querySelectorAll('#geo-stage .an-lb').length,
        subs: document.querySelectorAll('#geo-stage .an-sub').length,
        subLabels: document.querySelectorAll('#geo-stage .an-lb').length,
        pct: (document.getElementById('geo-pct') || {}).textContent || '',
        meta: (document.getElementById('geo-meta') || {}).textContent || '',
        panel: palOpen.value,
        sliders: document.querySelectorAll('#geo-curve input[type=range]').length,
        engine: (document.getElementById('gc-engine') || {}).value || '',
        curve: {
          mode: (document.getElementById('gc-mode') || {}).value || '',
          k: Number((document.getElementById('gc-k') || {}).value || 0),
          inner: Number((document.getElementById('gc-inner') || {}).value || 0)
        }
      }
    },
    modFill: (list) => modRef.value && modRef.value.fill(list),
    modRows: () => {
      if (!modRef.value) return []
      const rows = document.querySelectorAll('#geo-mod-list .gm-row')
      return Array.prototype.map.call(rows, (r) => ({
        key: r.getAttribute('data-modkey'),
        label: ((r.querySelector('.gm-name') || {}).textContent || '').trim(),
        tag: ((r.querySelector('.gm-tag') || {}).textContent || '').trim(),
        sub: ((r.querySelector('.gm-sub') || {}).textContent || '').trim(),
        path: ((r.querySelector('.gm-path') || {}).textContent || '').trim(),
        disabled: !!r.disabled
      }))
    },
    state: () => ({
      code: map.code,
      rooms: map.counts.total,
      seen: map.counts.seen,
      meta: map.meta,
      filter: map.listState
    })
  }
}

onMounted(() => {
  publishCtx()
  paintPalette()
})

onBeforeUnmount(() => {
  if (window.__rwMapCtx) delete window.__rwMapCtx
  map.close()
})

watch(() => map.svgSeq, () => nextTick(publishCtx))
</script>

<template>
  <div class="map-wrap" id="geo-wrap" ref="wrap">
    <div class="map-main">
      <MapSrcBar />

      <div class="map-tools">
        <span class="mlabel">区域地图</span>
        <button class="btn map-graph-btn" id="map-graph" type="button" title="把整片区域的房间画成区域拓扑图" @click="openGraph">◈ 区域拓扑</button>
        <!-- A-07：默认关。不可达房间是"这一局走不到"，不是"还没走"，
             两者混在一起会让刚起步的存档整片发灰/缺一块，所以交给用户自己开。 -->
        <button
          class="btn map-unreach-btn"
          :class="{ on: map.mapUnreach }"
          id="map-unreach"
          type="button"
          :aria-pressed="map.mapUnreach ? 'true' : 'false'"
          title="把这一局从已探索处走不到的房间画到图上（默认完全不画）"
          @click="map.setUnreach(!map.mapUnreach)"
        >不可达房间显示</button>
        <button class="btn ghost" id="geo-pal" type="button" title="本区的颜色、连线、杆子、引擎" @click="togglePal">设置</button><button class="btn ghost" id="geo-open-mod" type="button" title="在资源管理器打开这张图所属模组的根目录（一个模组可能含多个区域）" @click="toggleMod">打开模组文件夹</button>
        <button class="btn ghost map-edit-btn" id="geo-edit-open" type="button" title="人工排布这张图：拖动房间、勾掉不显示的房间；改动即时存到本机" @click="openEditor">编辑地图</button>
        <button class="btn ghost" id="geo-exp-png" type="button" title="导出 2× PNG（同一份 SVG 光栅化，像素封顶 24 MP），弹出另存为让你选位置" @click="exportPng(2)">导出 PNG</button>
        <span class="map-hint" id="geo-meta">{{ map.busyNote || (map.loading && !map.svg ? '正在算布局…' : (map.error || map.meta)) }}</span>
      </div>

      <MapStage
        ref="stageRef"
        :svg="map.svg"
        :w="map.w"
        :h="map.h"
        :seq="map.svgSeq"
        :keep-view="map.keepView"
        :filter="map.listState"
        :loading="map.loading"
        :vis-seq="map.visSeq"
        :error="map.error"
        :classes="stageClasses"
        :rev="map.rev"
        @room="onStageClickRoom"
        @stage-click="palOpen = false; modOpen = false"
      >
        <MapModPop ref="modRef" :open="modOpen" :code="map.code" @close="modOpen = false" />
        <MapPalette ref="palRef" :open="palOpen" :set-var="setVar" :apply-bg="applyBg" />
      </MapStage>
    </div>

    <MapSide :revision="map.rev" @focus="focusRoom" @room="onStageClickRoom" />

    <!-- 编辑器全屏盖在地图上。用 v-if 而不是 v-show：它的 SVG 与状态只在编辑时有意义，
         常驻会让每次地图重取都多一份 300 KB 的字符串挂在内存里。 -->
    <MapEditor v-if="edit.active" @close="() => {}" />
  </div>
</template>
