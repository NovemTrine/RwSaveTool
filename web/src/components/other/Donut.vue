<script setup>
/* 击杀分布环形图（`donutHTML` 的组件版）。
 *
 * 纯 SVG，没有三方库。三段几何逻辑必须与旧实现一模一样，否则像素会漂：
 *   · 半径 84、线宽 26、周长 2πR；
 *   · 每片留 1.4 的空隙（`len - 1.4`），否则相邻同色片会粘在一起；
 *   · 起点从 -90° 开始（`rotate(-90 110 110)`），否则第一片从 3 点钟方向起。
 *
 * hover 是"整圈变暗 + 当前片高亮 + 中心数字换成该物种"，与旧 bindKillsUI 一致。
 * 注意中心数字两行是**独立元素**（#dc-main / #dc-sub），check_score.py 会读它们。
 */
import { computed, ref, watchEffect } from 'vue'
import { fmtNum } from '../../domain/score.js'
import { shortEn } from '../../domain/names.js'

const props = defineProps({
  groups: { type: Array, required: true },
  topN: { type: Number, default: 8 }
})

const SLICE_COLORS = ['#63d2c4', '#e8b04a', '#e8794a', '#9b7fe8', '#5aa9e6', '#d96ba0',
  '#8fbf5a', '#c9a227', '#7fd1e8', '#b06bd9', '#e05c5c', '#88c0a0']
const OTHER_COLOR = '#6b7280'

const R = 84
const W = 26
const C = 2 * Math.PI * R

const focusIdx = ref(null)

const total = computed(() => props.groups.reduce((n, g) => n + g.total, 0))

const k = computed(() => {
  let n = parseInt(props.topN, 10)
  if (isNaN(n)) n = 8
  const count = props.groups.length
  if (count < 1) return 1
  return Math.max(1, Math.min(n, count))
})

/* 扇区 + 图例项。超过 Top N 的合并成「其他 N 种」——这一项是灰的，
   且名字里带数量，用户才知道被折叠了多少。 */
const items = computed(() => {
  const t = total.value
  const shown = props.groups.slice(0, k.value)
  const rest = props.groups.slice(k.value)
  const out = []
  let start = 0

  shown.forEach((g, i) => {
    const len = t ? g.total / t * C : 0
    out.push({
      idx: out.length,
      name: g.name,
      en: shortEn(Object.keys(g.variants || {})),
      total: g.total,
      score: g.score || 0,
      color: SLICE_COLORS[i % SLICE_COLORS.length],
      other: false,
      dash: Math.max(0, len - 1.4).toFixed(2) + ' ' + (C - Math.max(0, len - 1.4)).toFixed(2),
      offset: (-start).toFixed(2),
      pctText: t ? (g.total / t * 100).toFixed(1) : '0.0'
    })
    start += len
  })

  if (rest.length) {
    const sum = rest.reduce((n, g) => n + g.total, 0)
    const score = rest.reduce((n, g) => n + (g.score || 0), 0)
    const len = t ? sum / t * C : 0
    out.push({
      idx: out.length,
      name: '其他 ' + rest.length + ' 种',
      en: '',
      total: sum,
      score,
      color: OTHER_COLOR,
      other: true,
      dash: Math.max(0, len - 1.4).toFixed(2) + ' ' + (C - Math.max(0, len - 1.4)).toFixed(2),
      offset: (-start).toFixed(2),
      pctText: t ? (sum / t * 100).toFixed(1) : '0.0'
    })
  }
  return out
})

const centerMain = computed(() => {
  const it = focusIdx.value == null ? null : items.value[focusIdx.value]
  return fmtNum(it ? it.total : total.value)
})

const centerSub = computed(() => {
  const it = focusIdx.value == null ? null : items.value[focusIdx.value]
  if (!it) return '总击杀'
  const t = total.value
  return it.name + ' · ' + (t ? (it.total / t * 100).toFixed(1) : '0.0') + '%' +
    (it.score ? ' · ' + fmtNum(it.score) + ' 分' : '')
})

const dimmed = computed(() => focusIdx.value != null)

/* 把扇区数报给回归钩子。旧实现是全局 `lastSlices`，`__rwTest.sliceCount()` 读它；
   这里换个方向：组件渲染完主动写回一个模块级值。
   为什么不放在 store：扇区数是**渲染产物**（受 Top N 影响），不是业务状态。 */
watchEffect(() => {
  if (typeof window !== 'undefined' && window.__rwSlices) window.__rwSlices(items.value.length)
})
</script>

<template>
  <div class="empty" v-if="!total">没有击杀数据</div>
  <div v-else class="donut-wrap">
    <svg class="donut-svg" :class="{ dimall: dimmed }" id="donut" viewBox="0 0 220 220" role="img" aria-label="击杀分布环形图">
      <circle
        v-for="it in items" :key="it.idx" class="slice" :class="{ on: focusIdx === it.idx }"
        :data-slice="it.idx" cx="110" cy="110" :r="R" fill="none" :stroke="it.color"
        :stroke-width="W" :stroke-dasharray="it.dash" :stroke-dashoffset="it.offset"
        transform="rotate(-90 110 110)"
        @mouseenter="focusIdx = it.idx" @mouseleave="focusIdx = null"
      ></circle>
      <text class="dc-main" id="dc-main" x="110" y="106">{{ centerMain }}</text>
      <text class="dc-sub" id="dc-sub" x="110" y="128">{{ centerSub }}</text>
    </svg>
    <div id="donut-legend" class="donut-legend" :class="{ dense: items.length > 20 }">
      <div
        v-for="it in items" :key="it.idx" class="dl-row" :class="{ other: it.other, hl: focusIdx === it.idx }"
        :data-lg="it.idx" :data-tip="it.en || null"
        @mouseenter="focusIdx = it.idx" @mouseleave="focusIdx = null"
      ><span class="dl-dot" :style="{ background: it.color }"></span><span class="dl-name">{{ it.name }}</span><span class="dl-num">{{ it.total }} · {{ it.pctText }}%</span><span class="dl-score">{{ it.score ? it.score + ' 分' : '—' }}</span></div>
    </div>
  </div>
</template>
