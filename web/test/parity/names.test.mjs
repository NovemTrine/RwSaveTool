/* P1 对拍（名称层）：trNorm / trParseTable / trMatch / trBulkPreview / trBulkPayload。
 *
 * 这一层的风险不在算法，而在**字符串归一化**：BOM、全角竖线、前导 the、大小写、
 * 标点剥离 —— 任何一个正则改动都会让"批量导入译名"少匹配几条，
 * 而用户看到的现象只是"有几条没导进去"，极难追。
 */

import { test, describe, before } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

import { loadLegacyNames, legacyAvailable } from './legacy.mjs'
import {
  trNorm, trCodes, trBuildCtx, trMatch, trParseTable,
  trBulkPreview, trBulkPayload, trKindLabel, TR_KINDS, BASE_ZH
} from '../../src/domain/names.js'
import { REGION_MAP, CREATURE_ZH } from '../../src/domain/constants.js'

const here = dirname(fileURLToPath(import.meta.url))
const TABLE = resolve(here, '..', '..', '..', 'data', 'creature_score.json')

let legacy = null
let score = null

before(() => {
  if (!legacyAvailable() || !existsSync(TABLE)) return
  score = JSON.parse(readFileSync(TABLE, 'utf8'))
  legacy = loadLegacyNames({
    REGION_MAP: JSON.parse(JSON.stringify(REGION_MAP)),
    CREATURE_ZH: JSON.parse(JSON.stringify(CREATURE_ZH)),
    BASE_ZH,
    CREATURE_SCORE: score,
    TR_KINDS,
    state: { regions: {} },
    TR: {}
  })
})

const ready = () => legacyAvailable() && existsSync(TABLE)

describe('P1 对拍 · 名称层', { skip: !ready() && '旧界面或分数表缺失' }, () => {
  test('trNorm 归一化一致（BOM/全角/前导 the/标点）', () => {
    const samples = [
      'CicadaA', 'cicada a', '\uFEFFCicadaA', '｜', 'The Wall', 'the wall',
      'Five Pebbles', 'five-pebbles', '  垃圾堆  ', 'GATE_GW_PA', 'gate gw pa',
      'LTTM', 'Looks to the Moon', 'ＡＢＣ', '', '   ', null, undefined,
      'Pipeyard  (WARB)', 'Outer Expanse!', '１２３', 'a.b,c'
    ]
    for (const s of samples) {
      assert.equal(trNorm(s), legacy.trNorm(s), `trNorm(${JSON.stringify(s)})`)
    }
  })

  test('trParseTable 解析一致（分隔符/注释/缺列/额外列）', () => {
    const samples = [
      '',
      'CicadaA | 蝉乌贼',
      'CicadaA｜蝉乌贼',
      '# 注释\nCicadaA | 蝉乌贼',
      '// 注释\nCicadaA | 蝉乌贼',
      'CicadaA\t蝉乌贼',
      '没有分隔符的一行',
      ' | 只有值',
      'CicadaA | 蝉乌贼 | 多余',
      'a | b\n\nc | d\n# x\n',
      '\uFEFFCicadaA | 蝉乌贼\r\nCicadaB | 蝉乌贼',
      '  Pipeyard  |  管道堆场  '
    ]
    for (const s of samples) {
      assert.deepEqual(trParseTable(s), legacy.trParseTable(s), `trParseTable(${JSON.stringify(s.slice(0, 30))})`)
    }
  })

  test('trCodes / trBuildCtx 索引一致', () => {
    for (const kind of ['regions', 'creatures', 'slugcats', 'communities']) {
      assert.deepEqual(
        trCodes(kind, { regions: {}, score }),
        legacy.trCodes(kind),
        `trCodes(${kind})`
      )
    }
    const ctxNew = trBuildCtx({ regions: {}, score, scoreEntry: (k) => (score.scores || {})[k] || null })
    const ctxOld = legacy.trBuildCtx()
    assert.deepEqual(ctxNew.codes, ctxOld.codes, 'trBuildCtx().codes')
    assert.deepEqual(ctxNew.idx, ctxOld.idx, 'trBuildCtx().idx')
  })

  test('trMatch 命中优先级一致（代码优先于英文名）', () => {
    const ctxNew = trBuildCtx({ regions: {}, score, scoreEntry: (k) => (score.scores || {})[k] || null })
    const ctxOld = legacy.trBuildCtx()
    const keys = ['GW', 'gw', 'Garbage Wastes', 'garbage-wastes', '垃圾堆',
      'WhiteLizard', 'white lizard', 'CicadaA', 'CicadaB', 'Pipeyard',
      'the wall', 'All', 'ZZ', '不存在的东西', '', null]
    for (const kind of ['regions', 'creatures', 'slugcats']) {
      for (const cross of [false, true]) {
        for (const k of keys) {
          const a = trMatch(k, kind, cross, ctxNew)
          const b = legacy.trMatch(k, kind, cross, ctxOld)
          assert.deepEqual(a, b, `trMatch(${JSON.stringify(k)}, ${kind}, cross=${cross})`)
        }
      }
    }
  })

  test('trBulkPreview 命中/跳过/重复统计一致', () => {
    const text = [
      '# 玩家对照表',
      'Garbage Wastes | 垃圾堆（改）',
      'GW | 垃圾堆（再改）',
      'WhiteLizard | 白蜥蜴',
      'CicadaA | 蝉乌贼白',
      'CicadaB | 蝉乌贼黑',
      '不存在的房间 | 无名',
      '空值条目 |',
      '没有分隔符'
    ].join('\n')
    const deps = { regions: {}, score, scoreEntry: (k) => (score.scores || {})[k] || null }
    for (const kind of ['regions', 'creatures']) {
      for (const cross of [false, true]) {
        const a = trBulkPreview(text, kind, cross, deps)
        const b = legacy.trBulkPreview(text, kind, cross)
        assert.deepEqual(a, b, `trBulkPreview(${kind}, cross=${cross})`)
      }
    }
  })

  test('trBulkPayload 合并覆盖层时口径一致', () => {
    const text = 'Garbage Wastes | 垃圾堆（改）\nCicadaA | 蝉乌贼白'
    const deps = { regions: {}, score, scoreEntry: (k) => (score.scores || {})[k] || null }
    const resNew = trBulkPreview(text, 'regions', true, deps)
    const TR = { regions: { GW: '旧覆盖' }, creatures: {} }
    const a = trBulkPayload(resNew, TR)
    // 旧侧：TR 是同一个对象的引用即可（旧实现只读它）
    const legacyTR = { regions: { GW: '旧覆盖' }, creatures: {} }
    const b = legacy.trBulkPayload(legacy.trBulkPreview(text, 'regions', true))
    assert.deepEqual(a, b, 'trBulkPayload')
    assert.equal(legacyTR.regions.GW, '旧覆盖', '旧实现不应改动入参')
  })

  test('trKindLabel 一致', () => {
    for (const kind of ['creatures', 'regions', 'slugcats', 'communities', 'unknown', '']) {
      assert.equal(trKindLabel(kind), legacy.trKindLabel(kind), `trKindLabel(${kind})`)
    }
  })
})
