<script setup>
/* 「颜色和连线」面板 —— B3 从「设置」浮层迁过来的三块，现在只挂在**编辑器右栏**。
 *
 *   1. **调色板（16 项）** —— 整区统一，写 `--rg-*` 到 `#geo-wrap`，纯 CSS 变量；
 *   2. **连线 / 杆子（6 滑杆）** —— 进 `regmap_svg` 的参数，**要重新取图**（布局缓存命中）；
 *   3. **背景取色（按组）** —— **不重新取图**，只改每间房 `<g>` 的 `--rg-air` / `--rg-cg`。
 *
 * 三条从旧实现继承、改动前必读的约定：
 *
 * 1. **配置键沿用** `regmapColors` / `regmapCurve` / `regmapBgOverride`。
 *    新开一套会让「地图页调过的色」和「编辑器里调的色」分叉 —— 两边读的是同一份 config。
 * 2. **`c`（背景结构）默认下发空值**：只有用户改过才设 `--rg-c`，否则会盖掉每间房
 *    按子区域派生的 `--rg-cg`（V1.24 №9b 修的就是这个）。
 * 3. **「经典」预设已删**（B3）。它当年是"把 16 个色**写进配置**"，所以删按钮不会
 *    清掉老用户那套色 —— 那是当时的显式选择，继续生效是对的，别当 bug 修。
 *    「默认」保留同一段逻辑，改名「还原本区配色」；双击单个色块只恢复那一项。
 */
import { computed, ref, watch } from 'vue'
import { useMap } from '../../stores/map.js'
import { useConfig } from '../../stores/config.js'
import { RG_ITEMS, RG_FALLBACK, paletteOf, bgMapOf } from '../../domain/mapPalette.js'
import { curveOf } from '../../api/regmap.js'

const props = defineProps({
  /* 「颜色和连线」是否展开。收起时不刷新内部状态，展开时再对齐一次。 */
  open: { type: Boolean, default: false },
  /* 写 `--rg-*` 的落点。不传就自己找 `#geo-wrap`（编辑器是它的子节点，变量能继承进去）。 */
  setVar: { type: Function, default: null },
  /* 背景取色上屏。不传就什么都不做（面板仍会写配置）。 */
  applyBg: { type: Function, default: null }
})

const map = useMap()
const config = useConfig()

const code = computed(() => map.code)
const pal = computed(() => paletteOf(config.getUi('regmapColors', {}), code.value))
const custom = ref({})
const cv = ref(curveOf({}))
const bg = ref({})

function refresh() {
  const all = config.getUi('regmapColors', {}) || {}
  custom.value = Object.assign({}, all[code.value] || {})
  cv.value = curveOf(map.curve)
  bg.value = bgMapOf(config.getUi('regmapBgOverride', {}), code.value)
}

watch(() => props.open, (v) => { if (v) refresh() }, { immediate: true })
watch(code, () => refresh())

/* ---------------- 色卡 ---------------- */

function setVar(name, value) {
  if (props.setVar) { props.setVar(name, value); return }
  const el = document.getElementById('geo-wrap')
  if (!el) return
  if (value) el.style.setProperty(name, value)
  else el.style.removeProperty(name)
}

function setColor(key, value) {
  custom.value = Object.assign({}, custom.value, { [key]: value })
  setVar('--rg-' + key, value)
}

function saveColors() {
  const all = Object.assign({}, config.getUi('regmapColors', {}) || {})
  all[code.value] = Object.assign({}, custom.value)
  config.patchUi({ regmapColors: all })
}

/* 还原整区配色（原「默认」）：清掉本区自定义，回落到后端按区域调色板派生。
   这是 16 项里改坏了之后**唯一**的界面内退路，别当"预设按钮"删掉。 */
function resetPalette() {
  const all = Object.assign({}, config.getUi('regmapColors', {}) || {})
  delete all[code.value]
  custom.value = {}
  config.patchUi({ regmapColors: all })
  syncPaletteVars()
}

