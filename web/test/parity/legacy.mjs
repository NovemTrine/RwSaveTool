/* 从 ui/rw_gui.html 原样抽出「完成度 + 可达性」整段，在 Node 里当对照组。
 *
 * 为什么抽整段而不是逐个函数：那一千二百行里函数之间的调用关系很密
 * （usableLayers → findVariantInLayer → variantCandidates → canonSlugcat …），
 * 逐个搬容易漏；整段搬 + 补两个外部符号（state、roomExcludedMap）最不容易出错。
 *
 * 抽出的段落只依赖两个外部符号：
 *   state.roomStrict      严格口径开关
 *   roomExcludedMap()     手工排除表（RPC 来的）
 * 其余全是段内自洽的常量与函数。
 */

import { readFileSync, existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
export const REPO_ROOT = resolve(here, '..', '..', '..')
export const LEGACY_UI = join(REPO_ROOT, 'ui', 'rw_gui.html')

/* 抽取区间用「文本锚点」而不是行号：行号会随旧文件的小改动漂移，
   锚点只依赖两个函数名，稳定得多。 */
const START_ANCHOR = '/* 一个区域可能有多个来源（Original / Downpour / Watcher / 各模组），'
const END_ANCHOR = '  /* 为每个角色 / 区域计算完成度 */'

export function legacyAvailable() {
  return existsSync(LEGACY_UI)
}

/* 返回 { regionRoomSets, regionGraph, reachClosure, ... }，语义与旧界面完全一致。
 * opts.strict  → state.roomStrict
 * opts.excluded → roomExcludedMap 的返回值（默认空表） */
export function loadLegacy(opts = {}) {
  if (!legacyAvailable()) {
    throw new Error('旧界面不存在，无法对拍：' + LEGACY_UI)
  }
  const html = readFileSync(LEGACY_UI, 'utf8')
  const start = html.indexOf(START_ANCHOR)
  const end = html.indexOf(END_ANCHOR)
  if (start < 0 || end < 0 || end <= start) {
    throw new Error('在旧界面里找不到抽取锚点，旧文件可能被改动过')
  }
  const segment = html.slice(start, end)

  const state = { roomStrict: opts.strict !== false }
  const excluded = opts.excluded || {}
  const roomExcludedMap = () => excluded

  /* 用 new Function 构造：段内有 var 声明与函数声明，包一层函数作用域即可。
     注意不能加 'use strict' 之外的包装变化 —— 这段代码假设非严格模式下的
     var 提升行为，包一层普通函数（非 strict）最接近原环境。 */
  const factory = new Function('state', 'roomExcludedMap', [
    segment,
    'return {',
    '  regionRoomSets: regionRoomSets,',
    '  regionGraph: regionGraph,',
    '  reachClosure: reachClosure,',
    '  structuralIslands: structuralIslands,',
    '  usableLayers: usableLayers,',
    '  variantRoomSets: variantRoomSets,',
    '  applyConditional: applyConditional,',
    '  conditionalIndex: conditionalIndex,',
    '  roomOwners: roomOwners,',
    '  canonSlugcat: canonSlugcat,',
    '  mySlugcatNames: mySlugcatNames,',
    '  gatePeers: gatePeers',
    '};'
  ].join('\n'))

  return factory(state, roomExcludedMap)
}

/* 读 fixture。没导出过就给出可操作的提示，而不是抛一个看不懂的 ENOENT。 */
export function loadFixtures() {
  const path = join(here, '..', 'fixtures', '.cache', 'regions.json')
  if (!existsSync(path)) {
    throw new Error(
      '缺少 fixture。先运行：\n' +
      '  python web/test/fixtures/dump.py\n' +
      '（该脚本会走 region_store.get_region 导出运行时字段 enabled/mapOnly，' +
      '直接读 region_data/*.json 会对拍出假差异）'
    )
  }
  return JSON.parse(readFileSync(path, 'utf8'))
}

/* 参与对拍的角色：覆盖别名（White→survivor）、变体（Saint/Artificer/Spear）、
   宽松未知（Void）与空值 —— 每一条都对应一条真实分支。 */
export const SLUGCATS = [
  'White', 'Yellow', 'Red', 'Gourmand', 'Artificer', 'Rivulet',
  'Spear', 'Saint', 'Inv', 'Watcher', 'Void', ''
]

/* ---------------- 名称层（trNorm / trParseTable / trMatch …） ---------------- */

const NAME_START = '  function trNorm(s){'
const NAME_END = '  function trTabsHTML(withSearch){'

/* 抽出「批量翻译：解析 / 匹配」整段。
 * 这段依赖六个外部符号，全部由调用方注入：
 *   REGION_MAP / CREATURE_ZH / BASE_ZH / CREATURE_SCORE / TR_KINDS / state / TR
 * （TR_KINDS 在旧文件里定义在这段之前，不在抽取范围内） */
export function loadLegacyNames(deps = {}) {
  if (!legacyAvailable()) throw new Error('旧界面不存在，无法对拍：' + LEGACY_UI)
  const html = readFileSync(LEGACY_UI, 'utf8')
  const start = html.indexOf(NAME_START)
  const end = html.indexOf(NAME_END)
  if (start < 0 || end <= start) {
    throw new Error('在旧界面里找不到名称层抽取锚点')
  }
  const segment = html.slice(start, end)

  const factory = new Function(
    'REGION_MAP', 'CREATURE_ZH', 'BASE_ZH', 'CREATURE_SCORE', 'TR_KINDS', 'state', 'TR', 'scoreEntry',
    [
      segment,
      'return {',
      '  trNorm: trNorm, trCodes: trCodes, trBuildCtx: trBuildCtx, trMatch: trMatch,',
      '  trParseTable: trParseTable, trBulkPreview: trBulkPreview,',
      '  trBulkPayload: trBulkPayload, trKindLabel: trKindLabel',
      '};'
    ].join('\n')
  )
  /* scoreEntry 在旧文件里定义在这段之前（2039 行），不在抽取范围内：
     它的实现只有一行，按原样复制过来，保证 trCodes/trBuildCtx 的
     「生物英文名也进索引」这条分支能跑到。 */
  const table = deps.CREATURE_SCORE || { scores: {} }
  const scoreEntry = (key) => (table.scores || {})[String(key)] || null

  return factory(
    deps.REGION_MAP, deps.CREATURE_ZH, deps.BASE_ZH,
    deps.CREATURE_SCORE, deps.TR_KINDS, deps.state || { regions: {} }, deps.TR || {},
    scoreEntry
  )
}
