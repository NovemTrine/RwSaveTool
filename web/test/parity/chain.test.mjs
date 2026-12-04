/* P1 对拍（下半场）：calcScore / killGroups / computeCompletions 整链。
 *
 * 这里的输入不是编的：`dump-save.py` 走真实解析路径导出 11 个战役的原始字段，
 * 以及旧实现算出的权威输出（score / completionSummary / regionLabel）。
 * 所以它验证的是「换实现后同一个存档得到同一组数字」，正是 BASELINE.md 关心的那件事。
 *
 * 判据：
 *   · score 全字段逐字节相同（含 groups 计数，能覆盖 killGroups 的聚合与排序）
 *   · completionSummary 逐字节相同；avgPct 允许 1e-9 容差（见下）
 */

import { test, describe, before } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

import { makeScore } from '../../src/domain/score.js'
import { computeCompletions } from '../../src/domain/completion.js'
import { BASE_ZH } from '../../src/domain/names.js'

const here = dirname(fileURLToPath(import.meta.url))
const CACHE = join(here, '..', 'fixtures', '.cache')
const SAVE = join(CACHE, 'save.json')       /* 旧界面导出的权威期望值（summary / labels） */
const RESULT = join(CACHE, 'result.json')   /* Node 侧跑解析器得到的完整 result（24 战役） */
const REGIONS = join(CACHE, 'regions.json')
const SCORE_TABLE = resolve(here, '..', '..', '..', 'data', 'creature_score.json')

const ready = existsSync(SAVE) && existsSync(RESULT) && existsSync(REGIONS) && existsSync(SCORE_TABLE)

let save = null
let parsed = null
let regions = null
let book = null

before(() => {
  if (!ready) return
  save = JSON.parse(readFileSync(SAVE, 'utf8'))
  parsed = JSON.parse(readFileSync(RESULT, 'utf8'))
  regions = JSON.parse(readFileSync(REGIONS, 'utf8'))
  const table = JSON.parse(readFileSync(SCORE_TABLE, 'utf8'))
  // 无自定义译名（fixture 里 translations 为 null）→ 用出厂表即等价
  book = makeScore({ table, creatureZh: BASE_ZH.creatures })
})

/* 深拷贝：computeCompletions 会就地写 r.completion，同一份数据不能重复用 */
const campaigns = () => JSON.parse(JSON.stringify(parsed.campaigns))

