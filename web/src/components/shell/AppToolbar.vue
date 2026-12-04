<script setup>
/* 桌面工具栏 —— 只在原生桥可用时显示（浏览器模式自动隐藏）。
 * 旧实现是 `$('toolbar').hidden = false`，这里绑 :hidden。 */
import { useSession } from '../../stores/session.js'
import { useUi } from '../../stores/ui.js'
import { useRegionData } from '../../stores/regionData.js'

const session = useSession()
const ui = useUi()
const regionData = useRegionData()

function openSave() {
  session.pickSave()
}

/* 三个入口与旧界面同名同义：区域数据 / 译名 / 导入模组目录。
 * 导入是「先起名、再选目录」两步，弹窗状态在 regionData store 里。 */
function openRegions() {
  regionData.open()
}

function openTranslations() {
  ui.openModal('translations', {
    title: '自定义译名',
    sub: '觉得哪个中文名不合适，就在这里改；也可以整批导入对照表',
    narrow: true
  })
}

function doImport() {
  regionData.beginModImport()
}
</script>

<template>
  <div class="toolbar" id="toolbar" :hidden="!session.hasBridge">
    <button id="btn-open" class="btn" type="button" @click="openSave">打开存档…</button>
    <button id="btn-import" class="btn" type="button" @click="doImport">导入模组目录…</button>
    <button id="btn-regions" class="btn ghost" type="button" @click="openRegions">区域数据</button>
    <button id="btn-translations" class="btn ghost" type="button" @click="openTranslations">译名</button>
    <span class="spacer"></span>
    <span class="path" id="toolbar-path" :title="session.dataDir">{{ session.dataDir ? '缓存：' + session.dataDir : '' }}</span>
  </div>
</template>
