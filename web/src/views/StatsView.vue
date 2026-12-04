<script setup>
/* 统计页 —— 各战役统计表（原「收集」页已整块下线）。
 *
 * 逐字对应旧 campaignsStatsHTML()：四列、可排序、末行合计、底部口径说明。
 *
 * 两个容易忽略的细节：
 *   · 排序状态（campSort/campSortDir）**不持久化**，与旧实现一致（它是会话内状态）；
 *   · drift 标记：全局 CAMPAIGNTIME 与战役 TOTTIME+DEATHTIME 相差 > 10 分钟时打 ⚠，
 *     提示"可能迁移过存档"。这不参与排序，也不改数值。
 */
import { computed, ref } from 'vue'
import { useSession } from '../stores/session.js'
import { lifetime, fmtHMS, fmtNum } from '../domain/score.js'

const session = useSession()

const sortKey = ref('time')
const sortDir = ref('desc')

const rows = computed(() => {
  void session.rev   // markRaw：来源开关会改 completion，列表要跟着重算
  const camps = session.campaigns
  const times = (session.result && session.result.progression && session.result.progression.campaignTimes) || {}
  const book = session.scorebook

  const list = camps.map((c) => {
    const lt = lifetime(c)
    const sc = book.calcScore(c)
    const ct = times[c.slugcat] || times[String(c.slugcat).toUpperCase()]
    let drift = null
    if (ct && ct[1] != null && c.totalTime != null) {
      const d = Math.abs(ct[1] / 1000 - c.totalTime)
      if (d > 600) drift = Math.round(d)
    }
    return { name: c.slugcat, lt, sc, drift }
  })

  const key = sortKey.value
  const dir = sortDir.value === 'asc' ? 1 : -1
  /* 排序规则必须与旧实现一致：null 一律当 -1，否则「无数据」会插到中间。
     名字用 < 比较（不是 localeCompare）—— 中文/数字混排下两者结果不同。 */
  list.sort((a, b) => {
    if (key === 'name') return (a.name < b.name ? -1 : a.name > b.name ? 1 : 0) * dir
    let av, bv
    if (key === 'pct') { av = a.lt.pct == null ? -1 : a.lt.pct; bv = b.lt.pct == null ? -1 : b.lt.pct }
    else if (key === 'score') { av = a.sc.total; bv = b.sc.total }
    else { av = a.lt.total == null ? -1 : a.lt.total; bv = b.lt.total == null ? -1 : b.lt.total }
    return (av - bv) * dir
  })
  return list
})

const totals = computed(() => {
  const list = rows.value
  const grand = list.reduce((n, r) => n + (r.lt.total || 0), 0)
  const grandAlive = list.reduce((n, r) => n + (r.lt.alive || 0), 0)
  const grandScore = list.reduce((n, r) => n + (r.sc.total || 0), 0)
  return {
    time: grand,
    score: grandScore,
    pct: grand ? (grandAlive / grand * 100) : null
  }
})

function setSort(k) {
  if (sortKey.value === k) sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  else {
    sortKey.value = k
    sortDir.value = 'desc'
  }
}

function dirMark(k) {
  return sortKey.value === k ? (sortDir.value === 'asc' ? '↑' : '↓') : ''
}

function pctOf(r) {
  return r.lt.pct == null ? null : r.lt.pct
}

function barWidth(r) {
  const p = pctOf(r)
  return (p == null ? 0 : Math.max(1, Math.min(100, p))).toFixed(1) + '%'
}
</script>

<template>
  <div v-if="!rows.length" class="empty">没有战役数据。</div>
  <div v-else class="section">
    <div class="section-title"><span>各战役统计</span><span class="line"></span></div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th><button class="sort-btn" :class="{ on: sortKey === 'name' }" type="button" data-campsort="name" @click="setSort('name')">角色<span v-if="dirMark('name')" class="dir">{{ dirMark('name') }}</span></button></th>
            <th><button class="sort-btn" :class="{ on: sortKey === 'time' }" type="button" data-campsort="time" style="float:right" @click="setSort('time')">总游玩时间<span v-if="dirMark('time')" class="dir">{{ dirMark('time') }}</span></button></th>
            <th><button class="sort-btn" :class="{ on: sortKey === 'pct' }" type="button" data-campsort="pct" @click="setSort('pct')">存活占比<span v-if="dirMark('pct')" class="dir">{{ dirMark('pct') }}</span></button></th>
            <th><button class="sort-btn" :class="{ on: sortKey === 'score' }" type="button" data-campsort="score" style="float:right" @click="setSort('score')">分数<span v-if="dirMark('score')" class="dir">{{ dirMark('score') }}</span></button></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in rows" :key="r.name">
            <td>{{ r.name }}<span v-if="session.namebook.slugZh(r.name)" style="color:var(--muted);font-size:11.5px">{{ ' ' + session.namebook.slugZh(r.name) }}</span><span v-if="r.drift != null" style="color:var(--dim);cursor:help" :data-tip="'全局计时 CAMPAIGNTIME 与战役计时相差 ' + r.drift + ' 秒（可能迁移过存档），本行以战役块为准'"> ⚠</span></td>
            <td class="num">{{ r.lt.total == null ? '—' : fmtHMS(r.lt.total) }}</td>
            <td>
              <div style="display:flex;align-items:center;gap:9px">
                <div class="comp-bar" style="flex:1;min-width:64px"><span :style="{ width: barWidth(r) }"></span></div>
                <span class="num" style="min-width:46px;text-align:right">{{ pctOf(r) == null ? '—' : pctOf(r).toFixed(1) + '%' }}</span>
              </div>
            </td>
            <td class="num" :data-tip="'基础分 ' + fmtNum(r.sc.base) + (r.sc.saint > 1 ? ' × 圣徒 ' + r.sc.saint : '') + '（估算，不含剧情加成）'">≈ {{ fmtNum(r.sc.total) }}</td>
          </tr>
        </tbody>
        <tfoot>
          <tr class="total-row">
            <td>全部 {{ rows.length }} 个战役</td>
            <td class="num">{{ fmtHMS(totals.time) }}</td>
            <td><span class="num" style="color:var(--muted)">{{ totals.pct == null ? '—' : totals.pct.toFixed(1) + '%' }}</span></td>
            <td class="num">≈ {{ fmtNum(totals.score) }}</td>
          </tr>
        </tfoot>
      </table>
    </div>
    <div class="format-note" style="margin-top:10px">总游玩时间 = <code>TOTTIME</code> + <code>DEATHTIME</code>（与游戏内速通计时器同口径），不使用 <code>CAMPAIGNTIME</code> 的全局计时——它只累计存活时间，不含死亡耗时。末行「全部 N 个战役」是本存档所有角色的合计，跨战役相加会包含不同角色重复游玩的部分。分数按官方剧情规则估算：食物 + 雨眠×10 − 死亡×3 − 退出×3 − 存活分钟 + Σ 击杀分值；圣徒额外 ×1.35。<b>不含</b>神经元 / 珍珠 / 飞升等剧情加成（通行证乘数已取消）。</div>
  </div>
</template>
