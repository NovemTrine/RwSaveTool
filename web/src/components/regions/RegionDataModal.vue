<script setup>
/* 区域数据（`openRegionsModal()` / `renderRegionsModal()` 的组件版）。
 *
 * 这是全界面唯一能管理「来源层」的地方：点亮/熄灭、改名、移除单层、清空来源、
 * 移除整个区域、导入官方/模组数据。顶部还有一行「房间渲染缓存」——
 * `check_room.py` 最后 4 条断言就盯在这一行（`#m-room-cache` / `#m-room-clear`）。
 *
 * 三条与旧实现对齐的约定：
 *   1. 头部按钮的 id（`m-import` / `m-import-official` / `m-open-dir` / `m-hide-dup` /
 *      `m-reg-filter` / `m-reg-count` / `m-reg-clear`）一个都不能改名，脚本按 id 找；
 *   2. 搜索只重画列表，输入框不重建 —— 否则每敲一个字就失焦（旧实现专门分成
 *      `bindRegionFilter` + `bindRegionCards` 两部分，也是这个原因）；
 *   3. 「重复来源」按钮与区域表 chips 共用 `hideDupSources`：这里切了，表格那边同步收起。
 */
import { computed, ref, onMounted } from 'vue'
import { useRegionData } from '../../stores/regionData.js'
import { useSession } from '../../stores/session.js'
import { useMap } from '../../stores/map.js'
import { useUi } from '../../stores/ui.js'
import { cacheText, cacheLimitText } from '../../domain/regionData.js'

const store = useRegionData()
const session = useSession()
const map = useMap()
const ui = useUi()

const filterRef = ref(null)

onMounted(() => {
  /* 弹窗打开时如果还没有缓存读数，补一次（`open()` 已经发过，这里只兜并发） */
  if (!store.cache.ok && !store.cache.loading) store.refreshCache()
})

const cards = computed(() => store.cards)
const hasAny = computed(() => store.totalRegions > 0)

function onFilter(ev) {
  store.setFilter(ev.target.value)
}

function clearFilter() {
  store.clearFilter()
  if (filterRef.value) filterRef.value.focus()
}

function openMap(code) {
  /* 层的 `data-layer` 仍然保留（旧按钮是"按层开图"），但几何图现在按
     「点亮的来源并集」出图，所以这里只按区域开 —— 见文档 §0.5 P5 的说明。 */
  map.open(code)
}

function toggleDup() {
  session.setHideDupSources(!session.hideDupSources)
  ui.showToast(session.hideDupSources
    ? '已收起与官方来源重复的模组层（完成度不受影响）'
    : '已显示重复来源，可在这里单独管理')
}

function onToggleSource(id) {
  session.toggleSource(id)
}

const cacheBtnDisabled = computed(() => !(store.cache.ok && (store.cache.files || 0) > 0))
</script>

