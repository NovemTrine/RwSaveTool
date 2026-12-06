<script setup>
/* 导入预览（P6）—— "校验 → 冲突预览 → 落用户层"里的第二步。
 *
 * 为什么要一个专门的弹窗，而不是一句"要导入吗"：四类冲突（新增 / 覆盖 / 孤儿 /
 * 无法识别）与"房间集指纹漂移"必须**逐条**摊开。排布是审美，机器不该替人拍板 ——
 * 但人拍板之前得先看见差异。
 *
 * 状态全在 `editmap.imp` 里（一次 pick 的结果 + `active` / `picked`），
 * 这个组件只做渲染与两个小动作（切换查看的区 / 勾选）。数据不进组件本地状态，
 * 关掉弹窗再打开不会出现"上次的预览残留"。
 */
import { computed } from 'vue'
import { useEditMap } from '../../stores/editmap.js'

const ed = useEditMap()

const LABEL = { new: '新增', override: '覆盖', same: '相同', orphan: '孤儿', bad: '无法识别' }

const imp = computed(() => ed.imp || { regions: [], picked: {} })
const regions = computed(() => (imp.value.regions || []).filter((r) => r && r.code))
const multi = computed(() => regions.value.length > 1)
const active = computed(
  () => regions.value.filter((r) => r.code === imp.value.active)[0] || regions.value[0] || {}
)
const counts = computed(() => active.value.counts || { new: 0, override: 0, same: 0, orphan: 0, bad: 0 })
const itemCounts = computed(() => active.value.itemCounts || { new: 0, override: 0, same: 0, bad: 0 })
const picks = computed(
  () => regions.value.filter((r) => r.ok && imp.value.picked[r.code]).length
)
const busy = computed(() => ed.exBusy === 'import')

function fmt(v) {
  const n = Number(v)
  if (!isFinite(n)) return '?'
  return String(Math.round(n * 100) / 100)
}

function pos(rec) {
  if (!rec) return ''
  if (rec.hidden) return '不显示'
  if (rec.x === undefined || rec.x === null) return ''
  return '(' + fmt(rec.x) + ', ' + fmt(rec.y) + ')'
}

function rowText(r) {
  if (r.item) {
    const what = r.item.kind === 'subLabel' ? '地名' : '文本'
    return what + '：' + (r.item.text || '（空）') + (r.note ? ' · ' + r.note : '')
  }
  if (r.reach) return r.note || '标为可达'
  const a = pos(r.old)
  const b = pos(r.new)
  if (r.kind === 'new') return b || '（无内容）'
  if (r.kind === 'bad') return r.note || '（无法识别）'
  if (r.kind === 'orphan') return (b ? b + ' · ' : '') + '本机没有这个房号'
  if (a === b) return a || '（无变化）'
  return (a || '（空）') + ' → ' + (b || '（空）')
}

const rows = computed(() => {
  const out = []
  ;(active.value.rooms || []).forEach((r) => out.push(Object.assign({ key: 'r:' + r.name }, r)))
  ;(active.value.items || []).forEach((r) => out.push({
    key: 'i:' + r.id, name: r.id, kind: r.kind, item: r, note: r.note
  }))
  ;(active.value.reach || []).forEach((r) => out.push({
    key: 'x:' + r.name, name: r.name, kind: r.kind, reach: true, note: r.note
  }))
  return out
})

function setActive(code) {
  if (!code) return
  ed.imp.active = code
}

function pick(code, on) {
  if (!ed.imp) return
  ed.imp.picked[code] = !!on
}

function apply() {
  if (busy.value) return
  ed.applyImport()
}

function cancel() {
  ed.closeImport()
}
</script>

