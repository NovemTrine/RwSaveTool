<script setup>
/* 自定义译名（`openTranslationModal()` 的组件版）。
 *
 * 与旧实现的三处对齐，都是脚本硬依赖的：
 *   1. 结构：`.tr-row` / `.tr-code` / `.tr-en` / `input[data-tr][data-base]`，
 *      `check_ui.py` 与 `check_names.py` 都靠这些找行；
 *   2. **保存是以「已有整表」为底再叠加可见行**。搜索过滤时 DOM 里只有几行，
 *      直接拿它当整表会把没显示的条目删光 —— 旧实现专门为此写了一行注释，
 *      这里同样先复制整张桶再合并；
 *   3. 批量翻译是**两步确认**（第一次点只是变成「确认写入 N 条？」）。
 *      不用原生 confirm：WebView2 下它不弹窗、直接返回 false，会把流程静默掐断。
 *
 * 状态只留在组件里（分类 / 搜索词 / 批量面板），因为旧实现打开时也总是
 * 回到「逐条列表 + 生物分类」；持久化的是译名本身（session.translations）。
 */
import { computed, ref, nextTick, watch } from 'vue'
import { useSession } from '../../stores/session.js'
import { call } from '../../api/bridge.js'
import { useUi } from '../../stores/ui.js'
import {
  TR_KINDS, BASE_ZH, trOptions, trKindLabel, trCount,
  trBulkPreview, trBulkPayload
} from '../../domain/names.js'

const session = useSession()
const ui = useUi()

const kind = ref('creatures')
const query = ref('')
const view = ref('list')      /* list = 逐条编辑 / import = 批量翻译 */
const bulkText = ref('')
const cross = ref(true)
const armed = ref(false)
const formRev = ref(0)
const root = ref(null)

const deps = computed(() => ({
  regions: session.regions,
  translations: session.translations,
  result: session.result,
  scoreEntry: (c) => session.scorebook.scoreEntry(c),
  scoreTable: session.scorebook.table,
  /* trCodes 读的是 deps.score.scores（与旧实现的全局 CREATURE_SCORE 同形），
     少了这个键，计分表里有、内置译名表里没有的生物（例如 BigEel）
     就既搜不到也匹配不上。 */
  score: session.scorebook.table
}))

const options = computed(() => {
  void session.rev
  return trOptions(kind.value, deps.value)
})

const tr = computed(() => session.translations || {})

function currentOf(code) {
  const bucket = tr.value[kind.value] || {}
  if (bucket[code] != null) return bucket[code]
  const base = (BASE_ZH[kind.value] || {})[code] || ''
  return base
}

function baseOf(code) {
  return (BASE_ZH[kind.value] || {})[code] || ''
}

function changedOf(code) {
  const bucket = tr.value[kind.value] || {}
  return bucket[code] != null && bucket[code] !== baseOf(code)
}

const shown = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return options.value
  return options.value.filter((o) => (o.code + ' ' + (o.base || '') + ' ' + (o.en || '')).toLowerCase().indexOf(q) >= 0)
})

const customCount = computed(() => {
  void session.rev
  return trCount(tr.value)
})

function labelOf(k) {
  return trKindLabel(k)
}

function tabCount(key) {
  return Object.keys(tr.value[key] || {}).length
}

function switchKind(key) {
  kind.value = key
  armed.value = false
  bulkText.value = ''
  view.value = 'list'
}

function onSearch(ev) {
  query.value = ev.target.value
}

function clearSearch() {
  query.value = ''
  nextTick(() => {
    const el = root.value && root.value.querySelector('#tr-search')
    if (el) el.focus()
  })
}

/* ---------------- 逐条保存 ---------------- */
async function saveList() {
  const k = kind.value
  /* 以「已有的整表」为底再叠加本次可见行的改动 —— 搜索过滤下 DOM 里只有几行。 */
  const bucket = Object.assign({}, tr.value[k] || {})
  const box = root.value
  if (!box) return
  Array.prototype.forEach.call(box.querySelectorAll('[data-tr]'), (inp) => {
    const code = inp.getAttribute('data-tr')
    const base = inp.getAttribute('data-base') || ''
    const val = String(inp.value || '').trim()
    if (!val || val === base) delete bucket[code]
    else bucket[code] = val
  })
  const payload = {}
  payload[k] = bucket
  try {
    await session.saveTranslations(payload)
    formRev.value++
    ui.showToast('已保存「' + labelOf(k) + '」译名 ' + Object.keys(bucket).length + ' 条')
  } catch (err) {
    ui.showToast('保存失败：' + ((err && err.message) || err))
  }
}

