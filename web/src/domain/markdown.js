/* Markdown 报告生成 —— 逐字平移自旧 `buildMarkdown()`（ui/rw_gui.html L5180）。
 *
 * 为什么放在 domain 层：它是**纯文本产出**，不碰 DOM、不碰文件系统，
 * 所以能在 Node 里被单独对拍（`__rwTest.markdown()` 也是直接调它）。
 * 报告里的每个数字都来自已算好的 `completion` / `calcScore`，这里只做排版。
 *
 * 三条容易抄错的细节：
 *
 * 1. **表格单元格必须转义 `|` 并压掉换行**（`mdCell`）。房间名里有竖线时
 *    会把整张表错列 —— 这是 Markdown 特有的坑，不转义就是肉眼可见的坏文件。
 * 2. **时间戳用 `toLocaleString('zh-CN', {hour12:false})`**，不要自己拼。
 *    24 小时制、无 AM/PM、斜杠分隔，都是旧报告的样子。
 * 3. **"估算分数"那行带 `≈`，圣徒额外标 `× 1.35`**。分数是估算值这件事
 *    必须在正文里出现一次，不能只写脚注。
 */

/* Markdown 单元格转义：竖线会让表格错列，换行会截断行。 */
export function mdCell(v) {
  return String(v == null ? '' : v).replace(/\|/g, '\\|').replace(/\r?\n/g, ' ').trim()
}

