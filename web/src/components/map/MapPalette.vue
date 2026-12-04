<script setup>
/* 地图「设置」浮层：本区色卡 + 连线/杆子 + 标注 + 背景取色。
 *
 * 四组设置的作用面完全不同，混在一起最容易改错：
 *
 *   · **色卡（16 项）** —— 整区统一，写 `--rg-*` 到 `#geo-wrap`，纯 CSS 变量；
 *   · **连线 / 杆子 / 引擎** —— 进 `regmap_svg` 的参数，**要重新取图**（布局缓存命中，只重拼串）；
 *   · **标注（子区域色 / 子区域名）** —— 同上，也要重新取图；
 *   · **背景取色（按组）** —— **不重新取图**，只改每间房 `<g>` 的 `--rg-air` / `--rg-cg`。
 *     这是 V1.24 的核心修复：以前改一次颜色要重算 1–2 秒并整块换 DOM，
 *     看起来像"地图重画了一遍、房间还换了位置"。
 */
import { computed, ref, watch } from 'vue'
import { useMap } from '../../stores/map.js'
import { useConfig } from '../../stores/config.js'
import { RG_ITEMS, RG_CLASSIC, RG_FALLBACK, paletteOf, bgMapOf } from '../../domain/mapPalette.js'
import { curveOf, annoOf, CURVE_DEF, ANNO_DEF } from '../../api/regmap.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  setVar: { type: Function, default: null },
  applyBg: { type: Function, default: null }
})
const emit = defineEmits(['close'])

const map = useMap()
const config = useConfig()

const code = computed(() => map.code)
const pal = computed(() => paletteOf(config.getUi('regmapColors', {}), code.value))
const custom = ref({})
const cv = ref(curveOf({}))
const ann = ref(annoOf(null))
const engine = ref('')
const bg = ref({})

/* 三项设置的真值在 store（会话级），不在 config —— 见 stores/map.js 的说明：
   旧界面启动时不回填这三项，迁移要保持一致。 */
function refresh() {
  const all = config.getUi('regmapColors', {}) || {}
  custom.value = Object.assign({}, all[code.value] || {})
  cv.value = curveOf(map.curve)
  ann.value = annoOf(map.anno)
  engine.value = map.engine || ''
  bg.value = bgMapOf(config.getUi('regmapBgOverride', {}), code.value)
}

watch(() => props.open, (v) => { if (v) refresh() }, { immediate: true })
watch(code, () => refresh())

/* ---------------- 色卡 ---------------- */

function setColor(key, value) {
  custom.value = Object.assign({}, custom.value, { [key]: value })
  if (props.setVar) props.setVar('--rg-' + key, value)
}

function saveColors() {
  const all = Object.assign({}, config.getUi('regmapColors', {}) || {})
  all[code.value] = Object.assign({}, custom.value)
  config.patchUi({ regmapColors: all })
}

function preset(kind) {
  const all = Object.assign({}, config.getUi('regmapColors', {}) || {})
  if (kind === 'classic') {
    const next = {}
    RG_ITEMS.forEach((it) => { next[it[0]] = RG_CLASSIC[it[0]] || RG_FALLBACK[it[0]] })
    all[code.value] = next
    custom.value = Object.assign({}, next)
  } else {
    /* 「默认」干的就是原来「还原」的事：清掉本区自定义，回到后端按区域调色板提取 */
    delete all[code.value]
    custom.value = {}
  }
  config.patchUi({ regmapColors: all })
  syncPaletteVars()
}

/* 把整张色卡刷到 wrap 上。`c`（背景结构）为空时要**移除**变量，
   否则会盖掉每间房按子区域派生的 `--rg-cg`。 */
function syncPaletteVars() {
  if (!props.setVar) return
  const p = pal.value
  RG_ITEMS.forEach((it) => {
    const v = it[0] === 'c' ? (custom.value.c || '') : (p[it[0]] || '')
    props.setVar('--rg-' + it[0], v || null)
  })
}

/* ---------------- 连线 / 引擎 ---------------- */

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

function onMode(ev) {
  applyCurve('mode', ev.target.value)
}

function resetCurve() {
  /* 三个地方要一起回到默认：面板上的滑杆/下拉（cv / engine）、store、后端配置。
     只改 store 的话，下拉还停在用户刚选的那一项 —— 看着像没还原。 */
  cv.value = curveOf({})
  engine.value = ''
  map.setCurve({})
  map.setEngine('')
}

function onEngine(ev) {
  applyCurve('engine', ev.target.value)
}

/* ---------------- 标注 ---------------- */