/* ---------------- 批量翻译 ---------------- */
const preview = computed(() => {
  if (view.value !== 'import') return null
  return trBulkPreview(bulkText.value, kind.value, cross.value, deps.value)
})

const effective = computed(() => (preview.value ? preview.value.hits.length - preview.value.same : 0))

const note = computed(() => {
  const res = preview.value
  if (!res) return ''
  const parts = Object.keys(res.byKind).map((k) => trKindLabel(k) + ' ' + res.byKind[k])
  return '解析 ' + res.rows.length + ' 行 · 命中 ' + res.hits.length + ' 条' +
    (parts.length ? '（' + parts.join(' / ') + '）' : '') +
    (res.same ? ' · 其中 ' + res.same + ' 条与内置相同、不会写入' : '') +
    ' · 跳过 ' + res.skipped + ' · 未匹配 ' + res.miss.length +
    (res.dups ? ' · 重复 ' + res.dups : '')
})

const applyText = computed(() => {
  const res = preview.value
  if (!res) return '应用'
  if (effective.value > 0) return armed.value ? ('确认写入 ' + effective.value + ' 条？') : ('应用到 ' + effective.value + ' 条')
  return res.hits.length ? '无需改动' : '应用'
})

const canApply = computed(() => effective.value > 0)

function onBulkInput(ev) {
  bulkText.value = ev.target.value
  armed.value = false
}

function onCross(ev) {
  cross.value = !!ev.target.checked
  armed.value = false
}

async function pickBulkFile() {
  try {
    const res = await call('pick_text_file')
    if (!res || res.canceled) return
    if (!res.ok) {
      ui.showToast(res.error || '读取失败')
      return
    }
    bulkText.value = res.text || ''
    armed.value = false
    const name = String(res.path || '').split(/[\\/]/).pop()
    ui.showToast('已读入 ' + name + '（' + (res.encoding || 'utf-8') + '）')
  } catch (err) {
    ui.showToast('读取失败：' + ((err && err.message) || err))
  }
}

function clearBulk() {
  bulkText.value = ''
  armed.value = false
}

async function applyBulk() {
  const res = preview.value
  if (!res || !res.hits.length) return
  if (effective.value <= 0) {
    ui.showToast('这些条目与内置译名相同，无需写入')
    return
  }
  if (!armed.value) {
    armed.value = true
    ui.showToast('再点一次确认：将写入 ' + res.hits.length + ' 条，同一条目以表格里靠后的行为准')
    return
  }
  armed.value = false
  const buckets = trBulkPayload(res, tr.value)
  const kinds = Object.keys(buckets)
  if (!kinds.length) {
    ui.showToast('没有需要写入的改动（全部与内置译名相同）')
    return
  }
  const parts = Object.keys(res.byKind).map((k) => trKindLabel(k) + ' ' + res.byKind[k])
  try {
    await session.saveTranslations(buckets)
    bulkText.value = ''
    view.value = 'list'
    formRev.value++
    ui.showToast('批量导入 ' + res.hits.length + ' 条（' + parts.join(' / ') + '）')
  } catch (err) {
    ui.showToast('导入失败：' + ((err && err.message) || err))
  }
}

/* 换图/换分类时把「已武装」状态清掉：留着会让下一次点「应用」直接落盘 */
watch([kind, view], () => { armed.value = false })
</script>

