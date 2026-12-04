/* P1 对拍：新 domain 层 vs 旧界面抽出的实现。
 *
 * 判据是 **输出逐字节相同**（JSON.stringify 等值），不是"看起来差不多"。
 * 这条判据很严，但正是它值得跑：selects/排序/键序一旦有差，后续 16 张地图指纹
 * 与 24 战役 × 232 区域的 numbers 快照就会一起漂。
 *
 * 运行：npm run parity
 * 前置：python web/test/fixtures/dump.py   （生成 .cache/regions.json）
 */

import { test, describe, before } from 'node:test'
import assert from 'node:assert/strict'

import { loadLegacy, loadFixtures, legacyAvailable, SLUGCATS } from './legacy.mjs'
import { regionRoomSets, canonSlugcat, mySlugcatNames } from '../../src/domain/completion.js'
import { regionGraph, reachClosure, gatePeers } from '../../src/domain/reach.js'

let fixtures = null
let legacy = null

before(() => {
  if (!legacyAvailable()) return
  fixtures = loadFixtures()
})

const CODES = () => Object.keys(fixtures).sort()

/* 深比较：先比 JSON 文本，不一致再定位差异，报错信息才 actionable。 */
function assertSame(actual, expected, label) {
  const a = JSON.stringify(actual)
  const b = JSON.stringify(expected)
  if (a === b) return
  // 找出第一个不同的键，避免把几 KB 的对象整个倒出来
  const diff = firstDiff(expected, actual, '')
  assert.fail(`${label} 输出不一致：\n  期望 ${diff}\n`)
}

function firstDiff(a, b, path) {
  if (a === b) return '(相等)'
  if (a == null || b == null) return `${path} 期望 ${JSON.stringify(a)} 实际 ${JSON.stringify(b)}`
  if (typeof a !== typeof b) return `${path} 类型 期望 ${typeof a} 实际 ${typeof b}`
  if (typeof a !== 'object') return `${path} 期望 ${JSON.stringify(a)} 实际 ${JSON.stringify(b)}`
  const ka = Object.keys(a), kb = Object.keys(b)
  if (ka.length !== kb.length) return `${path} 键数 期望 ${ka.length} 实际 ${kb.length}（${ka.slice(0, 6)} vs ${kb.slice(0, 6)}）`
  for (const k of ka) {
    if (!(k in b)) return `${path}.${k} 期望存在，实际缺失`
    const d = firstDiff(a[k], b[k], path ? `${path}.${k}` : k)
    if (d !== '(相等)') return d
  }
  if (ka.join() !== Object.keys(b).join()) {
    return `${path} 键顺序不同\n    期望 ${ka.slice(0, 10).join(',')}\n    实际 ${Object.keys(b).slice(0, 10).join(',')}`
  }
  return '(相等)'
}

describe('P1 对拍 · domain 层', { skip: !legacyAvailable() && '旧界面已删除（P6 之后不再对拍）' }, () => {
  let legacyStrict, legacyLoose

  before(() => {
    legacyStrict = loadLegacy({ strict: true })
    legacyLoose = loadLegacy({ strict: false })
  })

  test('fixture 覆盖足够多的区域', () => {
    assert.ok(CODES().length >= 100, `区域数偏少：${CODES().length}`)
  })

  test('regionRoomSets（严格口径）· 全区域 × 全角色', () => {
    let compared = 0
    for (const code of CODES()) {
      const rd = fixtures[code]
      for (const cat of SLUGCATS) {
        const actual = regionRoomSets(rd, cat, { strict: true, excludedMap: () => ({}) })
        const expected = legacyStrict.regionRoomSets(rd, cat)
        assertSame(actual, expected, `regionRoomSets(${code}, ${cat || '(空)'})`)
        compared++
      }
    }
    assert.ok(compared > 1000, `对拍组合数偏少：${compared}`)
  })

  test('regionRoomSets（宽松口径）· 全区域 × 全角色', () => {
    for (const code of CODES()) {
      const rd = fixtures[code]
      for (const cat of SLUGCATS) {
        const actual = regionRoomSets(rd, cat, { strict: false, excludedMap: () => ({}) })
        const expected = legacyLoose.regionRoomSets(rd, cat)
        assertSame(actual, expected, `regionRoomSets loose(${code}, ${cat || '(空)'})`)
      }
    }
  })

  test('regionGraph 一致（节点、边、统计）', () => {
    for (const code of CODES()) {
      const rd = fixtures[code]
      for (const cat of SLUGCATS) {
        const setsNew = regionRoomSets(rd, cat, { strict: true, excludedMap: () => ({}) })
        const setsOld = legacyStrict.regionRoomSets(rd, cat)
        if (!setsOld) continue
        assertSame(regionGraph(setsNew), legacyStrict.regionGraph(setsOld), `regionGraph(${code}, ${cat || '(空)'})`)
      }
    }
  })

  test('reachClosure 一致（空/部分/全量种子三态）', () => {
    let n = 0
    for (const code of CODES()) {
      const rd = fixtures[code]
      for (const cat of SLUGCATS) {
        const setsNew = regionRoomSets(rd, cat, { strict: true, excludedMap: () => ({}) })
        const setsOld = legacyStrict.regionRoomSets(rd, cat)
        if (!setsOld || !setsNew) continue
        const gNew = regionGraph(setsNew)
        const gOld = legacyStrict.regionGraph(setsOld)
        const all = Object.keys(setsNew.names).sort()
        const visitedSets = [
          [],                                        /* no-seed：整区没去过 */
          all.slice(0, Math.ceil(all.length / 3)),   /* 部分探索 */
          all.slice(0, Math.ceil(all.length / 2)),
          all                                        /* 全通 */
        ]
        for (const visited of visitedSets) {
          const a = reachClosure(gNew, visited, null, code)
          const b = legacyStrict.reachClosure(gOld, visited, null, code)
          assertSame(a, b, `reachClosure(${code}, ${cat || '(空)'}, visited=${visited.length})`)
          n++
        }
      }
    }
    assert.ok(n > 3000, `闭包对拍组合数偏少：${n}`)
  })

  test('canonSlugcat / mySlugcatNames 别名一致', () => {
    const names = ['White', 'white', 'SURVIVOR', 'Spear', 'spearmaster', 'Night', 'Pale',
      'Enot', 'saint', 'Artificer', '', null, undefined, '  Rivulet  ', 'red']
    for (const n of names) {
      assert.equal(canonSlugcat(n), legacyStrict.canonSlugcat(n), `canonSlugcat(${JSON.stringify(n)})`)
      assertSame(mySlugcatNames(n), legacyStrict.mySlugcatNames(n), `mySlugcatNames(${JSON.stringify(n)})`)
    }
  })

  test('gatePeers 解析一致', () => {
    const gateNames = ['GATE_GW_PA', 'GATE_4B_AB', 'GATE_X', 'ROOM_GW_PA', '', null, 'gate_lm_cc']
    for (const g of gateNames) {
      assertSame(gatePeers(g), legacyStrict.gatePeers(g), `gatePeers(${JSON.stringify(g)})`)
    }
  })
})
