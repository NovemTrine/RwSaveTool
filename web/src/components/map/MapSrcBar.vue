<script setup>
/* 地图顶端的来源开关条。
 *
 * 与「区域数据」弹窗里那排 chips 是**同一份口径**：都是 `rd.layers` 的 `enabled`，
 * 点了都走 `set_source_enabled` 落盘。区别只是位置 —— 在图上切来源时不用先关地图、
 * 再开弹窗、再关弹窗。
 *
 * 切完要重算三样：房间集（右侧清单的分母）、SVG（几何）、副标题（来源名）。
 * 其中「等价来源」那种切换（MSE 模组层 ↔ Downfall 官方层）房间表其实一模一样，
 * 后端会按房间表指纹直接命中布局缓存 → 几乎无感。
 */
import { computed } from 'vue'
import { useMap } from '../../stores/map.js'
import { useSession } from '../../stores/session.js'
import { useConfig } from '../../stores/config.js'

const map = useMap()
const session = useSession()
const config = useConfig()

const busy = computed(() => map.srcBusy)

const chips = computed(() => {
  /* `map.rd` 是 markRaw 的（几百个房间，不能被 Vue 代理），所以层上的 `enabled`
     被 session 改掉后**不会**触发重算 —— 表现为「后端已经熄灭了、chip 还亮着」。
     `map.rev` 是 toggleSrc 主动 +1 的失效信号，读一下即可。 */
  void map.rev
  const rd = map.rd
  const hideDup = config.getUi('hideDupSources', true) !== false
  return ((rd && rd.layers) || []).slice()
    .sort((a, b) => (a.order || 0) - (b.order || 0))
    .filter((L) => {
      const id = L.sourceId || L.id
      if (!id) return false
      if (L.dupOf && hideDup) return false /* 重复层默认收起，要管它去「区域数据」 */
      return true
    })
    .map((L) => {
      const id = L.sourceId || L.id
      const dup = !!L.dupOf
      const on = !!L.enabled
      const name = L.sourceName || L.label || id
      const n = L.roomCount || (L.rooms || []).length
      const tip = name + ' · ' + n + ' 间' +
        (L.mapOnly ? ' · 仅地图，不参与分母' : '') +
        (dup ? ' · 与「' + dupLabel(L.dupOf) + '」内容重复' : '') +
        (on ? ' · 参与计算（点击熄灭）' : ' · 已熄灭（点击点亮）')
      return {
        id,
        name,
        n,
        on,
        dup,
        mapOnly: !!L.mapOnly,
        tip,
        cls: 'src-chip' + (on ? ' on' : '') +
          ' k-' + (L.sourceKind || 'mod') +
          (L.mapOnly ? ' maponly' : '') + (dup ? ' dup' : '')
      }
    })
})

function dupLabel(id) {
  const s = session.sources.find((x) => x.id === id)
  return s ? (s.name || id) : (id || '')
}
</script>

<template>
  <div class="map-src-bar" id="map-src-bar">
    <span class="ms-label">来源</span>
    <template v-if="chips.length">
      <button
        v-for="c in chips"
        :key="c.id"
        :class="c.cls"
        type="button"
        :data-msrc="c.id"
        :data-tip="c.tip"
        @click="map.toggleSrc(c.id)"
      ><span class="sc-n">{{ c.name }}</span><b>{{ c.n }}</b><i v-if="c.mapOnly">仅地图</i><i v-if="c.dup">重复</i></button>
    </template>
    <span v-else class="ms-note">没有可用的来源</span>
    <span v-if="busy" class="ms-note busy" id="map-src-note">正在重排…</span>
    <span v-else class="ms-note" id="map-src-note">亮 = 参与计算 · 点一下就地切换</span>
  </div>
</template>
