<script setup>
/* 模态壳 —— 文档里唯一那个 `#modal`。
 *
 * id 与类名逐字沿用旧界面（见 stores/ui.js 的注释）。三个要点：
 *
 * · **关闭方式必须齐**：× 按钮、点遮罩空白处、Esc。旧界面三种都有，
 *   只做 × 会让"点外面关不掉"变成一个可感知的退步。
 * · `hidden` 属性 + CSS `[hidden]{display:none!important}` 是全局兜底，
 *   所以这里用 `:hidden` 而不是 `v-if` —— v-if 会让弹窗内的输入框每次重开都重建，
 *   焦点与滚动位置全丢（旧界面是换 innerHTML，表现上等价于保留外壳）。
 * · `.narrow` / `.full` 两个尺寸类由调用方指定。
 */
import { computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useUi } from '../../stores/ui.js'

import RegionPicker from '../regions/RegionPicker.vue'
import RegionMap from '../map/RegionMap.vue'
import GraphView from '../graph/GraphView.vue'
import RegionDataModal from '../regions/RegionDataModal.vue'
import SourceNameDialog from '../regions/SourceNameDialog.vue'
import RegionImportModal from '../regions/RegionImportModal.vue'
import TranslationsModal from '../names/TranslationsModal.vue'
import ThemeModal from '../settings/ThemeModal.vue'

const ui = useUi()

/* kind → 组件。地图 / 关系图 / 来源管理在 P3–P5 接进来时往这里加一行。 */
const REGISTRY = {
  'region-picker': RegionPicker,
  'region-map': RegionMap,
  'region-graph': GraphView,
  /* P5：区域数据 / 来源命名 / 导入结果 / 译名 / 外观 */
  'region-data': RegionDataModal,
  'source-name': SourceNameDialog,
  'region-import': RegionImportModal,
  /* 编辑文件的导入预览（P6）不在这里：它必须叠在**编辑器**上，而编辑器本身
     就是 `#modal` 的内容 —— 走这个壳会把编辑器卸载掉。见 MapEditor 的 `#ed-imp`。 */
  translations: TranslationsModal,
  theme: ThemeModal
}

const current = computed(() => (ui.modal ? REGISTRY[ui.modal.kind] || null : null))

function close() {
  ui.closeModal()
}

/* Esc 是**分层**的（旧实现：配色 → 房间卡 → 地图）。房间卡与配色各有自己的监听，
   这里必须让路，否则「Esc 只关卡片、地图不关」这条契约会红。
   P6 起编辑器里的导入预览（`#ed-imp`）也在这条链上：它盖在地图上，
   Esc 该先关它 —— 由 `MapEditor.onKey` 处理，这里同样让路（否则会连地图一起关掉，
   编辑器跟着卸载，等于"按个 Esc 把编辑会话弄丢了"）。 */
function covered() {
  return !!(document.querySelector('#rp-modal:not([hidden])') ||
            document.querySelector('#room-modal:not([hidden])') ||
            document.querySelector('#ed-imp'))
}

function onKey(e) {
  if (e.key === 'Escape' && ui.modal && !covered()) close()
}

onMounted(() => document.addEventListener('keydown', onKey))
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))

/* 打开时锁滚动，关闭时恢复 —— 旧界面靠 .modal 的 fixed 覆盖，没有锁 body，
   但长列表滚到底再开弹窗会露出下面在动的背景，顺手修掉。 */
watch(() => !!ui.modal, (open) => {
  document.body.style.overflow = open ? 'hidden' : ''
})
</script>

<template>
  <div
    id="modal"
    class="modal"
    :class="{ full: ui.modal && ui.modal.full }"
    :hidden="!ui.modal"
    @click.self="close"
  >
    <div id="modal-card" class="modal-card" :class="{ narrow: ui.modal && ui.modal.narrow, full: ui.modal && ui.modal.full }">
      <div class="modal-head">
        <div>
          <h3 id="modal-title">{{ ui.modal ? ui.modal.title : '' }}</h3>
          <div class="sub" id="modal-sub">{{ ui.modal ? ui.modal.sub : '' }}</div>
        </div>
        <span class="grow"></span>
        <button id="modal-close" class="modal-close" type="button" aria-label="关闭" @click="close">×</button>
      </div>
      <div class="modal-body" id="modal-body">
        <component :is="current" v-if="current" v-bind="ui.modal.props" />
      </div>
    </div>
  </div>
</template>