<template>
  <div id="imp-wrap" class="imp-wrap">
    <!-- 整包才有：哪几区、各改了多少 -->
    <div v-if="multi" class="imp-regions" id="imp-regions">
      <div
        v-for="r in regions"
        :key="r.code"
        class="imp-region"
        :class="{ on: r.code === active.code, bad: !r.ok }"
        :data-imp-region="r.code"
        @click="setActive(r.code)"
      >
        <input
          :id="'imp-region-' + r.code"
          type="checkbox"
          :checked="!!imp.picked[r.code]"
          :disabled="!r.ok"
          @click.stop
          @change="pick(r.code, $event.target.checked)"
        >
        <b>{{ r.code }}</b>
        <span v-if="r.ok" class="imp-region-sub">
          本机 {{ r.localRooms || 0 }} 间 · 这份
          {{ (r.counts ? r.counts.new + r.counts.override : 0) }} 处要改
          <template v-if="r.draft"> · 有草稿</template>
        </span>
        <span v-else class="imp-region-sub">{{ r.error }}</span>
      </div>
    </div>

    <div v-if="!active.ok" class="imp-warn" id="imp-fail">
      {{ active.error || '这一区的预览算不出来' }}
    </div>

    <template v-else>
      <div v-if="active.drift" class="imp-warn" id="imp-drift">
        这份编辑针对<b>另一套房间数据</b>（文件 <code>{{ active.roomSet }}</code>，
        本机 <code>{{ active.roomSetNow }}</code>）。多半是模组更新过 —— 下面的「孤儿」
        先当版本漂移看，别急着清。
      </div>
      <div v-if="active.draft" class="imp-warn" id="imp-draft">
        这一区还有未保存的改动（草稿）。导入会写正式编辑文件，两者叠在一起分不清谁赢 ——
        先点「保存」再导入。
      </div>
      <div v-if="!active.known" class="imp-warn" id="imp-nodata">
        这一区本机没有导入区域数据，所有房号都只能按「新增」处理（导入后可能全是孤儿）。
      </div>
      <div v-if="active.overBundled" class="imp-warn" id="imp-over-bundled">
        其中有 {{ active.overBundled }} 处会覆盖随包层（<code>data/editmaps/</code>）里的精校。
      </div>

      <div class="imp-chips" id="imp-chips">
        <span id="imp-new" class="imp-chip new">新增 <b>{{ counts.new }}</b></span>
        <span id="imp-override" class="imp-chip override">覆盖 <b>{{ counts.override }}</b></span>
        <span id="imp-same" class="imp-chip same">相同 <b>{{ counts.same }}</b></span>
        <span id="imp-orphan" class="imp-chip orphan">孤儿 <b>{{ counts.orphan }}</b></span>
        <span id="imp-bad" class="imp-chip bad">无法识别 <b>{{ counts.bad }}</b></span>
        <span v-if="itemCounts.new || itemCounts.override || itemCounts.bad" class="imp-chip item">
          文字 <b>{{ itemCounts.new + itemCounts.override }}</b>
        </span>
        <span v-if="active.reachCounts && active.reachCounts.new" class="imp-chip reach">
          可达 <b>{{ active.reachCounts.new }}</b>
        </span>
      </div>

      <div class="imp-rows" id="imp-rows">
        <div
          v-for="row in rows"
          :key="row.key"
          class="imp-row"
          :class="row.kind"
          :data-imp-row="row.name"
        >
          <i class="imp-kind">{{ LABEL[row.kind] || row.kind }}</i>
          <span class="imp-name">{{ row.name }}</span>
          <span class="imp-diff">{{ rowText(row) }}</span>
        </div>
        <div v-if="!rows.length" class="ed-empty">这份文件里没有可识别的条目</div>
      </div>

      <div v-if="active.errors && active.errors.length" class="imp-warn">
        <div v-for="(e, i) in active.errors" :key="i">· {{ e }}</div>
      </div>

      <label class="imp-opt">
        <input id="imp-skip-orphan" v-model="ed.impSkipOrphans" type="checkbox">
        跳过孤儿（本机没有这个房号）与无法识别的条目
      </label>
    </template>

    <div class="sortbar imp-actions">
      <button
        id="imp-apply"
        class="btn primary"
        type="button"
        :disabled="busy || !picks"
        @click="apply"
      >{{ multi ? '应用勾选的 ' + picks + ' 区' : '应用到本机' }}</button>
      <button id="imp-cancel" class="btn ghost" type="button" @click="cancel">取消</button>
      <span class="imp-hint">导入只写本机的编辑文件（<code>region_data/_editmaps/</code>），不动随包层。</span>
    </div>
  </div>
</template>
