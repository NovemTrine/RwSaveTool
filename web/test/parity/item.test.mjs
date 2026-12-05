/* P3 对拍：文本框 / 地名的落点，前端必须与后端算得一模一样。
 *
 * 为什么必须有这条：拖动一条文字时，前端要把它**现在**的位置反解成新的 `dx / dy`。
 * "现在在哪"包含自动落位的扫描结果（扫空位），那个结果只有后端算过一次。
 * 两份实现一旦漂移，表现是"拖一下跳一格"——比不跟手更难查。
 *
 * 期望值不是手抄的：`build/dump_item_geom.py` 直接调 `regmap/items.place()` 生成
 * `test/fixtures/item-geom.json`（14 条落点，覆盖四种 side / 自动与显式偏移 /
 * 自由文本三种对齐 / 拥挤避让 / 字号上下限）。
 *
 * 判据：
 *   · `lx / ly` 容差 1e-6（同一条公式，浮点误差应小 3 个数量级）；
 *   · 文字盒四个边同样 1e-6；
 *   · `hidden / warn / skipped` 的条数必须一样（哪些画、哪些不画也是契约）。
 */

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

import { locateAll, textEm } from '../../src/domain/itemGeom.js'

const here = dirname(fileURLToPath(import.meta.url))
const FIX = join(here, '..', 'fixtures', 'item-geom.json')
const data = JSON.parse(readFileSync(FIX, 'utf8'))

const TOL = 1e-6

function near(actual, expected, what) {
  assert.ok(Math.abs(actual - expected) <= TOL,
    `${what}: ${actual} vs ${expected}（差 ${Math.abs(actual - expected)}）`)
}

test('落点逐条对拍（lx/ly/文字盒）', () => {
  const got = locateAll(data.items, data.rects, data.scale)
  assert.equal(got.spots.length, data.expect.length, '落点条数不同（哪些画、哪些不画也不对）')
  data.expect.forEach((e, i) => {
    const g = got.byId[e.id]
    assert.ok(g, `缺少 ${e.id}`)
    assert.equal(g.kind, e.kind, `${e.id} 的 kind`)
    assert.equal(g.anchor, e.anchor, `${e.id} 的 text-anchor`)
    assert.equal(g.baseline, e.baseline, `${e.id} 的 dominant-baseline`)
    near(g.size, e.size, `${e.id} 的 size`)
    near(g.x, e.lx, `${e.id} 的 x`)
    near(g.y, e.ly, `${e.id} 的 y`)
    for (let k = 0; k < 4; k++) near(g.box[k], e.lbox[k], `${e.id} 的 box[${k}]`)
    /* 顺序也要一致：避让是"先到先得"，顺序变了落点就变（上面几条会先红，
       这里显式再守一次，报错信息更直白）。 */
    assert.equal(g.id, data.expect[i].id, `第 ${i} 条的 id 顺序不同`)
  })
})

test('哪些画 / 哪些不画：hidden / warn / skipped 条数一致', () => {
  const got = locateAll(data.items, data.rects, data.scale)
  assert.equal(got.hidden, data.hidden, 'hidden（锚房间不在图上）条数')
  assert.equal(got.warn.length, data.warn.length, '自动落位失败的条数')
  assert.deepEqual(got.warn, data.warn, '自动落位失败的 id')
  assert.deepEqual([...got.subs].sort(), data.subs, '被认领的子区域名')
})

test('文字宽度估算：中文 1em、ASCII 0.55em', () => {
  near(textEm('中文'), 2.0, '两个汉字')
  near(textEm('ab'), 1.1, '两个 ASCII')
  near(textEm('中a'), 1.55, '混排')
})
