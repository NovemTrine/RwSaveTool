<script setup>
/* 「数据」列的来源开关（`sourceChipsHTML` 的组件版）。
 *
 * 这是全界面唯一能改变分母的地方：点一下 = 该来源参与/退出完成度计算。
 * 所以类名与 `data-src` 必须保留 —— `check_map.py`、`check_denom.py` 都是
 * 靠 `[data-src]` 找它再 click() 的。
 *
 * 两个显示规则照抄旧实现：
 *   · 「仅地图」层（没有 world 文件）不参与分母，但仍要显示，否则用户会以为丢了数据；
 *   · 「与官方层重复」的层默认折叠（hideDupSources），否则模组一多，一列能撑出十几行。
 */
import { computed } from 'vue'
import { useSession } from '../../stores/session.js'

const props = defineProps({
  code: { type: String, required: true },
  /* 没有任何层时显示什么：{ cls, text }。旧实现是把整段 <span> 传进来。 */
  fallback: { type: Object, default: null }
})

const session = useSession()

const layers = computed(() => {
  void session.rev
  const rd = session.regions[String(props.code || '').toUpperCase()]
  return (rd && rd.layers) || []
})

function dupLabel(id) {
  const s = session.sources.find((x) => x.id === id)
  return s ? (s.name || id) : (id || '')
}

const chips = computed(() => layers.value.map((L) => {
  const on = !!L.enabled
  const name = L.sourceName || L.label || L.id
  const dup = !!L.dupOf
  const mapOnly = !!L.mapOnly

  let tip = name + ' · ' + (L.roomCount || 0) + ' 间'
  tip += mapOnly
    ? ' · 仅地图：没有 world 文件，不参与分母'
    : (on ? ' · 参与计算' : ' · 已熄灭，不参与计算')
  if (dup) tip += ' · 与「' + dupLabel(L.dupOf) + '」内容重复，已默认折叠'
  if (L.upToDate === false) tip += ' · 源文件已变化，建议重新导入'
  tip += '（点击' + (on ? '熄灭' : '点亮') + '）'

  return {
    id: L.sourceId || L.id,
    name,
    count: L.roomCount || 0,
    on,
    mapOnly,
    dup,
    hidden: dup && session.hideDupSources,
    cls: 'src-chip' + (on ? ' on' : '') + ' k-' + (L.sourceKind || 'mod') +
      (mapOnly ? ' maponly' : '') + (dup ? ' dup' : ''),
    tip
  }
}).filter((c) => !c.hidden))

const empty = computed(() => !layers.value.length)
</script>

<template>
  <span v-if="empty" class="tag" :class="fallback ? fallback.cls : 'off'">{{ fallback ? fallback.text : '缺数据' }}</span>
  <div v-else class="src-col">
    <button
      v-for="c in chips" :key="c.id"
      :class="c.cls" type="button" :data-src="c.id" :data-tip="c.tip"
      @click.stop="session.toggleSource(c.id)"
    ><span class="sc-n">{{ c.name }}</span><b>{{ c.count }}</b><i v-if="c.mapOnly">仅地图</i><i v-if="c.dup">重复</i></button>
  </div>
</template>
