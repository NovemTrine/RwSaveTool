/* 在 Node 里跑真实解析器，得到**完整** result（全部战役、全部区域）。
 *
 * 为什么不用界面导出：`__rwTest.campaign(name)` 内部是
 * `campaigns.filter(c => c.slugcat === name)[0]` —— 同一角色有多个战役时只返回第一个，
 * 导出的 11 个战役合计只有 171 个区域，而旧 summary 的 regionsTotal 是 232。
 * 拿子集去对全集算出来的汇总，只会得到一个假失败。
 *
 * 为什么能在 Node 里跑：存档不是二进制 —— 前端用的是
 * `FileReader.readAsText(file, 'utf-8')`，解析器吃的就是 UTF-8 字符串。
 * 所以 fs.readFileSync(path, 'utf8') 与浏览器里拿到的是同一个输入。
 *
 * 用法：node web/test/fixtures/dump-result.mjs
 * 产物：web/test/fixtures/.cache/result.json
 */

import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const REPO = resolve(here, '..', '..', '..')
const UI = join(REPO, 'ui', 'rw_gui.html')
const CACHE = join(here, '.cache')

function readSavePath() {
  const cfgPath = join(REPO, 'config.json')
  if (existsSync(cfgPath)) {
    const cfg = JSON.parse(readFileSync(cfgPath, 'utf8'))
    if (cfg.lastSavePath && existsSync(cfg.lastSavePath)) return cfg.lastSavePath
  }
  const home = process.env.USERPROFILE || process.env.HOME || ''
  const guess = join(home, 'AppData', 'LocalLow', 'Videocult', 'Rain World', 'sav')
  if (existsSync(guess)) return guess
  throw new Error('找不到存档路径。请在 config.json 里设置 lastSavePath，或用 --path 指定。')
}

function extractParser() {
  const html = readFileSync(UI, 'utf8')
  // 旧界面是 CRLF，锚点里不能写死 \n
  const m = html.match(/<script id="parser-source"[^>]*>([\s\S]*?)<\/script>/)
  if (!m) throw new Error('在 ui/rw_gui.html 里找不到 #parser-source')
  return m[1]
}

const args = process.argv.slice(2)
const pathArg = args.indexOf('--path')
const savePath = pathArg >= 0 ? args[pathArg + 1] : readSavePath()

const src = extractParser()
const parseSave = new Function(src + '\nreturn parseSave;')()

const raw = readFileSync(savePath, 'utf8')
console.log(`存档 ${savePath}（${(raw.length / 1024 / 1024).toFixed(1)} M 字符）`)

const t0 = Date.now()
const result = parseSave(raw, () => {})
console.log(`解析完成 ${Date.now() - t0} ms，战役 ${result.campaigns.length} 个`)

/* 裁剪：只留 domain 层会读的字段，并去掉可能的函数/引用，保证可 JSON 化。 */
const campaigns = result.campaigns.map((c) => ({
  slugcat: c.slugcat,
  kills: c.kills || {},
  totalFood: c.totalFood,
  survives: c.survives,
  deaths: c.deaths,
  quits: c.quits,
  totalTime: c.totalTime,
  deathTime: c.deathTime,
  karma: c.karma,
  karmaCap: c.karmaCap,
  regions: (c.regions || []).map((r) => ({ name: r.name, roomList: r.roomList || [] }))
}))

const roomsTotal = campaigns.reduce((n, c) => n + c.regions.length, 0)
const out = {
  source: savePath,
  parsedAt: new Date().toISOString(),
  stats: { campaigns: campaigns.length, regionsTotal: roomsTotal },
  campaigns
}

mkdirSync(CACHE, { recursive: true })
const dest = join(CACHE, 'result.json')
writeFileSync(dest, JSON.stringify(out), 'utf8')
console.log(`已写出 ${dest}（${(readFileSync(dest).length / 1024).toFixed(0)} KB）`)
console.log(`区域合计 ${roomsTotal}（旧 summary 的 regionsTotal 应与此相等）`)