/* 双击色块 = 只把这一项恢复自动（16 项里改错一个不用全清）。 */
function clearColor(key) {
  if (!custom.value[key]) return
  const next = Object.assign({}, custom.value)
  delete next[key]
  custom.value = next
  const all = Object.assign({}, config.getUi('regmapColors', {}) || {})
  if (Object.keys(next).length) all[code.value] = next
  else delete all[code.value]
  config.patchUi({ regmapColors: all })
  syncPaletteVars()
}

/* 把整张色卡刷到 wrap 上。`c`（背景结构）为空时要**移除**变量，
   否则会盖掉每间房按子区域派生的 `--rg-cg`。 */
function syncPaletteVars() {
  const p = pal.value
  RG_ITEMS.forEach((it) => {
    const v = it[0] === 'c' ? (custom.value.c || '') : (p[it[0]] || '')
    setVar('--rg-' + it[0], v || null)
  })
}

/* ---------------- 连线 / 杆子 ---------------- */

const ROWS = [
  { key: 'k', label: '曲率', id: 'gc-k', min: 0, max: 1.2, step: 0.02 },
  { key: 'min', label: '最短', id: 'gc-min', min: 0, max: 20, step: 0.5 },
  { key: 'max', label: '最长', id: 'gc-max', min: 0, max: 200, step: 5 },
  { key: 'width', label: '线宽', id: 'gc-width', min: 0, max: 4, step: 0.1 },
  { key: 'inner', label: '室内', id: 'gc-inner', min: 0, max: 1, step: 0.05 },
  { key: 'bar', label: '杆粗', id: 'gc-bar', min: 0.5, max: 1.6, step: 0.05 }
]

function label(k, v) {
  if (k === 'width') return v === 0 ? '自动' : v
  if (k === 'max') return v === 0 ? '不限' : v
  if (k === 'inner') return v >= 1 ? '不分段' : v
  return v
}

function onSlider(key, ev) {
  cv.value = Object.assign({}, cv.value, { [key]: parseFloat(ev.target.value) })
}

function onSlideEnd(key, ev) {
  const v = parseFloat(ev.target.value)
  map.setCurve(Object.assign({}, cv.value, { [key]: v }))
}

function resetCurve() {
  cv.value = curveOf({})
  map.setCurve({})
}

/* ---------------- 背景取色（不重取图） ---------------- */

const subs = computed(() => (map.bgGroups || []).filter((g) => g.sub))
const mainValue = computed(() => bg.value[''] || map.geoAir || RG_FALLBACK.air)

function saveBg() {
  const all = Object.assign({}, config.getUi('regmapBgOverride', {}) || {})
  const m = {}
  Object.keys(bg.value).forEach((k) => { if (bg.value[k]) m[k] = bg.value[k] })
  if (Object.keys(m).length) all[code.value] = m
  else delete all[code.value]
  config.patchUi({ regmapBgOverride: all })
}

function setBg(sub, value) {
  const next = Object.assign({}, bg.value)
  if (value) next[sub] = value
  else delete next[sub]
  bg.value = next
  if (props.applyBg) props.applyBg()
}

function clearBg(sub) {
  setBg(sub, '')
  saveBg()
}

function resetBg() {
  bg.value = {}
  saveBg()
  if (props.applyBg) props.applyBg()
}

const note = computed(() => '只影响 ' + code.value + '；可通行与背景结构默认取区域调色板')

/* 回归钩子用：等价于「拖滑杆 + change」。
 *   mode → 字符串（'normal' | 'center' | 'straight'），不能 parseFloat
 *   其余 → 数字滑杆
 * 以前一律 `parseFloat`，于是 `geoSet('mode','straight')` 写进去的是 NaN。 */
function applyCurve(key, value) {
  const next = Object.assign({}, cv.value)
  next[key] = key === 'mode' ? String(value || 'normal') : parseFloat(value)
  if (key === 'mode' && ['normal', 'center', 'straight'].indexOf(next[key]) < 0) next[key] = 'normal'
  cv.value = next
  map.setCurve(next)
  return next
}

