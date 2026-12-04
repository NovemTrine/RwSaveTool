<script setup>
/* 概览页 —— P2 第一段：基础进度 / 统计 / 时间统计。
 *
 * 字段顺序、`?` 说明图标、格式化方式与旧 overviewHTML() 逐字对齐。
 * 验收靠 web/test/visual/snapshot.py + compare.py：新旧界面同存档抓 DOM 文本比对。
 *
 * 注意模板里 `.k` 与 `.v` 必须写成**单行**：Vue 会压缩空白但会保留换行产生的空隙，
 * 而旧界面是 innerHTML 拼串（零空白）。多一个空格就会让比对失败 —— 实测踩过。
 */
import { computed } from 'vue'
import { useSession } from '../stores/session.js'
import { lifetime, fmtHMS, sumKills } from '../domain/score.js'
import { FIELD_DOCS } from '../domain/fieldDocs.js'

const session = useSession()

const c = computed(() => {
  void session.rev   // markRaw：口径/来源变化后要能被看见
  return session.currentCampaign
})

function tip(key) {
  return key && FIELD_DOCS[key] ? FIELD_DOCS[key] : ''
}

function stat(k, v, tipKey, suffix) {
  return { k, v: (v == null || v === '') ? '—' : v, tip: tip(tipKey), suffix: suffix || '' }
}

const basicStats = computed(() => {
  const camp = c.value
  if (!camp) return []
  return [
    stat('种子 SEED', camp.seed || '—', 'seed'),
    stat('周期 CYCLENUM', camp.cycle, 'cycle', ' 天'),
    stat('食物 FOOD', camp.food, 'food'),
    stat('雨眠点 DENPOS', camp.denPos || '—', 'den'),
    { region: true, tip: tip('denRegion') },
    stat('上一雨眠点', camp.lastDenPos || '—', 'lastDen'),
    stat('业力 KARMA',
      (camp.karma == null ? '—' : camp.karma) + ' / ' + (camp.karmaCap == null ? '—' : camp.karmaCap),
      'karma', camp.reinforced ? ' 强化' : ''),
    stat('神经元发光 HASTHEGLOW', camp.hasGlow ? '是' : '否', 'glow'),
    stat('交流印记 HASTHEMARK', camp.hasMark ? '是' : '否', 'mark')
  ]
})

const stats = computed(() => {
  const camp = c.value
  if (!camp) return []
  return [
    stat('死亡 DEATHS', camp.deaths, 'deaths'),
    stat('生存 SURVIVES', camp.survives, 'survives'),
    stat('退出 QUITS', camp.quits, 'quits'),
    stat('总食物 TOTFOOD', camp.totalFood, 'totalFood'),
    stat('击杀总数', sumKills(session.scorebook.killGroups(camp.kills)), 'kills', ' 次'),
    stat('幼崽伙伴', camp.friends, 'friends'),
    stat('数据版本', (camp.version || '—') + ' / ' + (camp.worldVersion || '—'), 'worldVersion')
  ]
})

const lt = computed(() => (c.value ? lifetime(c.value) : null))

const timeStats = computed(() => {
  const v = lt.value
  if (!v) return []
  return [
    stat('总时长', v.total == null ? '—' : fmtHMS(v.total), 'totalTime'),
    stat('存活时长 TOTTIME', v.alive == null ? '—' : fmtHMS(v.alive), 'aliveTime'),
    stat('死亡相关时长 DEATHTIME', v.dead == null ? '—' : fmtHMS(v.dead), 'deathTime'),
    stat('存活占比', v.pct == null ? '—' : v.pct.toFixed(1) + '%', 'alivePct')
  ]
})

const alivePct = computed(() => {
  const v = lt.value
  if (!v || v.pct == null) return null
  return Math.max(0, Math.min(100, v.pct))
})

const regionBadge = computed(() => {
  const camp = c.value
  if (!camp) return ''
  return camp.denRegionMatched ? '' : ('缩写 ' + (camp.denRegionAbbr || '—'))
})

const regionUnmatched = computed(() => !(c.value && c.value.denRegionMatched))
</script>

<template>
  <div v-if="!c" class="empty">没有可显示的战役。</div>
  <template v-else>
    <div class="section">
      <div class="section-title"><span>基础进度</span><span class="line"></span></div>
      <div class="stat-grid">
        <template v-for="(s, i) in basicStats" :key="i">
          <!-- 所在区域是唯一一格双行（中文 + 英文） -->
          <div v-if="s.region" class="stat">
            <div class="k">所在区域<span class="q" :data-tip="s.tip">?</span></div>
            <div class="v region" :class="{ unrec: regionUnmatched }"><span>{{ c.denRegionZh || '—' }}<small v-if="regionBadge"> {{ regionBadge }}</small></span><em v-if="c.denRegionMatched ? c.denRegionEn : ''">{{ c.denRegionEn }}</em></div>
          </div>
          <div v-else class="stat">
            <div class="k">{{ s.k }}<span class="q" :data-tip="s.tip">?</span></div>
            <div class="v">{{ s.v }}<small v-if="s.suffix">{{ s.suffix }}</small></div>
          </div>
        </template>
      </div>
    </div>

    <div class="section">
      <div class="section-title"><span>统计</span><span class="line"></span></div>
      <div class="stat-grid">
        <div v-for="(s, i) in stats" :key="i" class="stat">
          <div class="k">{{ s.k }}<span class="q" :data-tip="s.tip">?</span></div>
          <div class="v">{{ s.v }}<small v-if="s.suffix">{{ s.suffix }}</small></div>
        </div>
      </div>
    </div>

    <div class="section">
      <div class="section-title"><span>时间统计</span><span class="line"></span></div>
      <div class="stat-grid">
        <div v-for="(s, i) in timeStats" :key="i" class="stat">
          <div class="k">{{ s.k }}<span class="q" :data-tip="s.tip">?</span></div>
          <div class="v">{{ s.v }}<small v-if="s.suffix">{{ s.suffix }}</small></div>
        </div>
      </div>
      <template v-if="alivePct != null">
        <div class="pass-progress" style="margin-top:12px"><span :style="{ width: alivePct.toFixed(1) + '%' }"></span></div>
        <div style="margin-top:7px;color:var(--muted);font-size:12px">存活 {{ fmtHMS(lt.alive) }} ／ 总计 {{ fmtHMS(lt.total) }}　·　其中死亡相关 {{ fmtHMS(lt.dead) }}</div>
      </template>
    </div>
  </template>
</template>
