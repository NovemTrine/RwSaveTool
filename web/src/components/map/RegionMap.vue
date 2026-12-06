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
import { useSideWidth } from '../../domain/sideWidth.js'
import { svgTextFor, pngFromSvg, blobToDataUrl, mapBaseName } from '../../domain/mapExport.js'
import { modDirs, exportBytes } from '../../api/regmap.js'

import MapStage from './MapStage.vue'
import MapSide from './MapSide.vue'
import MapSrcBar from './MapSrcBar.vue'
import MapSettings from './MapSettings.vue'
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
const setRef = ref(null)
const modRef = ref(null)
const sideRef = ref(null)
const palOpen = ref(false)
const modOpen = ref(false)
/* 右栏宽度（B4）：默认自适应 `clamp(280,24%,380)`；拖过就固定并按 `config.ui.mapSideW` 记住。
   双击分隔条复原。画布那边的重排交给 MapStage 里的 ResizeObserver，这里不用管。 */
const {
  w: sideW,
  style: sideStyle,
  dragging: sideDrag,
  onDown: onSideDown,
  onKey: onSideKey,
  reset: onSideReset
} = useSideWidth(config, 'mapSideW', { sideEl: sideRef })
/* 来源条默认收起：322px 宽会把 8 个 chip 折成六七行，比收起更占地方。 */
const srcOpen = ref(false)
/* 收起时标题行报一句「来源 8 个 · 亮 6」——不用展开也知道现在用哪套口径。
   口径与 MapSrcBar 的 chips 一致：重复层按 `hideDupSources` 收掉。 */
const srcSummary = computed(() => {
  void map.rev
  const hideDup = config.getUi('hideDupSources', true) !== false
  const list = (((map.rd && map.rd.layers) || []))
    .filter((L) => (L.sourceId || L.id) && !(L.dupOf && hideDup))
  const on = list.filter((L) => !!L.enabled).length
  return '来源 ' + list.length + ' 个 · 亮 ' + on
})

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
  /* 不传覆盖表 = 读配置。B3 之后面板在编辑器里，本页只负责"换了一张新 SVG 之后
     把已存的背景覆盖重新贴上去"（`applyBgDom` 是 0 请求的）。 */
  map.applyBgDom(el)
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
      if (on && setRef.value) setRef.value.refreshPanel()
      return palOpen.value
    },
    setCurve: (key, value) => (setRef.value ? setRef.value.applyCurve(key, value) : null),
    setAnno: (key, on) => (setRef.value ? setRef.value.applyAnno(key, on) : null),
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
        /* P5：人工重标可达的专属虚线框（`MapStage.paintMarks` 按模型贴的 class） */
        reach: document.querySelectorAll('#geo-stage .rm.reach').length,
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
    <!-- B4：画布独占左边。工具栏与来源条整块搬进右栏（右栏那个 slot），
         字号/换行由右栏的宽度决定，不再横跨整幅压在图上面。 -->
    <div class="map-main">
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
        <MapSettings ref="setRef" :open="palOpen" />
      </MapStage>
    </div>

    <!-- 右栏分隔条：4px，贴满之后它就是那条 border-left，别再额外加线。
         `role=separator` + 方向键是给"没鼠标也能调"留的兜底。 -->
    <div
      class="side-split"
      id="geo-split"
      role="separator"
      aria-orientation="vertical"
      :aria-valuenow="sideW || 0"
      :aria-valuemin="240"
      tabindex="0"
      title="拖动调整右栏宽度（双击复原 · 方向键微调）"
      :class="{ on: sideDrag }"
      @pointerdown="onSideDown"
      @dblclick="onSideReset"
      @keydown="onSideKey"
    ></div>

    <MapSide
      ref="sideRef"
      :style="sideStyle"
      :revision="map.rev"
      @focus="focusRoom"
      @room="onStageClickRoom"
    >
      <template #top>
        <!-- 来源条默认收起：322px 宽会把 8 个 chip 折成六七行，比收起更占地方。
             收起时标题行仍报「来源 8 个 · 亮 6」，不用展开也知道现在用哪套。 -->
        <div class="side-src">
          <button
            class="side-fold"
            id="map-src-toggle"
            type="button"
            :aria-expanded="srcOpen ? 'true' : 'false'"
            @click="srcOpen = !srcOpen"
          >
            <i class="side-caret">▸</i>
            <span>来源</span>
            <i class="side-note">{{ srcSummary }}</i>
          </button>
          <MapSrcBar v-show="srcOpen" />
        </div>

        <!-- 工具：六个按钮在 280–380px 里折成两行。
             ⚠️ `#geo-pal → #geo-open-mod → #geo-edit-open` 必须**连续、同父、同顺序**：
                `check_map` 用 nextElementSibling 断言它们相邻，别在中间插任何元素。 -->
        <div class="map-tools" id="map-tools">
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
          <button class="btn ghost" id="geo-pal" type="button" title="本区的模式与引擎（颜色与连线在「编辑地图」里）" @click="togglePal">设置</button><button class="btn ghost" id="geo-open-mod" type="button" title="在资源管理器打开这张图所属模组的根目录（一个模组可能含多个区域）" @click="toggleMod">打开模组文件夹</button>
          <button class="btn ghost map-edit-btn" id="geo-edit-open" type="button" title="人工排布这张图：拖动房间、勾掉不显示的房间；改动即时存到本机" @click="openEditor">编辑地图</button>
          <button class="btn ghost" id="geo-exp-png" type="button" title="导出 2× PNG（同一份 SVG 光栅化，像素封顶 24 MP），弹出另存为让你选位置" @click="exportPng(2)">导出 PNG</button>
          <!-- 回归脚本的传感器（baseline / check_map / check_archive_ui 的 wait_settle
               都在读它的 textContent，且"重排期间以「正在」开头"是约定），所以**不能删**。
               这里只把它降级成一行 11px 的次要文字。 -->
          <span class="map-hint" id="geo-meta">{{ map.busyNote || (map.loading && !map.svg ? '正在算布局…' : (map.error || map.meta)) }}</span>
        </div>
      </template>
    </MapSide>

    <!-- 编辑器全屏盖在地图上。用 v-if 而不是 v-show：它的 SVG 与状态只在编辑时有意义，
         常驻会让每次地图重取都多一份 300 KB 的字符串挂在内存里。 -->
    <MapEditor v-if="edit.active" @close="() => {}" />
  </div>
</template>