<template>
  <div ref="root" class="tr-root">
    <!-- ---------- 分类标签（批量面板里不显示搜索框，与旧实现一致） ---------- -->
    <div class="sortbar" style="margin-bottom:12px;flex-wrap:wrap">
      <button
        v-for="k in TR_KINDS" :key="k.key"
        class="sort-btn" :class="{ on: kind === k.key }"
        type="button" :data-trkind="k.key" @click="switchKind(k.key)"
      >{{ k.label }}<b v-if="tabCount(k.key)"> {{ tabCount(k.key) }}</b></button>
      <input
        v-if="view === 'list'" id="tr-search" class="text-input" type="search"
        spellcheck="false" placeholder="搜索代码 / 中文 / English"
        :value="query" style="margin-left:auto;min-width:220px" @input="onSearch"
      >
    </div>

    <!-- ---------- 逐条编辑 ---------- -->
    <template v-if="view === 'list'">
      <div class="format-note" style="margin-bottom:12px">
        只改<b>中文显示名</b>，英文与代码不变；留空 = 用回内置译名。
        共 {{ shown.length }} 条，已自定义 {{ customCount }} 条。
      </div>
      <div :key="kind + '|' + formRev + '|' + query" class="tr-list">
        <div
          v-for="o in shown" :key="o.code"
          class="tr-row" :class="{ changed: changedOf(o.code) }"
        >
          <span class="tr-code">{{ o.code }}</span>
          <span class="tr-en">{{ o.en && o.en !== o.code ? o.en : '' }}</span>
          <input
            class="text-input tr-input" type="text" spellcheck="false"
            :data-tr="o.code" :data-base="o.base || ''"
            :value="currentOf(o.code)" :placeholder="o.base || '内置：无'"
          >
        </div>
        <div v-if="!shown.length" class="empty">没有匹配的条目</div>
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn primary" type="button" id="tr-save" @click="saveList">保存</button>
        <button class="btn ghost" type="button" id="tr-bulk-open"
          title="把一张 English | 中文 对照表整批导入" @click="view = 'import'">批量翻译</button>
        <span style="color:var(--dim)">保存后立即生效，写入 <code>region_data/_translations.json</code></span>
      </div>
    </template>

    <!-- ---------- 批量翻译 ---------- -->
    <template v-else>
      <div class="format-note" style="margin-bottom:10px">
        每行一条 <code>English | 中文</code>；<code>//</code> 或 <code>#</code> 开头是注释；中文留空的行会被跳过。
        键可以写代码（<code>RF</code>）也可以写英文名（<code>Coral Caves</code>）。
        当前分类：<b>{{ labelOf(kind) }}</b>
      </div>
      <textarea
        id="tr-bulk" class="text-input tr-bulk" spellcheck="false" rows="10"
        placeholder="Coral Caves|珊瑚洞穴&#10;Aether Ridge|以太山脊&#10;BlueLizard|蓝蜥蜴"
        :value="bulkText" @input="onBulkInput"
      ></textarea>
      <div class="sortbar" style="margin-top:10px">
        <button class="btn ghost" type="button" id="tr-bulk-file" @click="pickBulkFile">从文件读取…</button>
        <button class="btn ghost" type="button" id="tr-bulk-clear" @click="clearBulk">清空</button>
        <label class="tr-flag" title="打开后会在生物/区域/角色/好感四类里依次查找，适合一张表混写多种条目">
          <input type="checkbox" id="tr-bulk-cross" :checked="cross" @change="onCross"> 跨分类自动匹配
        </label>
        <span style="margin-left:auto;color:var(--dim)" id="tr-bulk-note">{{ note }}</span>
      </div>
      <div class="tr-prev" id="tr-prev">
        <template v-if="preview && preview.miss.length">
          <div class="tr-prev-h bad">未匹配 {{ preview.miss.length }} 条 —— 检查英文拼写，或确认对应区域是否已导入</div>
          <div class="tr-prev-list">
            <code v-for="(m, i) in preview.miss.slice(0, 24)" :key="i">{{ m.key || m.raw }}{{ m.bad ? ' · ' + m.bad : '' }}</code>
            <i v-if="preview.miss.length > 24">…还有 {{ preview.miss.length - 24 }} 条</i>
          </div>
        </template>
        <template v-if="preview && preview.hits.length">
          <div class="tr-prev-h">命中 {{ preview.hits.length }} 条<template v-if="preview.same">（{{ preview.same }} 条与内置相同，标灰）</template></div>
          <div
            v-for="(h, i) in preview.hits.slice(0, 10)" :key="i"
            class="tr-hit" :class="{ same: h.same }"
            :title="h.same ? '与内置译名相同，不会写入覆盖' : ''"
          >
            <span class="k">{{ h.code }}</span>
            <span class="b">{{ h.base || '（无内置）' }}</span>
            <span class="v">{{ h.val }}</span>
            <span class="t">{{ labelOf(h.kind) }}</span>
          </div>
          <i v-if="preview.hits.length > 10" style="font-size:11px;color:var(--dim)">…还有 {{ preview.hits.length - 10 }} 条</i>
        </template>
        <div v-if="!preview || (!preview.miss.length && !preview.hits.length)"
          style="font-size:11.5px;color:var(--dim)">把表格粘贴到上面，或点「从文件读取…」</div>
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn primary" type="button" id="tr-bulk-apply"
          :disabled="!canApply" @click="applyBulk">{{ applyText }}</button>
        <button class="btn ghost" type="button" id="tr-bulk-back" @click="view = 'list'">返回列表</button>
        <span style="color:var(--dim)">保存后立即生效，写入 <code>region_data/_translations.json</code></span>
      </div>
    </template>
  </div>
</template>