describe('P1 对拍 · 分数与完成度整链',
  { skip: !ready && '缺少 fixture：先跑 dump.py 与 dump-save.py' }, () => {
    test('calcScore 全战役逐字段一致', () => {
      /* 期望值来自 __rwTest.score(name)，它的内部是
         `campaigns.filter(c => c.slugcat === name)[0]` —— 只取该角色的**第一个**战役。
         所以这里也必须用同一条规则挑输入，否则会因为"拿第 2 个战役比第 1 个战役的输出"而假失败。 */
      const names = Object.keys(save.score)
      assert.ok(names.length >= 10, `战役数偏少：${names.length}`)
      for (const name of names) {
        const c = parsed.campaigns.find((x) => x.slugcat === name)
        assert.ok(c, `result 里找不到战役 ${name}`)
        const expected = JSON.parse(save.score[name])
        const actual = book.calcScore(c)
        // 钩子额外挂了 groups / karma，补齐后整体比对（键顺序也一致）
        actual.groups = book.killGroups(c.kills).length
        actual.karma = c.karma
        actual.karmaCap = c.karmaCap
        assert.equal(
          JSON.stringify(actual), JSON.stringify(expected),
          `${name} 分数不一致\n  期望 ${JSON.stringify(expected)}\n  实际 ${JSON.stringify(actual)}`
        )
      }
    })

    test('killGroups 聚合顺序与未知物种统计一致', () => {
      for (const c of parsed.campaigns) {
        const groups = book.killGroups(c.kills)
        // 按 total 降序，且同 species 不重复
        for (let i = 1; i < groups.length; i++) {
          assert.ok(groups[i - 1].total >= groups[i].total, `${c.slugcat} 击杀组未按数量降序`)
        }
        const seen = new Set()
        for (const g of groups) {
          assert.ok(!seen.has(g.name), `${c.slugcat} 击杀组重复：${g.name}`)
          seen.add(g.name)
        }
      }
    })

    test('computeCompletions 汇总与旧实现一致', () => {
      const expected = JSON.parse(save.summary)
      const result = { campaigns: campaigns() }
      computeCompletions(result, {
        regionData: (code) => regions[String(code || '').toUpperCase()] || null,
        strict: true,
        excludedMap: () => ({}),
        regionCount: Object.keys(regions).length,
        // 只用于 activeSources / totalSources 两个计数：fixture 导出时是 52/53
        sources: Array.from({ length: expected.totalSources }, (_, i) => ({
          enabled: i < expected.activeSources
        }))
      })
      const actual = result.completionSummary

      assert.equal(actual.regionsWithData, expected.regionsWithData, 'regionsWithData')
      assert.equal(actual.regionsTotal, expected.regionsTotal, 'regionsTotal')
      assert.equal(actual.importedCodes, expected.importedCodes, 'importedCodes')
      assert.equal(actual.activeSources, expected.activeSources, 'activeSources')
      assert.equal(actual.totalSources, expected.totalSources, 'totalSources')
      /* avgPct 用容差：它的值取决于 pcts 数组的**累加顺序**。这里双方的战役顺序
         已经一致（都来自同一次解析），但仍留 1e-9 余量以防浮点末位。
         0.001 就足以让界面上的百分比数字变化，所以这个容差远严于"看得见"。 */
      assert.ok(Math.abs(actual.avgPct - expected.avgPct) < 1e-9,
        `avgPct 偏差过大：期望 ${expected.avgPct} 实际 ${actual.avgPct}`)
    })

    test('每区完成度自洽（visited ≤ total，pct ∈ [0,100]）', () => {
      const result = { campaigns: campaigns() }
      computeCompletions(result, {
        regionData: (code) => regions[String(code || '').toUpperCase()] || null,
        strict: true,
        excludedMap: () => ({}),
        regionCount: Object.keys(regions).length,
        sources: []
      })
      let checked = 0
      for (const c of result.campaigns) {
        for (const r of c.regions) {
          const cp = r.completion
          if (!cp || cp.pct == null) continue
          checked++
          assert.ok(cp.visited <= cp.total,
            `${c.slugcat}/${r.name} 已访问 ${cp.visited} 超过分母 ${cp.total}`)
          assert.ok(cp.pct >= 0 && cp.pct <= 100,
            `${c.slugcat}/${r.name} pct 越界：${cp.pct}`)
          /* A-09 的核心不变量：denom = roomsAll − structuralDropped */
          assert.equal(cp.total, cp.roomsAll - cp.structuralDropped,
            `${c.slugcat}/${r.name} 分母不等于 全量−结构性孤岛`)
        }
      }
      assert.ok(checked > 180, `校验的区域数偏少：${checked}`)
    })

    test('regionLabel 与旧实现一致（含模组区域回退）', async () => {
      /* 这条只在没有自定义译名时可严格对拍；有覆盖时旧实现是 mutate 全局表，
         需要先回放 applyTranslations 才能等价，属于 P2 的设置页测试范围。 */
      if (save.translations) return
      const { makeNamebook } = await import('../../src/domain/names.js')
      const nb = makeNamebook({ regions: {}, translations: null })
      for (const name of Object.keys(save.labels)) {
        const map = JSON.parse(save.labels[name])
        for (const [code, label] of Object.entries(map)) {
          assert.equal(nb.regionLabel(code), label, `${name}/${code} 标签不一致`)
        }
      }
    })
  })
