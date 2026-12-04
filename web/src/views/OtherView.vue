<script setup>
/* 「其他」页 = 击杀分布 + 全局好感度（两段连续排，不另做二级 tab）。
 *
 * 逐字对应旧 killsHTML() + communitiesHTML()。三处不能想当然的地方：
 *
 * 1. **滑块是原生 input[type=range]**，`check_score.py` 的驱动方式是
 *    `sl.value = N; sl.dispatchEvent(new Event('input'))`。所以必须用
 *    `@input` 读 `event.target.value`，用 `v-model` 反而不行 ——
 *    v-model 在 range 上虽然也监听 input，但外部直接改 value 再派发事件时
 *    Vue 的 value 绑定会把它覆盖回去，读到的仍是旧值。
 * 2. **"其他 N 种"只在有折叠时出现**；Top N 拉到最大时不该出现这一项
 *    （`check_score.py` 用 `/其他 \d+ 种/` 判断）。
 * 3. **好感度的条是"从中间 0 点向两侧长"**：正值 left:50% 往右，负值往左。
 *    旧实现就是这么算的，换成"左对齐百分比"会让所有正负关系失真。
 */
import { computed } from 'vue'
import { useSession } from '../stores/session.js'
import { fmtNum } from '../domain/score.js'
import { variantLabel, shortEn } from '../domain/names.js'
import Donut from '../components/other/Donut.vue'

const session = useSession()

const camp = computed(() => {
  void session.rev
  return session.currentCampaign
})

const groups = computed(() => {
  const c = camp.value
  return c ? session.scorebook.killGroups(c.kills || []) : []
})

const totalKills = computed(() => groups.value.reduce((n, g) => n + g.total, 0))

const score = computed(() => (camp.value ? session.scorebook.calcScore(camp.value) : null))

const topN = computed(() => {
  const count = groups.value.length
  const n = parseInt(session.killsTopN, 10)
  const k = isNaN(n) ? 8 : n
  return Math.max(1, Math.min(k, Math.max(1, count)))
})

/* 明细表：按击杀数降序（groups 已经是），条长按第一名归一 */
const detailRows = computed(() => {
  const max = (groups.value[0] && groups.value[0].total) || 1
  return groups.value.map((g) => ({
    name: g.name,
    en: shortEn(Object.keys(g.variants || {})),
    variant: variantLabel(g),
    total: g.total,
    score: g.score || 0,
    w: Math.round(g.total / max * 100)
  }))
})

function onSlide(e) {
  session.setKillsTopN(e.target.value)
}

/* ---- 好感度 ---- */
const communities = computed(() => {
  const c = camp.value
  if (!c) return []
  return (c.communities || []).map((comm) => {
    let v = comm.values ? comm.values.EVERY : null
    if (v == null) v = 0
    const pos = (v + 1) / 2 * 100
    const clamped = Math.max(0, Math.min(100, pos))
    /* 正值从 50% 向右长，负值从 50% 向左长 —— 与旧实现同一公式 */
    const style = v >= 0
      ? { left: '50%', width: Math.max(0, clamped - 50) + '%' }
      : { left: clamped + '%', width: Math.max(0, 50 - clamped) + '%' }
    return {
      name: comm.name,
      zh: session.namebook.commZh(comm.name),
      v,
      style,
      cls: 'comm-fill' + (v >= 0 ? '' : ' neg'),
      val: (v >= 0 ? '+' : '') + v.toFixed(2)
    }
  })
})
</script>

<template>
  <div v-if="!camp" class="empty">没有可显示的战役。</div>
  <template v-else>
    <!-- 击杀分布 -->
    <div v-if="!groups.length" class="empty">这个战役还没有击杀记录。</div>
    <div v-else class="section">
      <div class="section-title"><span>击杀分布</span><span class="line"></span></div>
      <div class="kill-head">
        <span class="kh-note">{{ groups.length }} 种 · 合计 {{ totalKills }} 次 · 击杀得分 {{ fmtNum(score.killScore) }}<span v-if="score.unknownKinds">（{{ score.unknownKinds }} 种未收录按 0 分）</span></span>
        <button class="btn ghost" type="button" data-killtable="1" style="margin-left:auto" @click="session.toggleKillTable()">{{ session.killTable ? '收起明细表' : '明细表' }}</button>
      </div>
      <div class="killslider">
        <span class="ks-edge">Top 1</span>
        <input id="kill-topn" type="range" min="1" :max="groups.length" step="1" :value="topN" @input="onSlide">
        <span class="ks-edge">Top {{ groups.length }}</span>
        <span id="kill-topn-now" class="ks-now">当前：Top {{ topN }}</span>
      </div>
      <div id="kill-chart"><Donut :groups="groups" :topN="topN" /></div>

      <div v-if="session.killTable" style="margin-top:18px">
        <div v-for="(g, i) in detailRows" :key="i" class="kill">
          <div class="kill-name"><span class="kn-main">{{ g.name }}<span v-if="g.en" class="kill-en">{{ g.en }}</span></span><span v-if="g.variant" class="kill-var">{{ g.variant }}</span></div>
          <div class="kill-bar"><span :style="{ width: g.w + '%' }"></span></div>
          <div class="kill-n">{{ g.total }}<span v-if="g.score" style="color:var(--teal);font-size:10.5px"> · {{ g.score }}</span></div>
        </div>
      </div>

      <div class="format-note" style="margin-top:14px">扇形图为前 Top {{ topN }} 种单独成片，其余合并为「其他」；蓝色数字为该物种的估算得分。分数按官方剧情规则估算（食物 + 雨眠×10 − 死亡×3 − 退出×3 − 存活分钟 + 击杀分），不含神经元 / 珍珠 / 飞升等剧情加成，仅供参考。<span v-if="score.unknownKinds">另有 {{ score.unknownKinds }} 种生物未收录分值（{{ score.unknownNames.slice(0, 6).join('、') }}{{ score.unknownNames.length > 6 ? ' 等' : '' }}，共 {{ score.unknownCount }} 次），按 0 分处理。</span></div>
    </div>

    <!-- 全局好感度 -->
    <div v-if="!communities.length" class="empty">没有好感度数据。</div>
    <template v-else>
      <div class="section">
        <div class="section-title"><span>全局好感度（EVERY）</span><span class="line"></span></div>
        <div v-for="(c, i) in communities" :key="i" class="comm">
          <div class="comm-name">{{ c.zh }}<span>{{ c.name }}</span></div>
          <div class="comm-track"><div class="comm-zero"></div><div :class="c.cls" :style="c.style"></div></div>
          <div class="comm-val">{{ c.val }}</div>
        </div>
      </div>
      <div class="format-note" style="margin-top:12px">数值范围 -1 ~ 1：越高表示该生物对你越友好；负值表示敌意。</div>
    </template>
  </template>
</template>
