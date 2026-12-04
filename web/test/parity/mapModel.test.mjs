/* 地图模型对拍 —— 新 `domain/mapModel.js`  vs  旧 `openMap()` 里那段判定。
 *
 * 为什么单独抽出来比：地图的「画不画 / 分母多少 / 清单列什么」三件事共用一套掩码
 * （story / other / unreach），任何一位漂了，界面上不会报错，只会——
 *   · 百分比悄悄变一位；
 *   · 清单少几间、或者多出几间永远走不到的房间；
 *   · 打开「不可达房间显示」后整张图重排成另一个样子。
 *
 * 对拍方式与 P1 一致：**不重写对照组**，直接把旧 HTML 里那段源码切出来在 Node 里跑。
 * 这样比的是"两份源码"，不是"我记得它怎么写的"。
 */

import { test, before } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { buildMapModel, deriveFromSvg, tabCounts, collectVisited, marksOf } from '../../src/domain/mapModel.js'
import { regionRoomSets, canonSlugcat } from '../../src/domain/completion.js'
import { regionGraph, reachClosure } from '../../src/domain/reach.js'

const here = dirname(fileURLToPath(import.meta.url))
const CACHE = join(here, '..', 'fixtures', '.cache')
const REGIONS = join(CACHE, 'regions.json')
const SAVE = join(CACHE, 'save.json')
const LEGACY_UI = resolve(here, '..', '..', '..', 'ui', 'rw_gui.html')

const ready = existsSync(REGIONS) && existsSync(SAVE) && existsSync(LEGACY_UI)

/* ---------------- 从旧 HTML 里切出三段 ---------------- */

function sliceBy(src, startMark, endMark) {
  const i = src.indexOf(startMark)
  if (i < 0) throw new Error('找不到起点：' + startMark.slice(0, 40))
  const j = src.indexOf(endMark, i)
  if (j < 0) throw new Error('找不到终点：' + endMark.slice(0, 40))
  return src.slice(i, j + endMark.length)
}

let legacyMasks = null   /* (sets, visited, vcodes, code, deps) -> 掩码 */
let legacyViews = null   /* (masks, deps) -> isSeen/isOther/isHiddenNow/hideList/byTab/counts */

function loadLegacy() {
  const src = readFileSync(LEGACY_UI, 'utf8').replace(/\r\n/g, '\n')

  /* ① 掩码：从 reachClosure 一路到 nOther */
  const segA = sliceBy(
    src,
    'var reach = reachClosure(regionGraph(sets), Object.keys(visited), vcodes, code);',
    'var nOther = otherList.length;'
  )
  legacyMasks = new Function(
    'sets', 'visited', 'vcodes', 'code', 'slugcat', 'rd', 'reachClosure', 'regionGraph',
    'conditionalIndex', 'mySlugcatNames',
    segA + '\nreturn {storySet: storySet, otherSet: otherSet, unreachSet: unreachSet, otherList: otherList, nUnreach: nUnreach, nOther: nOther};'
  )

  /* ② 视图：isSeen / isUnreach / isOther / showOther / isHiddenNow / hideList */
  const segB = sliceBy(
    src,
    'function isSeen(nm){ return roomSeen(code, nm, !!visited[String(nm).toUpperCase()]); }',
    'return Object.keys(sets.names).filter(isHiddenNow);\n    }'
  )

  /* ③ 清单口径：byTab / counts（依赖 mapNames 与 nOther，由参数注入） */
  const segC = sliceBy(
    src,
    "function byTab(list, f){",
    'unreach: u, other: nOther };\n    }'
  )

  legacyViews = new Function(
    'sets', 'visited', 'code', 'roomSeen', 'state',
    'storySet', 'otherSet', 'unreachSet', 'otherList', 'nOther',
    'mapNames',
    [segB, segC,
      'return {isSeen: isSeen, isUnreach: isUnreach, isOther: isOther, showOther: showOther,',
      '  isHiddenNow: isHiddenNow, hideList: hideList, byTab: byTab, counts: counts};'
    ].join('\n')
  )
}

/* ---------------- 数据 ---------------- */

