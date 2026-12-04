<script setup>
/* 左侧战役列表（`#camplist .camp`）。
 *
 * 结构与旧 renderSidebar 逐字对齐：camp-top / camp-name / camp-zh / camp-current /
 * camp-meta / camp-region(.unrec)，data-slug 与 data-tip 都保留。
 * 点击行为也一样：切角色 + 回概览页 + 收起击杀明细。
 */
import { computed } from 'vue'
import { useSession } from '../../stores/session.js'
import { useConfig } from '../../stores/config.js'

const session = useSession()
const config = useConfig()

/* 战役对象是 markRaw（见 session store 的注释），来源开关 / 口径切换只会原地
   改写每个区域的 completion，数组本身不变。所以这里显式依赖一次 rev，
   否则「分母变了，侧栏的百分比没变」——是最容易被当成"算错了"的那种假象。 */
const camps = computed(() => {
  void session.rev
  return session.campaigns
})

function regionTip(c) {
  const pos = c.denPos || '—'
  const known = c.denRegionZh && c.denRegionZh !== '未识别'
  const tail = known
    ? `${c.denRegionZh} ${c.denRegionEn || c.denRegionAbbr || ''}`.trim()
    : `缩写 ${c.denRegionAbbr || '—'}（既没有译名、也没导入这个区域的数据）`
  return `雨眠点 ${pos} → ${tail}`
}

function regionClass(c) {
  return (c.denRegionMatched || (c.denRegionZh && c.denRegionZh !== '未识别')) ? '' : ' unrec'
}

function pick(c) {
  session.selectCampaign(c.slugcat)
  session.setTab('overview')
  config.patchUi({ killsExpanded: false })
}
</script>

<template>
  <aside class="sidebar">
    <div class="sidebar-title">角色战役</div>
    <div id="camplist">
      <button
        v-for="c in camps"
        :key="c.slugcat"
        class="camp"
        :class="{ active: c.slugcat === session.selected }"
        type="button"
        :data-slug="c.slugcat"
        @click="pick(c)"
      >
        <div class="camp-top">
          <span class="camp-name">{{ c.slugcat }}</span>
          <span v-if="session.namebook.slugZh(c.slugcat)" class="camp-zh">{{ session.namebook.slugZh(c.slugcat) }}</span>
          <span v-if="session.result && c.slugcat === session.result.progression.currentSlugcat"
                class="camp-current">当前</span>
        </div>
        <div class="camp-meta">
          <span>周期 {{ c.cycle == null ? '—' : c.cycle }}</span>
          <span>业力 {{ (c.karma == null ? '—' : c.karma) + '/' + (c.karmaCap == null ? '—' : c.karmaCap) }}</span>
        </div>
        <div class="camp-region" :class="regionClass(c)" :data-tip="regionTip(c)">
          <!-- 必须写成单行：旧实现是 innerHTML 拼串（零空隙），
               模板换行会多出一个空格，snapshot 比对能抓到。 -->
          <template v-if="c.denRegionZh && c.denRegionZh !== '未识别'">{{ c.denRegionZh }}<em>{{ c.denRegionEn || c.denRegionAbbr || '' }}</em></template><template v-else>未识别<em>{{ c.denRegionAbbr || '—' }}</em></template>
        </div>
      </button>
    </div>
  </aside>
</template>
