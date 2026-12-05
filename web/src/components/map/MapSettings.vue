<script setup>
/* 「本区设置」浮层 —— B3 之后只剩三件东西：
 *
 *   1. 「其他房间同不可达一并显示」（依附工具栏的「不可达房间显示」按钮）；
 *   2. 模式（连线怎么绕过房间：沿门法线 / 中心 / 直连）；
 *   3. 引擎（legacy 贴合 / zq / exp）。
 *
 * 调色板、连线滑杆、背景取色在 B3 迁到了编辑器的「颜色和连线」（`MapColors.vue`），
 * 标注开关则整段删除（`anno` 冻结为 `{sub:1, labels:1}`，`regmapAnno` 不再读配置）。
 * 但**能力保留**：`applyCurve` / `applyAnno` 仍然对外暴露 —— `__rwMapCtx.setCurve`
 * / `setAnno` 是 `check_regmap_tune` 与 `check_regmap_anno --shot` 的驱动入口，
 * 删了它们，这两条只能改脚本去点不存在的控件。
 *
 * 为什么模式 / 引擎留在这里而不是跟着滑杆走：它们不是"调参"，是**换算法**，
 * 换完之后要看整张图的观感 —— 而编辑器里看的是人工排布，不适合判断这事。
 */
import { computed, ref, watch } from 'vue'
import { useMap } from '../../stores/map.js'
import { curveOf, annoOf } from '../../api/regmap.js'

const props = defineProps({
  open: { type: Boolean, default: false }
})

const map = useMap()

const code = computed(() => map.code)
const cv = ref(curveOf({}))
const ann = ref(annoOf(null))
const engine = ref('')

function refresh() {
  cv.value = curveOf(map.curve)
  ann.value = annoOf(map.anno)
  engine.value = map.engine || ''
}

watch(() => props.open, (v) => { if (v) refresh() }, { immediate: true })
watch(code, () => refresh())

function onMode(ev) {
  applyCurve('mode', ev.target.value)
}

function onEngine(ev) {
  applyCurve('engine', ev.target.value)
}

function onOther(ev) {
  map.setOther(ev.target.checked)
}

/* `applyCurve` 同时是 `__rwTest.geoSet(key, value)` 的落点，所以它得认三种值：
 *   engine → 走 setEngine（它是**独立**的 regmap_svg 参数，不在 curve 里）
 *   mode   → 字符串（'normal' | 'center' | 'straight'），不能 parseFloat
 *   其余   → 数字滑杆（滑杆搬进编辑器了，但钩子仍然走这里 —— 脚本不关心控件在哪）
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

/* 控件已删，能力保留：脚本 / 调试仍可运行时切换 `anno`（不读配置、也不写配置）。 */
function applyAnno(key, on) {
  const next = Object.assign({}, ann.value, { [key]: on ? 1 : 0 })
  ann.value = next
  map.setAnno(next)
  return next
}

function refreshPanel() { refresh() }

defineExpose({ applyCurve, applyAnno, refreshPanel })
</script>

<template>
  <div class="geo-pal-pop" id="geo-pal-pop" :hidden="!open" @click.stop>
    <div class="geo-pal-head"><span>本区设置</span></div>

    <!-- A-09：这一项跟「不可达房间显示」按钮配合——按钮亮着且这里勾上，
         才把「其他房间」一起画出来。默认不勾。 -->
    <label class="gc-check" title="只有别的角色战役才到得了的房间，勾上后跟不可达房间一起画到图上">
      <input type="checkbox" id="geo-other" :checked="map.mapOtherRooms" @change="onOther">
      <span>其他房间同不可达一并显示</span>
    </label>

    <div class="geo-curve" id="geo-engine-block">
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
      <div class="gc-hint">颜色 / 连线粗细 / 背景取色在「编辑地图 → 颜色和连线」</div>
    </div>

    <div class="geo-pal-note" id="geo-pal-note">只影响 {{ code }}；这里不含配色（已迁到编辑器）</div>
  </div>
</template>
