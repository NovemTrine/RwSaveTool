<script setup>
/* 结果区外壳：meta 卡 + 侧栏 + 详情（头部 / 标签 / 视图）。
 *
 * `#detail-head` 的结构与旧 renderDetail 对齐：detail-title / detail-sub / sub-region
 * / hero-stats（周期·食物·业力·死亡·生存）。数值全部取自已解析的 result，
 * 不做任何再加工 —— P2 的验收标准是"同一个存档，数字一字不差"。
 */
import { computed } from 'vue'
import { useSession } from '../../stores/session.js'
import MetaCard from './MetaCard.vue'
import CampaignList from './CampaignList.vue'
import TabBar from './TabBar.vue'

import OverviewView from '../../views/OverviewView.vue'
import RegionsView from '../../views/RegionsView.vue'
import StatsView from '../../views/StatsView.vue'
import OtherView from '../../views/OtherView.vue'

const session = useSession()

const camp = computed(() => {
  void session.rev
  return session.currentCampaign
})

const regionKnown = computed(() => {
  const c = camp.value
  if (!c) return false
  return !!(c.denRegionMatched || (c.denRegionZh && c.denRegionZh !== '未识别'))
})

const viewMap = {
  overview: OverviewView,
  regions: RegionsView,
  stats: StatsView,
  other: OtherView
}

const currentView = computed(() => viewMap[session.tab] || OverviewView)

function heroStat(k, v, suffix) {
  const val = (v == null || v === '') ? '—' : v
  return { k, val, suffix: suffix || '' }
}

const heroStats = computed(() => {
  const c = camp.value
  if (!c) return []
  return [
    heroStat('周期', c.cycle),
    heroStat('食物', c.food),
    heroStat('业力', c.karma == null ? '—' : c.karma, c.karmaCap == null ? '' : ' / ' + c.karmaCap),
    heroStat('死亡', c.deaths),
    heroStat('生存', c.survives)
  ]
})
</script>

<template>
  <section id="result" class="result">
    <MetaCard />

    <div class="result-grid">
      <CampaignList />

      <main class="detail">
        <div class="detail-head" id="detail-head">
          <template v-if="camp">
            <div class="detail-title">
              <h2>{{ camp.slugcat }}</h2>
              <span v-if="session.namebook.slugZh(camp.slugcat)" class="zh">{{ session.namebook.slugZh(camp.slugcat) }}</span>
            </div>
            <div class="detail-sub">
              种子 {{ camp.seed || '—' }} · 雨眠点 {{ camp.denPos || '—' }}
              <span class="sub-region" :class="{ unrec: !regionKnown }">（<template
                v-if="camp.denRegionZh && camp.denRegionZh !== '未识别'">{{ camp.denRegionZh }}<template
                  v-if="camp.denRegionEn"> / {{ camp.denRegionEn }}</template> {{ camp.denRegionAbbr || '' }}</template><template
                v-else>未识别区域 {{ camp.denRegionAbbr || '—' }}</template>）</span>
              · 区域 {{ camp.regions.length }}
            </div>
            <div class="hero-stats">
              <div v-for="s in heroStats" :key="s.k" class="hero-stat">
                <div class="k">{{ s.k }}</div>
                <div class="v">{{ s.val }}<small v-if="s.suffix">{{ s.suffix }}</small></div>
              </div>
            </div>
          </template>
        </div>

        <TabBar />

        <div class="detail-body" id="detail-body">
          <component :is="currentView" />
        </div>
      </main>
    </div>
  </section>
</template>
