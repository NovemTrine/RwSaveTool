/* P2 对拍：Markdown 报告。
 *
 * 报告是"用户会存档、会转发"的产物，格式漂了比数字漂了更显眼（表格错列、
 * 章节顺序变了、脚注丢了）。所以这里做**整篇字符串**比对，而不是逐字段。
 *
 * 两侧喂同一份数据、**同一套算分函数**（新实现那一套），所以任何差异都只可能来自
 * 模板本身。数字层面的等价由 chain.test.mjs 负责，这里只管排版。
 * 唯一的例外是导出时间戳：两侧都调用 `new Date()`，因此先按行抹掉再比。
 */

import { test, describe, before } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

import { makeScore } from '../../src/domain/score.js'
import { computeCompletions } from '../../src/domain/completion.js'
import { buildMarkdown } from '../../src/domain/markdown.js'
import { legacyAvailable, LEGACY_UI } from './legacy.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const CACHE = join(here, '..', 'fixtures', '.cache')
const RESULT = join(CACHE, 'result.json')
const REGIONS = join(CACHE, 'regions.json')
const SCORE_TABLE = join(here, '..', '..', '..', 'data', 'creature_score.json')

const ready = legacyAvailable() && existsSync(RESULT) && existsSync(REGIONS) && existsSync(SCORE_TABLE)

/* 从旧界面抽出 mdCell + buildMarkdown 整段，注入依赖后调用。 */
function makeLegacyMarkdown() {
  const html = readFileSync(LEGACY_UI, 'utf8')
  const start = html.indexOf('function mdCell(v){')
  const end = html.indexOf('function exportMarkdown(){')
  assert.ok(start > 0 && end > start, '在旧界面里找不到 mdCell / buildMarkdown 锚点')
  const segment = html.slice(start, end)
  const factory = new Function(
    'state', 'currentCampaign', 'fmtBytes', 'fmtHMS', 'fmtNum',
    'calcScore', 'killGroups', 'lifetime', 'slugZh', 'regionZh', 'regionEn',
    segment + '\nreturn buildMarkdown;'
  )
  return factory
}

/* 时间戳那一行两侧必然不同（都是 new Date()），抹掉再比。 */
function stripStamp(md) {
  return String(md).replace(/^- 导出时间：.*$/m, '- 导出时间：<T>')
}

describe('P2 对拍：Markdown 报告', { skip: !ready && '缺少 fixture 或旧界面' }, () => {
  let result = null
  let regions = null
  let book = null

  before(() => {
    result = JSON.parse(readFileSync(RESULT, 'utf8'))
    regions = JSON.parse(readFileSync(REGIONS, 'utf8'))
    const table = JSON.parse(readFileSync(SCORE_TABLE, 'utf8'))
    book = makeScore({ table, creatureZh: {} })
    computeCompletions(result, {
      regionData: (code) => regions[String(code || '').toUpperCase()] || null,
      strict: true,
      excludedMap: () => ({}),
      regionCount: Object.keys(regions).length,
      sources: []
    })
  })

  test('整篇 Markdown 与旧实现逐字相同（时间戳除外）', () => {
    const campaign = result.campaigns.find((c) => c.slugcat === 'White') || result.campaigns[0]
    const file = { name: 'sav_White.txt', size: 152345 }

    const nb = {
      slugZh: (s) => (s === 'White' ? '白猫' : ''),
      regionZh: () => '',
      regionEn: () => ''
    }

    const mine = buildMarkdown({
      result,
      campaign,
      file,
      namebook: nb,
      scorebook: book,
      fmtBytes: (n) => n + ' B',
      now: new Date('2026-12-04T13:00:00')
    })

    const factory = makeLegacyMarkdown()
    const legacyBuild = factory(
      { result, file },
      () => campaign,
      (n) => n + ' B',
      book.fmtHMS,
      book.fmtNum,
      book.calcScore,
      book.killGroups,
      book.lifetime,
      nb.slugZh, nb.regionZh, nb.regionEn
    )
    const theirs = legacyBuild(result)

    const a = stripStamp(mine).split('\n')
    const b = stripStamp(theirs).split('\n')

    if (a.length !== b.length) {
      assert.fail(`行数不同：新 ${a.length} / 旧 ${b.length}\n`
        + `首处差异在第 ${a.findIndex((x, i) => x !== b[i]) + 1} 行`)
    }
    for (let i = 0; i < a.length; i++) {
      assert.equal(a[i], b[i], `第 ${i + 1} 行不同\n  新: ${a[i]}\n  旧: ${b[i]}`)
    }
  })

  test('报告包含三张必有的表与口径脚注', () => {
    const campaign = result.campaigns[0]
    const md = buildMarkdown({
      result,
      campaign,
      file: { name: 'x.txt', size: 1 },
      namebook: { slugZh: () => '', regionZh: () => '', regionEn: () => '' },
      scorebook: book,
      fmtBytes: (n) => n + ' B'
    })
    assert.match(md, /^# 雨世界存档分析报告$/m)
    assert.match(md, /^## 二、区域完成度$/m)
    assert.match(md, /^## 全部角色$/m)
    assert.match(md, /只对特定角色存在（EXCLUSIVEROOM）/)
    /* 表格列数一致性：每条数据行的 | 数量必须与表头一致，否则渲染会错列 */
    const lines = md.split('\n')
    const headIdx = lines.findIndex((l) => l.startsWith('| 区域 | 名称 |'))
    assert.ok(headIdx > 0, '找不到区域表表头')
    const cols = (lines[headIdx].match(/\|/g) || []).length
    for (let i = headIdx + 2; i < lines.length; i++) {
      if (!lines[i].startsWith('|')) break
      assert.equal((lines[i].match(/\|/g) || []).length, cols,
        `第 ${i + 1} 行竖线数量与表头不一致（会把表格错列）：${lines[i].slice(0, 80)}`)
    }
  })
})