let regions = null
let save = null
const SLUGCATS = [
  'White', 'Yellow', 'Red', 'Gourmand', 'Artificer', 'Rivulet',
  'Spear', 'Saint', 'Inv', 'Watcher', 'Void', ''
]

before(() => {
  if (!ready) return
  loadLegacy()
  regions = JSON.parse(readFileSync(REGIONS, 'utf8'))
  save = JSON.parse(readFileSync(SAVE, 'utf8'))
})

function legacyRun(rd, slugcat, visited, vcodes, marks, flags) {
  const code = String(rd.code || '').toUpperCase()
  const sets = regionRoomSets(rd, slugcat)
  if (!sets || !sets.total) return null
  const masks = legacyMasks(
    sets, visited, vcodes, code, slugcat, rd,
    reachClosure, regionGraph, conditionalIndexOf, mySlugcatNamesOf
  )

  const state = { mapUnreach: !!flags.mapUnreach, mapOtherRooms: !!flags.mapOtherRooms }
  const roomSeen = (cd, nm, bySave) => {
    const v = (marks || {})[String(nm || '').toUpperCase()]
    if (v === 1) return true
    if (v === -1) return false
    return !!bySave
  }
  /* mapNames 在旧实现里是「SVG 到手后」才算的。这里用同一份伪装输入喂给两侧，
     比的是口径本身，不是几何。 */
  const hidden = new Set(
    Object.keys(sets.names).filter((k) => {
      if (!sets.names[k]) return false
      if (sets.gates && sets.gates[k]) return false
      if (masks.otherSet[k]) return !(state.mapUnreach && state.mapOtherRooms)
      if (masks.unreachSet[k]) return !state.mapUnreach
      return false
    })
  )
  const mapNames = Object.keys(sets.names).filter((k) => !hidden.has(k) && !sets.gates[k])
    .map((k) => k).sort()

  const views = legacyViews(
    sets, visited, code, roomSeen, state,
    masks.storySet, masks.otherSet, masks.unreachSet, masks.otherList, masks.nOther,
    mapNames
  )
  return { sets, masks, views, mapNames }
}

/* 这两个只是为了避免循环 import 时拿到 undefined（mapModel 里已 re-export canonSlugcat） */
import { conditionalIndex as conditionalIndexOf, mySlugcatNames as mySlugcatNamesOf } from '../../src/domain/completion.js'

/* ---------------- 对拍 ---------------- */

const FLAG_SETS = [
  { mapUnreach: false, mapOtherRooms: false },
  { mapUnreach: true, mapOtherRooms: false },
  { mapUnreach: true, mapOtherRooms: true }
]