function onAnno(key, checked) {
  map.setAnno(Object.assign({}, ann.value, { [key]: checked ? 1 : 0 }))
}

function resetAnno() {
  map.setAnno(null)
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

function onOther(ev) {
  map.setOther(ev.target.checked)
}

const note = computed(() => '只影响 ' + code.value + '；可通行与背景结构默认取区域调色板')

/* 回归钩子用：等价于「拖滑杆 + change」与「点勾选框」。
   走同一条写入路径（patchUi → reloadGeometry），不另开一条捷径。 */
/* `applyCurve` 同时是 `__rwTest.geoSet(key, value)` 的落点，所以它得认三种值：
 *   engine → 走 setEngine（它是**独立**的 regmap_svg 参数，不在 curve 里）
 *   mode   → 字符串（'normal' | 'center' | 'straight'），不能 parseFloat
 *   其余   → 数字滑杆
 * 以前一律 `parseFloat`，于是 `geoSet('mode','straight')` 写进去的是 NaN、
 * `geoSet('engine','legacy')` 干脆没人接 —— check_regmap_tune 的三条就是这么红的。 */
function applyCurve(key, value) {
  if (key === 'engine') {
    engine.value = String(value || '')
    map.setEngine(engine.value)
    return cv.value
  }
  const next = Object.assign({}, cv.value)
  next[key] = key === 'mode' ? String(value || 'normal') : parseFloat(value)
  if (key === 'mode' && ['normal', 'center', 'straight'].indexOf(next[key]) < 0) next[key] = 'normal'
  cv.value = next
  map.setCurve(next)
  return next
}

function applyAnno(key, on) {
  const next = Object.assign({}, ann.value, { [key]: on ? 1 : 0 })
  ann.value = next
  map.setAnno(next)
  return next
}

function refreshPanel() { refresh() }

/* 当前编辑中的覆盖表 —— 背景取色要**立刻**上屏，不能等 patchUi 落盘后
   再让 applyBgDom 去读配置（那样读到的是上一版，表现为"拖了没反应"）。 */
function currentBg() { return bg.value }

defineExpose({ applyCurve, applyAnno, refreshPanel, currentBg })
</script>

<template>
  <div class="geo-pal-pop" id="geo-pal-pop" :hidden="!open" @click.stop>
    <div class="geo-pal-head">
      <span>本区设置</span>
      <button class="btn ghost" data-rgpreset="def" type="button" title="清掉本区自定义，回到区域调色板提取色（按子区域派生）" @click="preset('def')">默认</button>
      <button class="btn ghost" data-rgpreset="classic" type="button" title="旧版地图配色（青底黄管），仅作对照" @click="preset('classic')">经典</button>
    </div>

    <!-- A-09：这一项跟「不可达房间显示」按钮配合——按钮亮着且这里勾上，
         才把「其他房间」一起画出来。默认不勾。 -->
    <label class="gc-check" title="只有别的角色战役才到得了的房间，勾上后跟不可达房间一起画到图上">
      <input type="checkbox" id="geo-other" :checked="map.mapOtherRooms" @change="onOther">
      <span>其他房间同不可达一并显示</span>
    </label>

    <div class="rp-grid" id="geo-pal-grid">
      <label v-for="it in RG_ITEMS" :key="it[0]" class="rp-item">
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
      <label class="gc-row"><span>模式</span>
        <select id="gc-mode" :value="cv.mode" @change="onMode">
          <option value="normal">沿门法线</option><option value="center">沿房间中心</option><option value="straight">直连</option>
        </select>
      </label>
      <label class="gc-row"><span>引擎</span>
        <select id="gc-engine" :value="engine || 'legacy'" @change="onEngine">
          <option value="legacy">legacy（贴合）</option>
          <option value="zq">zq（门对齐+松弛）</option>
          <option value="exp">exp（实验·局部搜索）</option>
        </select>
      </label>
    </div>

    <div class="geo-anno" id="geo-anno">
      <div class="ga-head"><span>标注</span>
        <button class="btn ghost" id="geo-anno-reset" type="button" title="回到默认开关" @click="resetAnno">默认</button>
      </div>
      <div class="ga-grid">
        <label title="按子区域给房间铺不同的可通行底色"><input type="checkbox" data-ga="sub" :checked="!!ann.sub" @change="onAnno('sub', $event.target.checked)"><span>子区域色</span></label>
        <label title="在子区域中心写上名字"><input type="checkbox" data-ga="labels" :checked="!!ann.labels" @change="onAnno('labels', $event.target.checked)"><span>子区域名</span></label>
      </div>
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
