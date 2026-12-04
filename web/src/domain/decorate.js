/* 区域名补全 —— 逐字平移自旧界面的 decorateRegions()。
 *
 * 给每个战役补「当前雨眠点所属区域」，给每个区域补中英文名。
 * 缩写在对照表里的 → 写入中文/英文；不在表里的 → 用区域数据里的原名（DisplayName）；
 * 连数据都没有才退回原始缩写。
 *
 * 这一步必须早于 computeCompletions：后者不依赖它，但所有渲染都依赖它，
 * 而 completionSummary 的计数会进 meta 卡片，两者在同一次 render 里读。
 */

import { denAbbr } from './names.js'

/**
 * @param {object} res     解析结果（就地修改，与旧实现一致）
 * @param {object} namebook makeNamebook() 的返回值（含用户译名覆盖）
 * @returns {object} res
 */
export function decorateRegions(res, namebook) {
  const { regionInfo, regionZh, regionEn } = namebook
  let matched = 0
  let missed = 0

  for (const c of res.campaigns || []) {
    const ab = denAbbr(c.denPos)
    const info = ab ? regionInfo(ab) : null
    c.denRegionAbbr = ab
    c.denRegionMatched = !!info
    c.denRegionZh = ab ? (regionZh(ab) || '未识别') : '—'
    c.denRegionEn = ab ? regionEn(ab) : ''
    c.denRegion = info ? { abbr: ab, zh: info.zh, en: info.en } : null
    if (info) matched++
    else if (ab) missed++

    for (const r of c.regions || []) {
      const i2 = regionInfo(r.name)
      r.zh = regionZh(r.name) || '未识别'
      r.en = regionEn(r.name)
      r.regionMatched = !!i2
    }
  }

  res.regionMatch = { matched, missed, total: matched + missed }
  return res
}
