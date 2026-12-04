<script setup>
/* 标签栏（`#tabs .tab`）。结构与旧 renderDetail 一致：data-tab + active 类。 */
import { TABS, useSession } from '../../stores/session.js'

const session = useSession()
</script>

<template>
  <div class="tabs" id="tabs">
    <button
      v-for="t in TABS"
      :key="t[0]"
      class="tab"
      :class="{ active: session.tab === t[0] }"
      type="button"
      :data-tab="t[0]"
      @click="session.setTab(t[0])"
    >{{ t[1] }}</button>
  </div>
</template>
