<script setup>
/* 文件信息卡 +#meta-grid（10 格）。字段顺序与旧 renderMeta 一致 —— 脚本会数格子。 */
import { computed } from 'vue'
import { useSession, formatBytes } from '../../stores/session.js'
import { useUi } from '../../stores/ui.js'
import { buildMarkdown, downloadText, fileBase } from '../../domain/markdown.js'
import { call, hasBridge } from '../../api/bridge.js'

const session = useSession()
const ui = useUi()

function fmtInt(n) {
  return (typeof n === 'number' && isFinite(n)) ? n.toLocaleString('en-US') : '—'
}

const cells = computed(() => {
  void session.rev          // summary 是原地改写的，见 CampaignList 的同名说明
  const res = session.result
  if (!res) return []
  const m = res.meta || {}
  const sum = session.summary
  return [
    ['文件大小', formatBytes(m.fileSize)],
    ['角色战役', m.campaignCount],
    ['当前角色', m.currentSlugcat || (res.progression && res.progression.currentSlugcat) || '—'],
    ['数据段', fmtInt(m.proglineCount)],
    ['存档串长度', fmtInt(m.saveStringLength) + ' 字符'],
    ['地图缩略图', fmtInt(m.mapThumbnails) + ' 张'],
    ['读取键', m.chosen],
    ['区域缩写匹配',
      res.regionMatch ? `${res.regionMatch.matched} / ${res.regionMatch.total}` : '—'],
    ['区域数据', sum ? `${sum.regionsWithData} / ${sum.regionsTotal} 有分母` : '—'],
    ['校验和', m.checksum || '—']
  ]
})

/* 导出 JSON：整份解析结果原样落盘（含 completion / reach，便于二次分析）。
   缩进 2 空格是为了人能直接读 diff —— 这份文件常被拿去比对版本。 */
function exportJson() {
  const res = session.result
  if (!res) return
  try {
    downloadText(fileBase(session.file && session.file.name) + '.analysis.json',
      'application/json', JSON.stringify(res, null, 2))
    ui.showToast('已导出 JSON')
  } catch (e) {
    ui.showToast('导出失败：' + (e && e.message ? e.message : e))
  }
}

function exportMarkdown() {
  const res = session.result
  if (!res) return
  try {
    const md = buildMarkdown({
      result: res,
      campaign: session.currentCampaign,
      file: session.file,
      namebook: session.namebook,
      scorebook: session.scorebook,
      fmtBytes
    })
    downloadText(fileBase(session.file && session.file.name) + '.report.md',
      'text/markdown;charset=utf-8', md)
    ui.showToast('已导出 Markdown')
  } catch (e) {
    ui.showToast('导出失败：' + (e && e.message ? e.message : e))
  }
}

/* Wiki 地址**写死在前端**、后端只做域名白名单校验（旧实现同样如此）：
   两端都不读 config，避免以后有人把可配置 URL 当成"功能"。 */
const WIKI_URL = 'https://rainworld.miraheze.org/wiki/Rain_World_Wiki'

async function openWiki() {
  if (hasBridge()) {
    try {
      const res = await call('open_url', WIKI_URL)
      if (!res || !res.ok) ui.showToast('打不开浏览器：' + ((res && res.error) || '未知原因'))
    } catch (e) {
      ui.showToast('打不开浏览器：' + (e && e.message ? e.message : e))
    }
  } else if (window.open) {
    window.open(WIKI_URL, '_blank', 'noopener')
  }
}
</script>

<template>
  <div class="meta-card">
    <div class="meta-top">
      <div class="meta-file" id="meta-file">{{ session.file.name }}</div>
      <div class="meta-actions">
        <button id="open-wiki" class="btn ghost" type="button"
                title="在浏览器打开雨世界 Wiki（rainworld.miraheze.org）"
                @click="openWiki">Wiki ↗</button>
        <button id="export" class="btn" type="button" @click="exportJson">导出 JSON</button>
        <button id="export-md" class="btn ghost" type="button" @click="exportMarkdown">导出 Markdown</button>
        <button id="reset" class="btn ghost" type="button" @click="session.reset()">重新选择</button>
      </div>
    </div>
    <div class="meta-grid" id="meta-grid">
      <div v-for="c in cells" :key="c[0]" class="meta-cell">
        <div class="k">{{ c[0] }}</div>
        <div class="v">{{ c[1] }}</div>
      </div>
    </div>
    <div class="warn-row" id="warn-row"></div>
  </div>
</template>