/* 当前编辑中的覆盖表 —— 背景取色要**立刻**上屏，不能等 patchUi 落盘后
   再让 applyBgDom 去读配置（那样读到的是上一版，表现为"拖了没反应"）。 */
function currentBg() { return bg.value }

defineExpose({ applyCurve, refreshPanel: refresh, currentBg, resetPalette, clearColor })
</script>

<template>
  <div class="ed-colors-body" id="ed-colors-body">
    <div class="rp-head">
      <span>本区配色</span>
      <button
        class="btn ghost"
        id="ed-pal-reset"
        data-rgpreset="def"
        type="button"
        title="清掉本区自定义，回到区域调色板提取色（按子区域派生）"
        @click="resetPalette"
      >还原本区配色</button>
    </div>

    <div class="rp-grid" id="geo-pal-grid">
      <label
        v-for="it in RG_ITEMS"
        :key="it[0]"
        class="rp-item"
        :title="(custom[it[0]] ? '已改（双击恢复自动）' : '双击恢复自动') + ' · ' + it[1]"
        @dblclick.prevent.stop="clearColor(it[0])"
      >
        <input type="color" :data-rgk="it[0]" :value="pal[it[0]] || '#000000'" @input="setColor(it[0], $event.target.value)" @change="saveColors">
        <span>{{ it[1] }}</span>
        <span v-if="custom[it[0]]" class="rp-off">改</span>
      </label>
    </div>

    <div class="geo-curve" id="geo-curve">
      <div class="gc-head"><span>连线 / 杆子</span>
        <button class="btn ghost" id="geo-curve-reset" type="button" title="回到默认参数" @click="resetCurve">还原</button>
      </div>
      <label v-for="r in ROWS" :key="r.key" class="gc-row">
        <span>{{ r.label }}</span>
        <input :id="r.id" type="range" :min="r.min" :max="r.max" :step="r.step" :value="cv[r.key]" @input="onSlider(r.key, $event)" @change="onSlideEnd(r.key, $event)">
        <i class="gc-v" :id="r.id + '-v'">{{ label(r.key, cv[r.key]) }}</i>
      </label>
      <div class="gc-hint">模式与引擎在「设置」里（它们不常改，也不该占这块）</div>
    </div>

    <div class="geo-bg" id="geo-bg">
      <div class="gb-head"><span title="本区的「可通行」底色：主体与每个子区域可以分别指定">背景取色</span>
        <button class="btn ghost" id="geo-bg-reset" type="button" title="全部回到调色板提取色" @click="resetBg">还原</button>
      </div>
      <label class="gb-row" title="本区主体（没有子区域归属的房间）">
        <span>主体</span>
        <input type="color" id="gc-bg" :value="mainValue" @input="setBg('', $event.target.value)" @change="saveBg">
        <i class="gb-v" :class="{ 'can-clear': !!bg[''] }" :title="bg[''] ? '点一下回到自动' : '自动：由本区调色板的「可通行」提取'" @click.prevent.stop="bg[''] && clearBg('')">{{ bg[''] ? '已改' : '自动' }}</i>
      </label>
      <div id="gc-bg-subs">
        <label v-for="g in subs" :key="g.sub" class="gb-row" :title="g.sub + '（子区域）'">
          <span>{{ g.sub }}</span>
          <input type="color" :data-sbg="g.sub" :value="bg[g.sub] || g.auto || g.air" @input="setBg(g.sub, $event.target.value)" @change="saveBg">
          <i class="gb-v" :class="{ 'can-clear': !!bg[g.sub] }" :data-sclear="g.sub" :title="bg[g.sub] ? '点一下回到自动' : '自动：由本区调色板 / 子区域名派生'" @click.prevent.stop="bg[g.sub] && clearBg(g.sub)">{{ bg[g.sub] ? '已改' : '自动' }}</i>
        </label>
      </div>
    </div>

    <div class="geo-pal-note" id="geo-pal-note">{{ note }}</div>
  </div>
</template>