/* 导出文件名基名：去掉路径分隔符（Windows 不允许）与扩展名。 */
export function fileBase(fileName) {
  const n = fileName || 'rainworld'
  return String(n).replace(/[\\/:*?"<>|]/g, '_').replace(/\.[^.]+$/, '')
}

/* 导出时间戳。单独抽出来是为了让测试可以注入固定值。 */
export function stampNow(now) {
  return (now || new Date()).toLocaleString('zh-CN', { hour12: false })
}

/* 生成整份报告。
 *
 * opts:
 *   result    解析结果（campaigns / completionSummary）
 *   campaign  当前战役（可为 null）
 *   file      { name, size }
 *   namebook  makeNamebook() 的产物（slugZh / regionZh / regionEn）
 *   scorebook makeScore() 的产物（calcScore / killGroups）
 *   fmtBytes  字节格式化（与界面同一份实现）
 *   now       注入时间，默认当前时刻
 */
export function buildMarkdown(opts) {
  const res = opts.result
  const c = opts.campaign
  const file = opts.file || {}
  const nb = opts.namebook
  const sb = opts.scorebook
  const fmtBytes = opts.fmtBytes
  const L = []

  L.push('# 雨世界存档分析报告')
  L.push('')
  L.push('- 存档文件：`' + mdCell(file.name) + '`' +
    (file.size ? '（' + fmtBytes(file.size) + '）' : ''))
  L.push('- 导出时间：' + stampNow(opts.now))
  L.push('- 角色战役：' + res.campaigns.length + ' 个 · 当前查看：' +
    (c ? c.slugcat + (nb.slugZh(c.slugcat) ? '（' + nb.slugZh(c.slugcat) + '）' : '') : '—'))
  if (res.completionSummary) {
    L.push('- 区域数据：' + res.completionSummary.importedCodes + ' 个区域已导入；本次统计里 ' +
      res.completionSummary.regionsWithData + ' / ' + res.completionSummary.regionsTotal + ' 个区域有分母')
  }
  L.push('')

  if (c) {
    /* lifetime 由调用方注入会多一层参数，这里直接从 scorebook 取，保持与界面同源 */
    const life = sb.lifetime(c)
    L.push('## 一、' + c.slugcat + (nb.slugZh(c.slugcat) ? '（' + nb.slugZh(c.slugcat) + '）' : ''))
    L.push('')
    L.push('| 项目 | 数值 |')
    L.push('|---|---|')
    L.push('| 周期 | ' + mdCell(c.cycle == null ? '—' : c.cycle) + ' |')
    L.push('| 存活时长（TOTTIME） | ' + sb.fmtHMS(life.alive) + ' |')
    L.push('| 死亡相关时长（DEATHTIME） | ' + sb.fmtHMS(life.dead) + ' |')
    L.push('| 总游玩时长 | ' + sb.fmtHMS(life.total) + ' |')
    L.push('| 死亡 / 生存 | ' + mdCell(c.deaths == null ? '—' : c.deaths) + ' / ' +
      mdCell(c.survives == null ? '—' : c.survives) + ' |')
    L.push('| 业力 | ' + mdCell(c.karma == null ? '—' : c.karma) +
      (c.karmaCap == null ? '' : ' / ' + c.karmaCap) + ' |')
    /* 通行证那一行与乘数都已下线（v1.3.2 №4 / §28）：分数 = 基础分（圣徒再 ×1.35）。 */
    const msc = sb.calcScore(c)
    L.push('| 估算分数 | ≈ ' + sb.fmtNum(msc.total) + '（基础分 ' + sb.fmtNum(msc.base) +
      (msc.saint > 1 ? ' × 圣徒 1.35' : '') + '） |')
    L.push('')

    const rows = c.regions.slice().sort((a, b) => String(a.name).localeCompare(String(b.name)))
    L.push('## 二、区域完成度')
    L.push('')
    L.push('| 区域 | 名称 | 已访 / 分母 | 完成度 | 庇护所 | 大门 | 珍珠 | 回响 | 最后更新 |')
    L.push('|---|---|---|---|---|---|---|---|---|')
    rows.forEach((r) => {
      const cp = r.completion || {}
      const zhName = r.zh || nb.regionZh(r.name) || ''
      const enName = r.en || nb.regionEn(r.name) || ''
      const name = (zhName + (enName ? ' / ' + enName : '')) || '未识别'
      const comp = cp.pct == null ? '—' : cp.pct.toFixed(1) + '%'
      const sub = []
      if (cp.variant) sub.push('变体 ' + cp.variant)
      if (cp.conditionalDropped) sub.push('条件房间 −' + cp.conditionalDropped)
      if (cp.unknown) sub.push('来源未知 ' + cp.unknown)
      L.push('| ' + mdCell(r.name) + ' | ' + mdCell(name) + ' | ' +
        (cp.total == null ? mdCell((r.roomsVisited || 0) + ' 间已访') : (cp.visited + ' / ' + cp.total)) + ' | ' +
        comp + ' | ' +
        (cp.sheltersTotal ? cp.sheltersVisited + ' / ' + cp.sheltersTotal : '—') + ' | ' +
        (cp.gatesTotal ? cp.gatesVisited + ' / ' + cp.gatesTotal : '—') + ' | ' +
        mdCell((r.pearlTotal || 0) || '—') + ' | ' +
        mdCell((c.ghosts || {})[r.name] || 0) + ' | ' +
        mdCell(r.lastCycle == null ? '—' : r.lastCycle) +
        (sub.length ? '（' + mdCell(sub.join(' · ')) + '）' : '') + ' |')
    })
    L.push('')

    const kp = sb.killGroups(c.kills).slice(0, 10)
    if (kp.length) {
      L.push('## 三、击杀统计（前 10）')
      L.push('')
      L.push('| 物种 | 次数 | 估算得分 |')
      L.push('|---|---|---|')
      kp.forEach((k) => {
        L.push('| ' + mdCell(k.name + (k.en ? '（' + k.en + '）' : '')) + ' | ' + k.total + ' | ' +
          (k.score ? k.score : (k.unknown ? '未收录' : '0')) + ' |')
      })
      L.push('')
    }
  }

  L.push('## 全部角色')
  L.push('')
  L.push('| 角色 | 周期 | 业力 | 存活时长 | 总时长 | 存活占比 | 死亡 | 生存 | 区域 | 平均完成度 | 估算分数 |')
  L.push('|---|---|---|---|---|---|---|---|---|---|---|')
  res.campaigns.forEach((item) => {
    const lf = sb.lifetime(item)
    const isc = sb.calcScore(item)
    const pcts = (item.regions || [])
      .map((r) => r.completion && r.completion.pct)
      .filter((v) => v != null)
    const avg = pcts.length
      ? (pcts.reduce((a, b) => a + b, 0) / pcts.length).toFixed(1) + '%'
      : '—'
    L.push('| ' + mdCell(item.slugcat + (nb.slugZh(item.slugcat) ? '（' + nb.slugZh(item.slugcat) + '）' : '')) + ' | ' +
      mdCell(item.cycle == null ? '—' : item.cycle) + ' | ' +
      mdCell((item.karma == null ? '—' : item.karma) + (item.karmaCap == null ? '' : ' / ' + item.karmaCap)) + ' | ' +
      sb.fmtHMS(lf.alive) + ' | ' + sb.fmtHMS(lf.total) + ' | ' +
      (lf.pct == null ? '—' : lf.pct.toFixed(1) + '%') + ' | ' +
      mdCell(item.deaths == null ? '—' : item.deaths) + ' | ' +
      mdCell(item.survives == null ? '—' : item.survives) + ' | ' +
      (item.regions || []).length + ' | ' + avg + ' | ' +
      '≈ ' + sb.fmtNum(isc.total) + ' |')
  })
  L.push('')
  L.push('---')
  L.push('')
  L.push('> 说明：总时长 = 存活时长 TOTTIME + 死亡相关时长 DEATHTIME（与游戏内速通计时器同口径）。')
  L.push('> 业力按游戏内显示口径（存档为 0 基，界面 +1 并夹在 1~10）。')
  L.push('> 分数 = 食物×1 + 雨眠×10 − 死亡×3 − 退出×3 − 存活分钟 + Σ(击杀×剧情分值)，圣徒 ×1.35；')
  L.push('> 不含神经元 / 珍珠 / 飞升 / 遇见迭代器等剧情加成，属**估算值**；未收录物种按 0 分。')
  L.push('> 分母 = 点亮来源的房间并集；「仅地图」来源不参与分母；角色有专属地图版本时按该版本清单计算；')
  L.push('> 只对特定角色存在（EXCLUSIVEROOM）或对该角色隐藏（HIDEROOM）的房间已从分母剔除；')
  L.push('> 「来源未知」= 存档去过但没有任何已导入来源认领的房间，不计入分母。')
  L.push('')
  return L.join('\n')
}

/* 浏览器侧下载。<a download> 落进 WebView2 的下载目录 —— 与旧实现一致。
 * （地图 SVG/PNG 导出走的是后端 `export_save`「另存为」，两者不是一条路：
 *  报告是"看一眼/转存"的小文件，另存为对它反而是多余的一次点击。） */
export function downloadText(filename, mime, text) {
  const blob = new Blob([text], { type: mime })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = filename
  document.body.appendChild(a)
  a.click()
  setTimeout(() => {
    document.body.removeChild(a)
    URL.revokeObjectURL(a.href)
  }, 0)
}
