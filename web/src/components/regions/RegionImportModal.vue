<script setup>
/* 导入流程的「结果/进度」面板 —— 同一个 `#modal` 里按阶段换内容。
 *
 * 为什么要一个组件管六个阶段：旧实现是三段独立代码（`doImportOfficial` /
 * `doImport` / `handleImportResult`），每段都 `openModal(...)` 换一次 innerHTML，
 * 状态散在函数闭包里。这里收成 `regionData.job`，阶段一变界面就跟着变，
 * 也就不用担心「点完取消，上一个弹窗还留在栈里」。
 *
 * 阶段：scan / confirm / confirm-official / no-game / done / done-official / error
 */
import { computed } from 'vue'
import { useRegionData } from '../../stores/regionData.js'

const store = useRegionData()
const job = computed(() => store.job || { phase: 'scan', text: '请稍候…', items: [] })

function retryMod() {
  store.forceModImport()
}

function retryOfficial() {
  store.forceOfficialImport()
}

function pickGame() {
  store.pickGameDir()
}

function finish() {
  store.finishImport()
}

function cancel() {
  store.job = null
  store.open()
}
</script>

<template>
  <div>
    <!-- 扫描中 -->
    <div v-if="job.phase === 'scan'" class="map-empty">{{ job.text || '读取中…' }}</div>

    <!-- 覆盖确认（模组 / 官方） -->
    <template v-else-if="job.phase === 'confirm' || job.phase === 'confirm-official'">
      <div class="format-note" :style="{ color: job.phase === 'confirm-official' ? '#f0c674' : '' }">
        {{ job.text }}<br>
        <span v-for="(line, i) in job.items" :key="i"><br>{{ line }}</span>
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn primary" type="button" id="m-force"
          @click="job.phase === 'confirm' ? retryMod() : retryOfficial()">确认覆盖</button>
        <button class="btn ghost" type="button" id="m-cancel" @click="cancel">取消</button>
      </div>
    </template>

    <!-- 找不到游戏目录 -->
    <template v-else-if="job.phase === 'no-game'">
      <div class="map-empty">
        {{ job.text }}<br>
        <span v-if="job.sub" style="opacity:.7">{{ job.sub }}</span>
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn" type="button" id="m-pick-game" @click="pickGame">选择游戏目录…</button>
        <button class="btn ghost" type="button" id="m-cancel" @click="cancel">取消</button>
      </div>
    </template>

    <!-- 失败 -->
    <template v-else-if="job.phase === 'error'">
      <div class="map-empty">{{ job.text || '未知错误' }}</div>
      <div v-if="job.items && job.items.length" class="format-note" style="margin-top:10px">
        <div v-for="(line, i) in job.items" :key="i">· {{ line }}</div>
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn" type="button" id="imp-done" @click="finish">知道了</button>
      </div>
    </template>

    <!-- 完成（模组 / 官方） -->
    <template v-else>
      <div class="format-note">
        {{ job.text }}
        <template v-if="job.phase === 'done-official'">
          <br>这些数据作为<b>源文件层</b>保存；模组附加的房间会作为独立层叠加，不会覆盖它们。
        </template>
      </div>
      <div v-if="job.items && job.items.length" class="format-note" style="margin-top:10px">
        <div v-for="(line, i) in job.items" :key="i">· {{ line }}</div>
      </div>
      <div v-if="job.warnings && job.warnings.length" class="format-note"
        style="margin-top:10px;color:var(--dim)">
        {{ job.warnings.slice(0, 6).join('；') }}
      </div>
      <div class="sortbar" style="margin-top:14px">
        <button class="btn" type="button" id="imp-done" @click="finish">好</button>
      </div>
    </template>
  </div>
</template>
