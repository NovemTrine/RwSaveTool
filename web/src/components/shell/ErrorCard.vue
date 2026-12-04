<script setup>
/* 错误卡。#err-title / #err-msg / #err-stack / #err-details 都是脚本会读的。 */
import { computed } from 'vue'
import { useSession } from '../../stores/session.js'

const session = useSession()

const hasStack = computed(() => !!(session.error && session.error.stack))
</script>

<template>
  <section id="error" class="error-card">
    <div class="error-head">
      <div class="error-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none">
          <path d="M12 8v5m0 3.5v.5M10.3 3.9 2.7 17a2 2 0 0 0 1.7 3h15.2a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"
                stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </div>
      <div style="min-width:0">
        <h3 id="err-title" class="error-title">{{ session.error ? session.error.title : '解析失败' }}</h3>
        <p id="err-msg" class="error-msg">{{ session.error ? session.error.msg : '' }}</p>
      </div>
    </div>
    <details id="err-details" class="error-details" :hidden="!hasStack">
      <summary>查看技术细节</summary>
      <pre id="err-stack">{{ session.error ? session.error.stack : '' }}</pre>
    </details>
    <div class="error-actions">
      <button id="err-retry" class="btn primary" type="button" @click="session.reset()">重新选择文件</button>
      <button id="err-home" class="btn ghost" type="button" @click="session.reset()">返回首页</button>
    </div>
  </section>
</template>
