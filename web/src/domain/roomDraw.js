/* 房间卡的画布绘制 —— 旧界面 `drawRoom()` / `drawExitBadge()` / `portRects()` 的平移。
 *
 * 这一层**只碰 ctx 和传入的数据**，不读 store、不查 DOM：颜色从 `stage` 的 computed
 * style 读（旧实现也是这么做的 —— 底色由后端按子区域提取色写到 `.rm-stage` 的行内
 * 变量上，绘制代码不必知道它从哪来）。
 *
 * 绘制顺序是有理由的，别随手调：
 *   实心底色 → 矢量地形 → 可攀爬墙 → 特效（沙 / 水）→ 实机位图 → 高清裁块 → 网格
 *   → 管道点 → 管道口 → 十字 → 杆子 → 悬停徽章
 * 位图压在矢量层上是因为它不透明（自带天空填色）；十字与杆子压在位图上是因为
 * 「哪里能走」是交互层，被地形色盖住就失去了意义。
 */

import { portRects } from './roomModel.js'

function cvar(cs, name, fallback) {
  const v = (cs.getPropertyValue(name) || '').trim()
  return v || fallback
}

export function drawRoom(ctx, cfg) {
  const { data, runs, marks, view, show, stage } = cfg
  if (!ctx || !data || !runs) return
  const cs = window.getComputedStyle(stage)
  const air = cvar(cs, '--rm-air', '#0d1219')
  const solidC = cvar(cs, '--rm-solid', '#8ea4bd')
  const slopeC = cvar(cs, '--rm-slope', '#4f6580')
  const gridC = cvar(cs, '--rm-grid', 'rgba(255,255,255,.07)')
  const dpr = view.dpr || 1
  const s = view.scale

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  /* 房间外＝实心色：编辑器里背景与岩体是同一个灰，房间形状全靠"空气那块亮"反衬出来 */
  ctx.fillStyle = solidC
  ctx.fillRect(0, 0, view.cw, view.ch)

  /* 矢量地形先画：它很便宜（几百次 fillRect），而且在实机图淡入的那 120 ms 里
     它就是底色——先清空再淡入会闪一下实心色，看起来像房间跳了一下。 */
  ctx.setTransform(dpr * s, 0, 0, dpr * s, dpr * view.tx, dpr * view.ty)
  ctx.fillStyle = air
  runs.air.forEach((r) => ctx.fillRect(r.x, r.y, r.n, 1.02))
  if (runs.slope.length) {
    ctx.fillStyle = slopeC
    runs.slope.forEach((r) => ctx.fillRect(r.x, r.y, r.n, 1.02))
  }

  /* 可攀爬背景墙：只在"空的格子"上换底色（比空气暗一档，表示这面墙能爬）。
     解析层已经把实心格、以及被管道 / 十字占用的格子滤掉了。 */
  if (show.climb && marks && marks.climb.length) {
    ctx.fillStyle = cvar(cs, '--rm-climb', '#1e2a38')
    marks.climb.forEach((p) => ctx.fillRect(p[0], p[1], 1.02, 1.02))
  }

  /* 特效层（W4-fx）：水 / 酸 / 沙。坐标与地形同为「tile、y 向下」，直接按格填。 */
  const fx = data && data.fx
  if (fx) {
    /* 水色单一真源：`--rm-water`（房间卡自己的调色板）→ `--rg-water`（区域地图色卡）
       → 兜底 `#5089D9`。三处必须一致，否则同一间房两个视图颜色不同。 */
    const waterC = cvar(cs, '--rm-water', cvar(cs, '--rg-water', '#5089D9'))
    const acidC = cvar(cs, '--rm-acid', cvar(cs, '--rg-acid', '#8FC63D'))
    const sandC = cvar(cs, '--rm-sand', '#d8bf86')
    const fxH = fx.h || data.h

    /* 沙：沙面折线 + 两个底角 = 一块面。**铺满整个宽度**（沙把地面和岩壁一起埋住），
       所以不能只填空气格——那样岩石会从沙里透出来，跟地图那边不一致。 */
    if (fx.sand && fx.sand.length >= 2) {
      const ptd = fx.sand
      ctx.fillStyle = sandC
      ctx.globalAlpha = 0.92
      ctx.beginPath()
      ctx.moveTo(ptd[0][0], ptd[0][1])
      for (let qi = 1; qi < ptd.length; qi++) ctx.lineTo(ptd[qi][0], ptd[qi][1])
      ctx.lineTo(ptd[ptd.length - 1][0], fxH)
      ctx.lineTo(ptd[0][0], fxH)
      ctx.closePath()
      ctx.fill()
      ctx.globalAlpha = 1
    }

    /* 水：整幅水域（含涨落带）逐行铺在空气格上；洞（AirPocket / WaterCutoff）跳过。
       满水 0.62 / 涨落带 0.32 必须与 `core/regmap/svg.py` 的常量一致。 */
    if (fx.water) {
      const fw = fx.water
      const holes = fw.holes || []
      const paint = (r0, r1, alpha) => {
        ctx.fillStyle = fw.acid ? acidC : waterC
        ctx.globalAlpha = alpha
        runs.air.forEach((r) => {
          const y = r.y
          if (y + 0.5 < r0 || y + 0.5 > r1) return
          for (let x = r.x; x < r.x + r.n; x++) {
            let blocked = false
            for (let i = 0; i < holes.length; i++) {
              const hh = holes[i]
              if (x + 0.5 >= hh[0] && x + 0.5 <= hh[2] &&
                  y + 0.5 >= hh[1] && y + 0.5 <= hh[3]) {
                blocked = true
                break
              }
            }
            if (!blocked) ctx.fillRect(x, y, 1.02, 1.02)
          }
        })
        ctx.globalAlpha = 1
      }
      if (fw.band && fw.band[1] - fw.band[0] > 0.35) paint(fw.band[0], fw.band[1], 0.32)
      if (fw.full && fw.full[1] - fw.full[0] > 0.02) paint(fw.full[0], fw.full[1], 0.62)
    }
    /* 腐化（fx.corrupt）不画：V1.24 №10 已把配色项与渲染一起下线。 */
  }

  /* 实机图压在矢量层上：位图自带天空填色、是不透明的，盖住就完事。
     尺寸就是 w×h tile，在 tile 空间里正好铺满 0..w / 0..h，缩放平移自动跟随。
     插值开关反直觉：放大时必须关（像素美术一插值就糊），缩小时要开（否则满屏锯齿）。 */
  const live = (cfg.style === 'live' && cfg.live && cfg.live.ok && cfg.live.img) ? cfg.live : null
  if (live) {
    ctx.imageSmoothingEnabled = s < (live.px || 20)
    ctx.globalAlpha = cfg.liveFade == null ? 1 : cfg.liveFade
    ctx.drawImage(live.img, 0, 0, data.w, data.h)
    ctx.globalAlpha = 1
    ctx.imageSmoothingEnabled = true
  }
  /* 放大后的高密度裁块压在整图上：它只盖住自己那几格，其余地方仍是整图。 */
  const hi = cfg.hi
  if (live && hi && hi.img && (cfg.liveFade == null || cfg.liveFade >= 1)) {
    ctx.imageSmoothingEnabled = s < hi.px
    ctx.drawImage(hi.img, hi.tx, hi.ty, hi.tw, hi.th)
    ctx.imageSmoothingEnabled = true
  }

  /* 一格的边长 ≥ 9px 才画网格，否则会糊成一片灰。
     实机视图下不画：那层格线是给"量格子"用的，盖在渲染图上只会像一层脏网。 */
  if (s >= 9 && !live) {
    const w = data.w
    const h = data.h
    ctx.strokeStyle = gridC
    ctx.lineWidth = 1.2 / s
    ctx.beginPath()
    for (let x = 0; x <= w; x++) {
      ctx.moveTo(x, 0)
      ctx.lineTo(x, h)
    }
    for (let y = 0; y <= h; y++) {
      ctx.moveTo(0, y)
      ctx.lineTo(w, y)
    }
    ctx.stroke()
  }

  const pipeC = cvar(cs, '--rm-pipe', '#7d8896')

  /* 管道路线：每格一个方块，连续几格看起来就是虚线 */
  if (show.pipe && marks && marks.dots.length) {
    const DOT = 0.29
    ctx.fillStyle = pipeC
    marks.dots.forEach((p) => {
      ctx.fillRect(p[0] + (1 - DOT) / 2, p[1] + (1 - DOT) / 2, DOT, DOT)
    })
  }

  /* 管道口：T 形，横条贴「外缘」、竖条朝同段管道内部 */
  if (show.port && marks && marks.ports.length) {
    ctx.fillStyle = pipeC
    marks.ports.forEach((p) => {
      const rr = portRects(p[0], p[1], p[2], p[3])
      ctx.fillRect(rr[0][0], rr[0][1], rr[0][2], rr[0][3])
      ctx.fillRect(rr[1][0], rr[1][1], rr[1][2], rr[1][3])
    })
  }

  /* 十字：出口 / 巢穴 / 生物通道。同一个 path 只 fill 一次，重叠处不会叠出深色。
     悬停右栏某行时，出口这一类的其余十字压暗到 0.28，被悬停的那个不画
     （由屏幕空间的高亮环 + 数字接手）。 */
  if (marks && marks.marks.length) {
    const ARM = 0.9
    const TH = 0.32
    const markC = {
      exit: cvar(cs, '--rm-exit', '#3ae03a'),
      den: cvar(cs, '--rm-den', '#ee3b3b'),
      creature: cvar(cs, '--rm-creature', '#4d5cff')
    }
    const hover = cfg.hover
    const links = cfg.links || []
    const hot = (hover >= 0) ? links[hover] : null
    ;['exit', 'den', 'creature'].forEach((kind) => {
      if (!show[kind]) return
      let list = marks.marks.filter((m) => m[2] === kind)
      if (!list.length) return
      const dim = (kind === 'exit' && hot && hot.ok)
      if (dim) {
        list = list.filter((m) => !(m[0] === hot.x && m[1] === hot.y))
        if (!list.length) return
      }
      ctx.save()
      if (dim) ctx.globalAlpha = 0.28
      ctx.fillStyle = markC[kind]
      ctx.beginPath()
      list.forEach((m) => {
        const mx = m[0] + 0.5
        const my = m[1] + 0.5
        ctx.rect(mx - ARM / 2, my - TH / 2, ARM, TH)
        ctx.rect(mx - TH / 2, my - ARM / 2, TH, ARM)
      })
      ctx.fill()
      ctx.restore()
    })
  }

  /* 杆子画在最上层：格中心一条细线，屏幕宽度至少 1px，放大后不变粗 */
  if (show.beam && marks && (marks.v.length || marks.h.length)) {
    const beamC = cvar(cs, '--rm-beam', '#f2c66d')
    const lw = Math.max(1, s * 0.11) / s
    ctx.strokeStyle = beamC
    ctx.lineWidth = lw
    ctx.lineCap = 'butt'
    ctx.beginPath()
    marks.v.forEach((r) => {
      ctx.moveTo(r.k + 0.5, r.from)
      ctx.lineTo(r.k + 0.5, r.from + r.len)
    })
    marks.h.forEach((r) => {
      ctx.moveTo(r.from, r.k + 0.5)
      ctx.lineTo(r.from + r.len, r.k + 0.5)
    })
    ctx.stroke()
  }

  /* 只在悬停时出现的编号徽章。必须切回屏幕空间画 —— 跟着 dpr*s 走的话，
     放大时徽章会跟着胀大、缩小时糊成一坨。 */
  drawExitBadge(ctx, dpr, cs, cfg)
}

