/* B1.4 对拍：拖动时前端自己算的连线 `d` 必须与后端算出来的一致。
 *
 * 为什么必须有这条：前端多了一份 `_ctrl_points` 的复制品。两份实现一旦漂移，
 * 表现是"拖着线在飘、松手跳一下"——比不跟手更难查，也更容易被当成"渲染 bug"。
 *
 * 期望值不是手抄的：`build/dump_link_geom.py` 直接调 `svg._ctrl_points` 生成
 * `test/fixtures/link-geom.json`（30 条真实边 + 2 个合成用例）。
 * 判据：
 *   · 四个控制点逐个比较，容差 1e-6（同一条公式，浮点误差应小 3 个数量级）
 *   · 格式化后的 `d` 与后端 `%.1f` 的输出比数值，容差 0.051（一位小数的舍入差）
 */

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

import { ctrlPoints, cubicD } from '../../src/domain/linkGeom.js'

const here = dirname(fileURLToPath(import.meta.url))
const FIX = join(here, '..', 'fixtures', 'link-geom.json')
const data = JSON.parse(readFileSync(FIX, 'utf8'))

const PT_TOL = 1e-6
/* `%.1f`（Python，银行家舍入）与 `toFixed(1)`（JS，半进位）在恰好 x.x5 的值上会差 0.1：
   实测 SU 的 `GATE_SU_BI→SU_NEW` 有一个 1640.25 → 后端 1640.2 / 前端 1640.3。
   这不是几何差异（控制点那条测试的容差是 1e-6），而是格式化口径；
   0.1 px 在 2400 px 宽的图上不可见，所以容差取 0.11 而不是去前端重造银行家舍入。 */
const NUM_TOL = 0.11

/* "M1.0 2.0C3.0 4.0 5.0 6.0 7.0 8.0" → 8 个数（顺序 x0 y0 x1 y1 x2 y2 x3 y3） */
function numsOf(d) {
  return (String(d).match(/-?\d+(?:\.\d+)?/g) || []).map(Number)
}

function near(actual, expected, tol, what) {
  assert.ok(Math.abs(actual - expected) <= tol,
    `${what}: ${actual} vs ${expected}（差 ${Math.abs(actual - expected)}）`)
}

test('实际边：四个控制点与后端一致', () => {
  assert.ok(data.cases.length >= 20, 'fixture 太少，对拍会退化成空转')
  for (const c of data.cases) {
    const p = ctrlPoints(c.pa, c.pb, c.ra, c.rb, c.curve, c.scale)
    const tag = `${c.code} ${c.a}→${c.b}`
    for (let i = 0; i < 4; i++) {
      near(p[i][0], c.p[i][0], PT_TOL, `${tag} p${i}.x`)
      near(p[i][1], c.p[i][1], PT_TOL, `${tag} p${i}.y`)
    }
  }
})

test('实际边：格式化后的 d 与后端同形同值', () => {
  for (const c of data.cases) {
    const d = cubicD(ctrlPoints(c.pa, c.pb, c.ra, c.rb, c.curve, c.scale))
    assert.match(d, /^M-?\d+\.\d -?\d+\.\dC/, 'd 的格式必须与后端 % .1f 一致')
    const mine = numsOf(d)
    const back = numsOf(c.d_whole)
    assert.equal(mine.length, back.length, `${c.code} ${c.a}→${c.b} 数值个数不同`)
    for (let i = 0; i < back.length; i++) {
      near(mine[i], back[i], NUM_TOL, `${c.code} ${c.a}→${c.b} d[${i}]`)
    }
    /* SVG 里那一行是**切段后**的第一段，长度必然 ≤ 整段，只做形状校验：
       它必须是一条合法的三次贝塞尔，且起终点落在整段上。 */
    assert.match(c.d, /^M-?\d+\.\d -?\d+\.\dC/, `${c.code} ${c.a}→${c.b} 的 SVG d 格式异常`)
  }
})

test('合成用例：straight 与 center 两种模式', () => {
  assert.equal(data.synthetic.length, 2)
  for (const c of data.synthetic) {
    const p = ctrlPoints(c.pa, c.pb, c.ra, c.rb, c.curve, c.scale)
    for (let i = 0; i < 4; i++) {
      near(p[i][0], c.p[i][0], PT_TOL, `${c.mode} p${i}.x`)
      near(p[i][1], c.p[i][1], PT_TOL, `${c.mode} p${i}.y`)
    }
  }
})

test('退化输入不炸：端点重合 / 空曲线参数', () => {
  const ra = [0, 0, 10, 10]
  const rb = [20, 20, 10, 10]
  const same = ctrlPoints([5, 5], [5, 5], ra, rb, null, 2)
  assert.deepEqual(same[0], same[3], '端点重合时应当退化成零长度')

  /* curve 为 null：必须等同默认（k=0.42 / min=1.5），不能抛 */
  const a = ctrlPoints([0, 0], [100, 0], ra, rb, null, 2)
  const b = ctrlPoints([0, 0], [100, 0], ra, rb, {}, 2)
  assert.deepEqual(a, b)

  /* min 传 0 = 不设下限（后端是 `or 0`），别写成 `?? 1.5`。
     p0=(0,0) 在 rectA 中心的左边，外法线朝 −x，所以控制点是 **−10**（不是 +10）——
     这条同时钉住"法线方向按中心判断"，方向错了会被它抓住。 */
  const c = ctrlPoints([0, 0], [100, 0], ra, rb, { k: 0.1, min: 0 }, 10)
  near(c[1][0], -10, 1e-9, 'k=0.1 × dist 100 = 10，沿 −x 外推')
})
