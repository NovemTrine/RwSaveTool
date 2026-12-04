<script setup>
/* 区域选择（`openRegionPicker` 的组件版）。
 *
 * 用途：默认只统计"这个角色进去过"的区域，这里可以手动把没去过的区域也拉进总览。
 * 只影响**总览的统计范围**，不影响区域表每行的完成度 —— 那句提示必须留着，
 * 否则用户会以为勾一下就能改分母。
 *
 * 三条交互细节与旧实现一致：
 *   · 「有活动」的行 checkbox 是 disabled 且常选中（取消不掉，它们本来就计入）；
 *   · 搜索只过滤显示，不影响"全选/清空"的语义（只作用于可见行）；
 *   · 应用后按角色写进 config.ui.regionPick。
 */
import { ref, computed, reactive } from 'vue'
import { useSession } from '../../stores/session.js'
import { useUi } from '../../stores/ui.js'

const session = useSession()
const ui = useUi()

const q = ref('')

const touched = computed(() => {
  void session.rev
  const set = {}
  const camp = session.currentCampaign
  ;((camp && camp.regions) || []).forEach((r) => {
    set[String(r.name).toUpperCase()] = 1
  })
  return set
})

const rows = computed(() => {
  void session.rev
  const slugcat = String(session.selected || '')
  const picked = ((session.regionPick || {})[slugcat] || []).map((x) => String(x).toUpperCase())
  const accessMap = (session.regionAccess && session.regionAccess.regions) || {}
  const needle = q.value.trim().toLowerCase()

  return Object.keys(session.regions || {}).sort().map((code) => {
    const key = String(code).toUpperCase()
    const info = session.regions[key] || {}
    const zh = info.nameZh || info.zh || ''
    const on = !!touched.value[key]
    /* region_access.json：只用来写一句"通常只有谁能进"，不做任何过滤。
       以 W 开头的（Watcher 区域）表里只有一条 W 通则，所以退化到 W。 */
    let hit = accessMap[key]
    if (!hit && key.charAt(0) === 'W') hit = accessMap.W
    const note = (hit && hit.note) ? hit.note : ''
    return {
      code: key,
      zh,
      on,
      note,
      picked: picked.indexOf(key) >= 0,
      q: (key + ' ' + zh).toLowerCase(),
      visible: !needle || (key + ' ' + zh).toLowerCase().indexOf(needle) >= 0
    }
  })
})

/* 选中集合：初值 = 有活动 + 上次手动挑的。有活动的行改不动（disabled）。 */
const selected = reactive(new Set(rows.value.filter((r) => r.on || r.picked).map((r) => r.code)))

const stat = computed(() => `已选 ${selected.size} / ${rows.value.length}`)

function toggle(r) {
  if (r.on) return
  if (selected.has(r.code)) selected.delete(r.code)
  else selected.add(r.code)
}

function pickAll() {
  rows.value.forEach((r) => { if (r.visible && !r.on) selected.add(r.code) })
}

function clearAll() {
  rows.value.forEach((r) => { if (r.visible && !r.on) selected.delete(r.code) })
}

function apply() {
  const list = rows.value.filter((r) => !r.on && selected.has(r.code)).map((r) => r.code)
  session.setRegionPick(list)
  ui.closeModal()
  ui.showToast(list.length ? `已加入 ${list.length} 个区域` : '已恢复为只统计有活动的区域')
}
</script>

<template>
  <div class="pick-tools">
    <input
      id="pick-search" v-model="q" class="pick-search" type="search"
      placeholder="搜索区域缩写 / 名称" autocomplete="off"
    >
    <button id="pick-all" class="btn ghost" type="button" @click="pickAll">全选</button>
    <button id="pick-none" class="btn ghost" type="button" @click="clearAll">清空</button>
    <span id="pick-stat" class="pick-stat">{{ stat }}</span>
  </div>

  <div id="pick-list" class="pick-list">
    <label
      v-for="r in rows" :key="r.code" v-show="r.visible"
      class="pick-row" :class="{ on: r.on }" :data-q="r.q"
    >
      <input type="checkbox" :data-pick="r.code" :checked="r.on || selected.has(r.code)" :disabled="r.on" @change="toggle(r)">
      <b>{{ r.code }}</b><span class="pr-zh">{{ r.zh || '未识别' }}</span><span v-if="r.on" class="pr-tag">有活动</span><span v-if="r.note" class="pr-note">{{ r.note }}</span>
    </label>
  </div>

  <div class="pick-foot">
    <span>「有活动」的区域始终计入，取消不掉；勾选只影响总览的统计范围，不影响区域表的完成度。</span>
    <button id="pick-apply" class="btn" type="button" @click="apply">应用</button>
  </div>
</template>