function drawExitBadge(ctx, dpr, cs, cfg) {
  const hover = cfg.hover
  if (hover < 0) return
  const links = cfg.links || []
  const link = links[hover]
  if (!link || !link.ok) return
  const view = cfg.view
  const accent = cvar(cs, '--accent', '#e8b04a')
  const ink = cvar(cs, '--on-accent', '#0f1216')
  const s = view.scale
  const cx = view.tx + (link.x + 0.5) * s
  const cy = view.ty + (link.y + 0.5) * s
  if (cx < -40 || cy < -40 || cx > view.cw + 40 || cy > view.ch + 40) return

  const label = String(hover + 1)
  const R = Math.max(7, Math.min(11, s * 0.55))
  ctx.save()
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

  /* 光晕：把周围压暗的十字再衬一层，缩小后也能定位 */
  ctx.beginPath()
  ctx.arc(cx, cy, R + 5, 0, Math.PI * 2)
  ctx.globalAlpha = 0.2
  ctx.fillStyle = accent
  ctx.fill()

  ctx.globalAlpha = 1
  ctx.beginPath()
  ctx.arc(cx, cy, R, 0, Math.PI * 2)
  ctx.fillStyle = accent
  ctx.fill()
  ctx.lineWidth = 1.5
  ctx.globalAlpha = 0.5
  ctx.strokeStyle = ink
  ctx.stroke()

  ctx.globalAlpha = 1
  ctx.fillStyle = ink
  ctx.font = 'bold ' + Math.round(R * (label.length > 1 ? 0.92 : 1.2)) +
    'px system-ui,-apple-system,sans-serif'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText(label, cx, cy + 0.5)
  ctx.restore()
}

/* 徽章半径（回归钩子要在同一个位置取像素，必须与绘制共用一份算式）。 */
export function badgeRadius(scale) {
  return Math.max(7, Math.min(11, scale * 0.55))
}
