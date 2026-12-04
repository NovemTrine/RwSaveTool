<script setup>
/* 顶部品牌区。结构、类名、SVG 路径逐字取自旧界面，避免任何视觉差。 */
</script>

<template>
  <header>
    <div class="logo" aria-hidden="true">
      <svg viewBox="0 0 48 48" fill="none">
        <circle cx="24" cy="24" r="19" stroke="#e8b04a" stroke-width="2" opacity=".85" />
        <circle cx="24" cy="24" r="12.5" stroke="#e8b04a" stroke-width="1.2" opacity=".45" />
        <path d="M24 10c6.5 3.6 6.5 24.4 0 28-6.5-3.6-6.5-24.4 0-28Z"
              stroke="#63d2c4" stroke-width="1.4" opacity=".7" />
        <circle cx="24" cy="24" r="3.2" fill="#e8b04a" />
      </svg>
    </div>
    <div class="brand">
      <h1>Rain World · 存档分析器</h1>
      <div class="sub">拖入 .sav，解析进度 / 解锁 / 角色状态 / 击杀与区域</div>
    </div>
    <div class="badge">本地解析 · 不上传</div>
  </header>
</template>