<template>
  <div>
    <!-- ---------------- 头部动作 ---------------- -->
    <div class="sortbar" style="margin-bottom:10px">
      <button class="btn" type="button" id="m-import-official" @click="store.beginOfficialImport()">导入游戏原版数据</button>
      <button class="btn ghost" type="button" id="m-import" @click="store.beginModImport()">导入模组目录…</button>
      <button class="btn ghost" type="button" id="m-open-dir" @click="store.openDataDir()">打开缓存目录</button>
      <button class="btn ghost" type="button" id="m-hide-dup"
        title="MSE 与 Downpour、The Watcher 与 Watcher 是同一份内容的两条来源，默认收起来避免重复计数"
        @click="toggleDup">重复来源：{{ session.hideDupSources ? '已折叠' : '已显示' }}</button>
      <input
        id="m-reg-filter" ref="filterRef" class="reg-filter" type="text" autocomplete="off"
        placeholder="搜索区域：缩写 / 英文名 / 中文名"
        :value="store.filter" @input="onFilter"
      >
      <template v-if="store.searching">
        <span class="reg-filter-n" id="m-reg-count">{{ store.shownRegions }} / {{ store.totalRegions }}</span>
        <button class="btn ghost" type="button" id="m-reg-clear" @click="clearFilter">清除</button>
      </template>
      <span v-else class="reg-filter-n" id="m-reg-count"></span>
    </div>

    <!-- ---------------- 房间渲染缓存 ---------------- -->
    <div class="cache-bar" id="m-room-cache">
      <span class="cb-txt">
        <template v-if="store.cache.loading">房间渲染缓存 · 统计中…</template>
        <template v-else-if="!store.cache.ok">房间渲染缓存 · 读不到占用（{{ store.cache.error || '未知' }}）</template>
        <template v-else>
          房间渲染缓存 · <b>{{ cacheText(store.cache).replace('房间渲染缓存 · ', '') }}</b>
          <span style="opacity:.6">{{ cacheLimitText(store.cache) }}</span>
        </template>
      </span>
      <button v-if="store.cache.ok" class="btn ghost" type="button" id="m-room-clear"
        :disabled="cacheBtnDisabled" @click="store.clearCache()">清理</button>
    </div>

    <div class="format-note" style="margin-bottom:12px">
      同一区域可以有多个<b>来源</b>（原版 / Downpour / Watcher / 各模组），
      每个来源独立保存、互不覆盖。点来源名可以<b>点亮或熄灭</b>它，只有点亮的来源参与完成度计算；
      只有地图没有 world 文件的来源会标「仅地图」，不参与分母。
    </div>
    <div id="m-game-hint" class="format-note" style="margin-bottom:12px">
      <template v-if="store.game.ok">
        游戏目录：<code>{{ store.game.root }}</code><br>
        检测到 {{ store.game.regionCount }} 个官方区域：{{
          store.game.packs.map((p) => p.label + '(' + p.regions + ')').join('、')
        }}
      </template>
      <template v-else-if="store.game.loading">正在读取游戏目录…</template>
      <template v-else>未检测到雨世界安装目录。点「导入游戏原版数据」后可以手动指定游戏根目录。</template>
    </div>

    <!-- ---------------- 列表 ---------------- -->
    <div id="m-reg-list">
      <div v-if="!hasAny" class="map-empty">
        还没有导入任何区域数据。<br>先点「导入游戏原版数据」拿到所有原版/DLC 区域的完整房间清单。
      </div>
      <template v-else-if="cards.length">
        <div v-for="c in cards" :key="c.code" class="reg-card">
          <div class="rc-code">{{ c.code }}</div>
          <div class="rc-main">
            <div class="rc-name">{{ c.title }}<em v-if="c.zh && c.en">{{ c.en }}</em></div>
            <div class="rc-meta">{{ c.meta.join(' · ') }}</div>
            <div class="layer-list">
              <div v-for="L in c.layers" :key="L.id" class="layer-row" :class="{ 'dup-row': L.dup }">
                <button
                  :class="L.cls" type="button" :data-src="L.sourceId" :data-tip="L.tip"
                  @click="onToggleSource(L.sourceId)"
                ><span class="sc-n">{{ L.name }}</span><b>{{ L.rooms }}</b><i v-if="L.dup">重复</i></button>
                <button v-if="L.canMap" class="sort-btn lr-btn" type="button"
                  :data-map="c.code" :data-layer="L.id" @click="openMap(c.code)">地图</button>
                <span class="lr-meta">{{ L.sub }}</span>
                <button class="sort-btn lr-btn" type="button"
                  :data-rename="L.sourceId" :data-current="L.name"
                  @click="store.renameLayer(L.sourceId, L.name)">改名</button>
                <button class="sort-btn lr-btn" type="button"
                  :data-dellayer="L.id" :data-code="c.code"
                  @click="store.removeLayer(c.code, L.id)">移除</button>
                <button class="sort-btn lr-btn" type="button"
                  :data-delsrc="L.sourceId" :data-name="L.name"
                  title="删掉这个来源在所有区域的全部数据（跨区域）"
                  @click="store.clearSource(L.sourceId, L.name)">清来源</button>
              </div>
            </div>
          </div>
          <div class="rc-actions">
            <span v-for="(t, i) in c.tags" :key="i" class="tag" :class="t.cls">{{ t.text }}</span>
            <button class="btn ghost" type="button" :data-del="c.code"
              @click="store.removeRegion(c.code)">移除全部</button>
          </div>
        </div>
      </template>
      <div v-else class="map-empty">
        没有匹配「{{ store.filter }}」的区域。<br>
        可以试缩写（<code>CC</code>）、英文名（<code>Chimney</code>）或中文名（<code>烟囱</code>）。
      </div>
    </div>
  </div>
</template>
