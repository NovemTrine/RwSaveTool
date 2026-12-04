<script setup>
/* 解析进度卡。id 与类名逐字保留（check_ui 会读 #progress-fill 的宽度）。 */
import { computed } from 'vue'
import { useSession, formatBytes } from '../../stores/session.js'

const session = useSession()

const pctText = computed(() => Math.round(session.progress.pct || 0) + '%')
const fillStyle = computed(() => ({ width: (session.progress.pct || 0) + '%' }))
</script>

<template>
  <section id="loading" class="loading-card" aria-live="polite">
    <div class="loading-top">
      <div class="spinner" aria-hidden="true"></div>
      <div style="min-width:0">
        <div id="load-file" class="loading-file">{{ session.file.name || '正在读取…' }}</div>
        <div id="load-stage" class="loading-stage">{{ session.progress.stage }}</div>
      </div>
    </div>
    <div class="progress-track"><div id="progress-fill" class="progress-fill" :style="fillStyle"></div></div>
    <div class="progress-meta">
      <span id="load-detail">{{ session.progress.detail }}</span>
      <span id="load-pct" class="pct">{{ pctText }}</span>
    </div>
    <div class="loading-foot">
      <span class="tip-inline">大文件解析在后台线程进行，界面保持流畅</span>
      <button id="cancel" class="btn ghost" type="button" @click="session.cancelParse()">取消</button>
    </div>
  </section>
</template>