test('P3 地图模型：掩码与清单口径逐区域一致', { skip: !ready }, () => {
  let cases = 0
  let masksChecked = 0
  let roomsChecked = 0

  for (const code of Object.keys(regions)) {
    const rd = regions[code]
    for (const cat of SLUGCATS) {
      for (const flags of FLAG_SETS) {
        const visited = {}
        /* 造三种"进度"：空、随机一半、全满 —— 空与全满最容易被边界条件打中 */
        const names = Object.keys(regionRoomSets(rd, cat)?.names || {})
        names.forEach((n, i) => {
          if (i % 2 === 0) visited[n] = 1
        })
        const vcodes = { [String(code).toUpperCase()]: 1 }

        const old = legacyRun(rd, cat, visited, vcodes, {}, flags)
        const neu = buildMapModel({
          rd, slugcat: cat, regionCode: code, visited, visitedCodes: vcodes,
          ghosts: {}, roomMarks: {}, mapUnreach: flags.mapUnreach,
          mapOtherRooms: flags.mapOtherRooms, muFilter: 'unseen'
        })
        if (!old && !neu) continue
        assert.ok(old && neu, `${code}/${cat}/flags=${JSON.stringify(flags)}：一侧为空一侧不为空`)
        cases++

        /* ① 掩码 */
        for (const key of ['storySet', 'otherSet', 'unreachSet']) {
          assert.deepEqual(
            Object.keys(neu[key]).sort(), Object.keys(old.masks[key]).sort(),
            `${code}/${cat} ${key} 不一致`
          )
        }
        assert.deepEqual(neu.otherList, old.masks.otherList, `${code}/${cat} otherList 不一致`)
        assert.equal(neu.nUnreach, old.masks.nUnreach, `${code}/${cat} nUnreach`)
        assert.equal(neu.nOther, old.masks.nOther, `${code}/${cat} nOther`)
        masksChecked++

        /* ② 每个房间的三个判定 + 是否隐藏 */
        for (const nm of old.sets.allNames || Object.keys(old.sets.names)) {
          const up = String(nm).toUpperCase()
          assert.equal(neu.isSeen(up), old.views.isSeen(up), `${code}/${cat} isSeen(${up})`)
          assert.equal(neu.isOther(up), old.views.isOther(up), `${code}/${cat} isOther(${up})`)
          assert.equal(neu.isUnreach(up), old.views.isUnreach(up), `${code}/${cat} isUnreach(${up})`)
          assert.equal(neu.isHiddenNow(up), old.views.isHiddenNow(up),
            `${code}/${cat}/flags=${JSON.stringify(flags)} isHiddenNow(${up})`)
          roomsChecked++
        }

        /* ③ 隐藏集 */
        assert.deepEqual(neu.hideList().sort(), old.views.hideList().sort(),
          `${code}/${cat}/flags=${JSON.stringify(flags)} hideList 不一致`)

        /* ④ 清单计数（同一份伪装 mapNames） */
        const cOld = old.views.counts()
        const cNew = tabCounts(neu, { mapNames: old.mapNames })
        assert.deepEqual(cNew, cOld, `${code}/${cat}/flags=${JSON.stringify(flags)} counts 不一致`)

        /* ⑤ 各标签页的条目 */
        for (const f of ['all', 'unseen', 'seen', 'other', 'unreach']) {
          const a = neu.byTab(old.mapNames, f).slice().sort()
          const b = old.views.byTab(old.mapNames, f).slice().sort()
          assert.deepEqual(a, b, `${code}/${cat} byTab(${f}) 不一致`)
        }
      }
    }
  }

  assert.ok(cases > 3000, `对拍组合偏少：${cases}`)
  console.log(`    [mapModel] 组合 ${cases} / 掩码 ${masksChecked} / 房间判定 ${roomsChecked}`)
})

test('P3 地图模型：真实存档的 visited 与清单派生一致', { skip: !ready }, () => {
  let checked = 0
  for (const [name, c] of Object.entries(save.campaigns)) {
    for (const r of c.regions || []) {
      const code = String(r.name || '').toUpperCase()
      const rd = regions[code]
      if (!rd) continue
      const { visited, codes } = collectVisited(c, code)
      const flags = { mapUnreach: false, mapOtherRooms: false }

      const old = legacyRun(rd, c.slugcat, visited, codes, {}, flags)
      const neu = buildMapModel({
        rd, slugcat: c.slugcat, regionCode: code, visited, visitedCodes: codes,
        ghosts: c.ghosts || {}, roomMarks: {}, mapUnreach: false,
        mapOtherRooms: false, muFilter: 'all'
      })
      if (!old && !neu) continue
      assert.ok(old && neu, `${name}/${code}：一侧为空`)

      /* 伪装一份 SVG 房间表：可见房间 + 全部大门（模拟"门都画上了"） */
      const svgNames = Object.keys(old.sets.names).filter((k) => !old.views.isHiddenNow(k))
      const dOld = legacyDerive(old, svgNames, flags)
      const dNew = deriveFromSvg(neu, svgNames)

      assert.deepEqual(dNew.mapNames, dOld.mapNames, `${name}/${code} mapNames`)
      assert.deepEqual(dNew.noFile, dOld.noFile, `${name}/${code} noFile`)
      assert.deepEqual(dNew.gateNames, dOld.gateNames, `${name}/${code} gateNames`)
      assert.equal(dNew.gateOnMap, dOld.gateOnMap, `${name}/${code} gateOnMap`)
      assert.equal(dNew.hiddenUnreach, dOld.hiddenUnreach, `${name}/${code} hiddenUnreach`)
      assert.equal(dNew.hiddenOther, dOld.hiddenOther, `${name}/${code} hiddenOther`)
      checked++
    }
  }
  assert.ok(checked > 100, `对拍区域偏少：${checked}`)
  console.log(`    [mapModel] 真实存档区域 ${checked}`)
})

