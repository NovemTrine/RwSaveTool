/* 对拍可信度自检：证明"绿"不是空转。
 *
 * 三件事：
 *   1. 统计有多少组合真的产出了非空集合（全是 null 的话，对拍等于什么都没比）。
 *   2. 打印几个代表区域的真实数字，供人工与 BASELINE.md 对账。
 *   3. 变异测试：故意把新实现的一处改坏，确认对拍会红 —— 否则"测试永远绿"本身就是风险。
 */

import { loadLegacy, loadFixtures, SLUGCATS } from './legacy.mjs'
import { regionRoomSets } from '../../src/domain/completion.js'
import { regionGraph, reachClosure } from '../../src/domain/reach.js'

const fixtures = loadFixtures()
const legacy = loadLegacy({ strict: true })
const ctx = { strict: true, excludedMap: () => ({}) }

const codes = Object.keys(fixtures).sort()
let nonNull = 0, nulls = 0, withVariant = 0, withCond = 0, withStruct = 0, withLinks = 0
let totalRooms = 0, totalDenom = 0

for (const code of codes) {
  for (const cat of SLUGCATS) {
    const sets = regionRoomSets(fixtures[code], cat, ctx)
    if (!sets) { nulls++; continue }
    nonNull++
    totalRooms += sets.total
    totalDenom += sets.denom
    if (sets.variant) withVariant++
    if (sets.conditionalDropped) withCond++
    if (sets.structuralDropped) withStruct++
    if (sets.conditionalLinkRewrites) withLinks++
  }
}

console.log('=== 覆盖面 ===')
console.log('区域数            ', codes.length)
console.log('区域×角色组合      ', codes.length * SLUGCATS.length)
console.log('产出非空集合       ', nonNull)
console.log('产出 null         ', nulls, '（无 layers 的区域，两侧都应为 null）')
console.log('走变体路径         ', withVariant)
console.log('有条件房间被剔     ', withCond)
console.log('有结构性孤岛       ', withStruct)
console.log('有条件改写生效     ', withLinks)
console.log('房间数累计         ', totalRooms, ' 分母累计', totalDenom,
  ' 差值(结构性孤岛)', totalRooms - totalDenom)

console.log('\n=== 抽样对账（应与界面/基线一致）===')
for (const code of ['GW', 'CC', 'SI', 'SU', 'SB', 'SH', 'SL', 'UW', 'PV', 'RF', 'LC', 'HR']) {
  if (!fixtures[code]) { console.log(code, '不在 fixture 里'); continue }
  for (const cat of ['White', 'Spear', 'Saint', 'Artificer']) {
    const sets = regionRoomSets(fixtures[code], cat, ctx)
    if (!sets) { console.log(`${code}/${cat}  null`); continue }
    const g = regionGraph(sets)
    const reach = reachClosure(g, Object.keys(sets.names).slice(0, 5), null, code)
    console.log(
      `${code.padEnd(4)} ${cat.padEnd(10)} total=${String(sets.total).padStart(4)}` +
      ` denom=${String(sets.denom).padStart(4)} struct=${String(sets.structuralDropped).padStart(3)}` +
      ` edges=${String(g.stats.edges).padStart(4)} 孤立=${String(g.stats.isolated).padStart(3)}` +
      ` 可达=${String(reach.reachable).padStart(4)} 不可达=${String(reach.unreachable).padStart(3)}` +
      (sets.variant ? ` 变体=${sets.variant}` : '')
    )
  }
}

/* ---- 变异测试：把实现改坏，确认对拍会红 ---- */
console.log('\n=== 变异测试（预期全部报"有差异"）===')

function mutated(check) {
  const code = 'GW', cat = 'White'
  const rd = fixtures[code]
  const a = JSON.parse(JSON.stringify(regionRoomSets(rd, cat, ctx)))
  const b = JSON.parse(JSON.stringify(legacy.regionRoomSets(rd, cat)))
  check(a)
  return JSON.stringify(a) !== JSON.stringify(b)
}

const mutations = [
  ['denom 少算一间', (s) => { s.denom -= 1 }],
  ['total 改成 denom（历史 bug）', (s) => { s.total = s.denom }],
  ['删一条边（改坏 nbr）', (s) => {
    const k = Object.keys(s.nbr || {})[0]
    if (k && s.nbr[k].length) s.nbr[k].pop()
  }],
  ['少标一个结构性孤岛', (s) => {
    if (s.structuralRooms && s.structuralRooms.length) {
      const k = s.structuralRooms.pop()
      delete s.structural[k]
      s.structuralDropped = s.structuralRooms.length
    }
  }],
  ['层名顺序颠倒', (s) => { s.layerNames = (s.layerNames || []).slice().reverse() }]
]

let caught = 0
for (const [name, fn] of mutations) {
  const hit = mutated(fn)
  console.log(`  ${hit ? '捕获' : '未捕获 ← 有问题'}  ${name}`)
  if (hit) caught++
}
console.log(`\n变异捕获 ${caught}/${mutations.length}`)
if (caught !== mutations.length) {
  console.log('有变异未被捕获 —— 对拍对该类差异不敏感，必须补强')
  process.exitCode = 1
}