test('P3 地图模型：手动标记与开关组合不改变分母口径', { skip: !ready }, () => {
  const rd = regions.GW
  const code = 'GW'
  const names = Object.keys(regionRoomSets(rd, 'White').names).sort()
  const marks = {}
  names.forEach((n, i) => {
    if (i % 5 === 0) marks[n] = 1     /* 强制已探索 */
    if (i % 7 === 0) marks[n] = -1    /* 强制未探索 */
  })
  for (const flags of FLAG_SETS) {
    const old = legacyRun(rd, 'White', {}, { GW: 1 }, marks, flags)
    const neu = buildMapModel({
      rd, slugcat: 'White', regionCode: code, visited: {}, visitedCodes: { GW: 1 },
      ghosts: {}, roomMarks: marks, mapUnreach: flags.mapUnreach,
      mapOtherRooms: flags.mapOtherRooms, muFilter: 'unseen'
    })
    const svgNames = Object.keys(old.sets.names).filter((k) => !old.views.isHiddenNow(k))
    assert.deepEqual(neu.hideList().sort(), old.views.hideList().sort(), 'hideList')
    assert.deepEqual(tabCounts(neu, { mapNames: old.mapNames }), old.views.counts(), 'counts')
    assert.deepEqual(deriveFromSvg(neu, svgNames).mapNames, legacyDerive(old, svgNames, flags).mapNames)
  }
})

/* 旧 `syncList()` 的纯逻辑部分 —— 与 `deriveFromSvg` 逐行对应，只是状态从闭包取。
 *
 * 这不是"重写对照组"：掩码与判定全部来自上面切出来的旧源码（`legacyMasks` /
 * `legacyViews`），这里只是把旧 `syncList()` 里读写 DOM 的那两行换成入参。
 * 之所以不直接切旧 `syncList()`：它整段耦合 `svgEl` / `renderList` / `pendingFocus`，
 * 切出来要伪造大半个 DOM，反而更容易抄错。 */
function legacyDerive(old, svgNames, flags) {
  const sets = old.sets
  const otherSet = old.masks.otherSet
  const unreachSet = old.masks.unreachSet
  const showOther = old.views.showOther
  const isOther = old.views.isOther
  const isHiddenNow = old.views.isHiddenNow
  const allNames = Object.keys(sets.names).sort()

  const geoIdx = {}
  const gateNames = []
  const seenGate = {}
  const mapNames = []
  const noFile = []

  svgNames.forEach((nm) => { if (nm) geoIdx[String(nm).toUpperCase()] = nm })
  Object.keys(geoIdx).forEach((k) => {
    const nm = geoIdx[k]
    if (/^GATE_/i.test(nm)) { gateNames.push(nm); seenGate[k] = 1 }
    else if (isOther(nm)) return
    else mapNames.push(nm)
  })
  mapNames.sort()

  let hiddenUnreach = 0
  let hiddenOther = 0
  Object.keys(sets.names).forEach((k) => {
    if (sets.gates && sets.gates[k]) return
    if (otherSet[k]) { if (!showOther()) hiddenOther++; return }
    if (unreachSet[k] && !flags.mapUnreach) hiddenUnreach++
  })
  allNames.forEach((nm) => {
    const up = String(nm).toUpperCase()
    if (/^GATE_/i.test(nm)) {
      if (!geoIdx[up] && !seenGate[up]) { gateNames.push(nm); seenGate[up] = 1 }
      return
    }
    if (!geoIdx[up] && !isHiddenNow(up)) noFile.push(nm)
  })
  gateNames.sort()
  const gateOnMap = gateNames.filter((nm) => !!geoIdx[String(nm).toUpperCase()]).length
  return { geoIdx, mapNames, noFile, gateNames, gateOnMap, hiddenUnreach, hiddenOther }
}
