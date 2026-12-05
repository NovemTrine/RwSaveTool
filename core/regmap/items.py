"""文本框 / 子区域地名的落位与绘制（P3）。

数据在编辑层的 `items[]` 里（`core/editmap.py` 的 `_clean_items`），这里只负责
**从数据算出画在哪**，不读写文件。

定位模型（可行性文档 §3.4 / §5.3）
--------------------------------
不存绝对坐标，存"锚房间 + 方位 + 偏移"：

    base = 锚房间某条边的中点，沿外法线再推 `GAP`
    实际位置 = base + (dx, dy)          ← dx / dy 单位是**布局单位**，右/下为正

`side` 同时决定对齐方式（不另存 `align`，少一个能写错的字段）：

| side | base 点 | text-anchor | dominant-baseline | 文字在哪 |
|---|---|---|---|---|
| `top` | (cx, y0 - GAP) | middle | auto（alphabetic） | 房间上方 |
| `bottom` | (cx, y1 + GAP) | middle | hanging | 房间下方 |
| `left` | (x0 - GAP, cy) | end | middle | 房间左侧 |
| `right` | (x1 + GAP, cy) | start | middle | 房间右侧 |

`anchor` 为空时 `dx / dy` 就是**绝对布局坐标**（自由文本框），`side` 只管对齐。

两条刻意的取舍
--------------
1. **写了 `dx`/`dy` 就完全按它画，不再避让。** 避让只在"没写过偏移"（新建）时发生。
   否则用户辛苦拖到某个空白位，房间一挪后端又替他挪走 —— 手感会像"放不住"。
2. **自动落位的候选点只沿该边方向扫**（top/bottom 扫 x，left/right 扫 y），
   不往远处跑：地名离开自己的子区域三格远，读者对不上。扫不到就留在 0 偏移并标
   `warning`（**不阻止保存**，也不改数据 —— 提示归提示，位置是人的决定）。

坐标一律在**布局单位**里算，最后一步才 `pad + (v - origin) * scale`。这样
前端 `domain/itemGeom.js`（拖动时反解 dx/dy）与这里能逐行对应，对拍见
`build/dump_item_geom.py` + `web/test/parity/item.test.mjs`。
"""

from __future__ import annotations

import os

# 文字离房间边的缝（布局单位）。0.25 格，视觉上约 3px @2400 宽。
GAP = 0.25
# 自动落位的扫描步数（单侧）。8 步 × 1 格 ≈ 一个房间的宽度，够绕开一个邻居。
SCAN = 8
# 字号就是 **px**，不随图宽等比缩：
#   · 缩略图（density 层）里字显得大一点是好事 —— 那张图是拿来看"整区长什么样"的，
#     缩到读不清就失去意义；
#   · 高清导出（width 更大）时字相对房间变小，这正是"按像素排版"的应有结果。
DEFAULT_SIZE = {"text": 12.0, "subLabel": 13.0}
SIDES = ("top", "bottom", "left", "right")

# 内置字体：名字 → (构建产物里的文件名, CSS format)。
#
# **为什么要内嵌 base64**：导出 PNG 是前端把 SVG 塞进 `<img>`/canvas 光栅化的，
# 那条路上页面里的 `@font-face` 不生效（SVG 作为图片加载时是一个独立文档）。
# 只有把字体以 data URI 写进 SVG 自己的 `<style>`，导出的图才会用上这个字体。
# 代价：用到它的图每张多 ~16 KB（字体 12 KB），只在真的用了才加。
FONTS = {"Rodondo": ("Rodondo-1.otf", "opentype")}
_FONT_CACHE: dict = {}


def font_file(name: str) -> str:
    """内置字体在磁盘上的路径（找不到返回空串）。"""
    ent = FONTS.get(name)
    if not ent:
        return ""
    try:
        from .. import paths
    except Exception:                  # noqa: BLE001 - 单独跑 items 时不该炸
        return ""
    for base in (os.path.join(paths.ui_dist(), "assets"),
                 os.path.join(paths.ui_dist(), "fonts")):
        p = os.path.join(base, ent[0])
        if os.path.isfile(p):
            return p
    return ""


def font_css(names) -> str:
    """`@font-face` 片段（base64 内嵌）。`names` 是本图实际用到的字体名集合。

    结果按名字缓存：同一张图里两条文字用同一字体，也只编码一次。
    """
    out = []
    for name in sorted(set(names or ())):
        ent = FONTS.get(name)
        if not ent:
            continue
        css = _FONT_CACHE.get(name)
        if css is None:
            path = font_file(name)
            if not path:
                _FONT_CACHE[name] = ""     # 没构建 / 字体缺失：不内嵌，退化成系统字体
                continue
            try:
                import base64
                with open(path, "rb") as fh:
                    b64 = base64.b64encode(fh.read()).decode("ascii")
                css = ("@font-face{font-family:'%s';src:url(data:font/otf;base64,%s) "
                       "format('%s');font-weight:400;font-style:normal}"
                       % (name, b64, ent[1]))
            except Exception:              # noqa: BLE001
                css = ""
            _FONT_CACHE[name] = css
        if css:
            out.append(css)
    return "".join(out)


def text_em(s: str) -> float:
    """文字的"em 数"：中日韩/全角按 1 em，ASCII 按 0.55 em，其余按 0.8。

    只是估宽，不追求精确 —— 它的用途是碰撞盒与命中区，差 10% 不影响判断，
    但**前端必须用同一套估算**（否则拖动时算出的 dx/dy 与重画后差一点）。
    """
    n = 0.0
    for ch in str(s or ""):
        o = ord(ch)
        if o < 0x0080:
            n += 0.55
        elif (0x2E80 <= o <= 0x9FFF) or (0xF900 <= o <= 0xFAFF) or (0xFF00 <= o <= 0xFF60):
            n += 1.0
        else:
            n += 0.8
    return n


def text_w(s: str, size_px: float, scale: float) -> float:
    """文字宽（布局单位）。"""
    return max(0.4, text_em(s) * float(size_px) / max(1e-9, float(scale)))


def text_h(size_px: float, scale: float) -> float:
    """文字高（布局单位）。行高按 1.2 倍字号。"""
    return max(0.4, float(size_px) * 1.2 / max(1e-9, float(scale)))


def base_of(rect, side: str) -> tuple[float, float, str, str]:
    """锚房间矩形 + 方位 → (base_x, base_y, text_anchor, dominant_baseline)。

    `rect` 是**布局单位**的 `(x, y, w, h)`。
    """
    x, y, w, h = rect
    cx = x + w * 0.5
    cy = y + h * 0.5
    s = side if side in SIDES else "top"
    if s == "bottom":
        return cx, y + h + GAP, "middle", "hanging"
    if s == "left":
        return x - GAP, cy, "end", "middle"
    if s == "right":
        return x + w + GAP, cy, "start", "middle"
    return cx, y - GAP, "middle", "auto"


def box_of(ax: float, ay: float, tw: float, th: float,
           anchor: str, baseline: str) -> tuple[float, float, float, float]:
    """文字盒（布局单位）：`(x0, y0, x1, y1)`。碰撞检测与命中区共用。"""
    if anchor == "start":
        x0, x1 = ax, ax + tw
    elif anchor == "end":
        x0, x1 = ax - tw, ax
    else:
        x0, x1 = ax - tw * 0.5, ax + tw * 0.5
    if baseline == "hanging":
        y0, y1 = ay, ay + th
    elif baseline == "middle":
        y0, y1 = ay - th * 0.5, ay + th * 0.5
    else:                                   # auto = alphabetic：字在基线之上
        y0, y1 = ay - th, ay
    return x0, y0, x1, y1


def _hit(a, b, eps: float = 0.02) -> bool:
    return (min(a[2], b[2]) - max(a[0], b[0]) > eps and
            min(a[3], b[3]) - max(a[1], b[1]) > eps)


def _free(box, rects, taken, skip: str) -> bool:
    for name, r in rects.items():
        if name == skip:
            continue
        if _hit(box, r):
            return False
    for b in taken:
        if _hit(box, b):
            return False
    return True


def place(layout, items, scale, pad: float, origin=None):
    """算出每条 item 的落点。

    返回 `{"spots": [...], "subs": set, "hidden": int, "warn": [id], "skipped": int}`：

    * `spots`：`[{id, kind, text, sub, x, y, anchor, baseline, size, box}]`，
      `x/y/box` 是 **SVG 坐标**（已经过 `pad + (v - origin) * scale`）；
    * `subs`：被人工地名"认领"的子区域名集合 —— `svg.py` 要把算法那一层
      （`sub_boxes` 平均落点）里同名的剔掉，否则一个子区域会出现两个名字；
    * `hidden`：锚房间不在图上的条数（房间被勾掉 / 数据里没有）。这些**不画**，
      但前端侧栏仍要列出来（"其地名还在，只是房间没显示"）；
    * `warn`：自动落位找不到空位的 id（画在 0 偏移处，标一下）。
    """
    nodes = (layout or {}).get("nodes") or []
    rects = {str(n.get("name") or "").upper(): (n["x"], n["y"], n["w"], n["h"])
             for n in nodes}
    scale = float(scale or 0)
    if scale <= 0:
        return {"spots": [], "subs": set(), "hidden": 0, "warn": [], "skipped": 0,
                "fonts": set()}
    ox, oy = (origin or (0.0, 0.0))[:2]
    spots: list[dict] = []
    taken: list[tuple] = []
    subs: set[str] = set()
    fonts: set[str] = set()
    warn: list[str] = []
    hidden = 0
    skipped = 0

    for i, it in enumerate(items or []):
        if not isinstance(it, dict):
            skipped += 1
            continue
        kind = str(it.get("kind") or "text")
        if kind not in DEFAULT_SIZE:
            kind = "text"
        text = str(it.get("text") or "")
        iid = str(it.get("id") or ("#%d" % i))
        if not text.strip() or it.get("show") is False:
            skipped += 1
            continue
        size = float(it.get("size") or DEFAULT_SIZE[kind])
        size = max(4.0, min(96.0, size))
        tw = text_w(text, size, scale)
        th = text_h(size, scale)
        side = str(it.get("side") or "top").lower()
        if side not in SIDES:
            side = "top"
        # 只认内置字体：写错的字体名会让整张图落回默认体，不如明确忽略
        font = str(it.get("font") or "")
        if font not in FONTS:
            font = ""
        elif font:
            fonts.add(font)
        rec = it.get("anchor")
        anchor = str(rec or "").strip().upper()

        if anchor:
            rect = rects.get(anchor)
            if rect is None:
                hidden += 1      # 锚房间被勾掉 / 本机没这间：跟着不画
                continue
            bx, by, ta, bl = base_of(rect, side)
            explicit = ("dx" in it) or ("dy" in it)
            dx = float(it.get("dx") or 0.0)
            dy = float(it.get("dy") or 0.0)
            if not explicit:
                # 自动落位：沿该边方向扫一个空位（不绕远，见模块注释第 2 条）
                step = max(1.0, tw + GAP)
                dy_step = max(1.0, th + GAP)
                vert = side in ("left", "right")
                limit = SCAN
                best = None
                for k in range(0, limit + 1):
                    for sign in ((0,) if k == 0 else (1, -1)):
                        off = k * sign
                        cx = bx + (0 if vert else off * step)
                        cy = by + ((off * dy_step) if vert else 0)
                        bx0 = box_of(cx, cy, tw, th, ta, bl)
                        if _free(bx0, rects, taken, anchor):
                            best = (cx, cy, bx0)
                            break
                    if best:
                        break
                if best:
                    bx, by, bx0 = best
                else:
                    warn.append(iid)
                    bx0 = box_of(bx, by, tw, th, ta, bl)
                box = bx0
            else:
                bx += dx
                by += dy
                box = box_of(bx, by, tw, th, ta, bl)
        else:
            # 自由文本框：dx / dy 就是绝对坐标（设计 §3.3）
            bx = float(it.get("dx") or 0.0)
            by = float(it.get("dy") or 0.0)
            ta, bl = "middle", "auto"
            if side == "left":
                ta = "end"
            elif side == "right":
                ta = "start"
            ta = str(it.get("align") or ta)
            if ta not in ("start", "middle", "end"):
                ta = "middle"
            bl = "hanging" if side == "bottom" else ("middle" if side in ("left", "right") else "auto")
            box = box_of(bx, by, tw, th, ta, bl)

        taken.append(box)
        if kind == "subLabel" and it.get("sub"):
            subs.add(str(it.get("sub")))
        spots.append({
            "id": iid,
            "kind": kind,
            "text": text,
            "sub": str(it.get("sub") or ""),
            "size": size,
            "font": font,
            "anchor": ta,
            "baseline": bl,
            # 布局坐标：前端 `domain/itemGeom.js` 用同一套公式算这里，
            # 对拍（`build/dump_item_geom.py` + `web/test/parity/item.test.mjs`）
            # 比的就是这三个值 —— 拖动时反解 dx/dy 必须与后端逐位一致。
            "lx": bx, "ly": by, "lbox": box,
            # 布局 → SVG（与 svg.py 的 mx/my 同一条式子）
            "x": pad + (bx - ox) * scale,
            "y": pad + (by - oy) * scale,
            "box": (pad + (box[0] - ox) * scale, pad + (box[1] - oy) * scale,
                    pad + (box[2] - ox) * scale, pad + (box[3] - oy) * scale),
        })

    return {"spots": spots, "subs": subs, "hidden": hidden, "warn": warn,
            "skipped": skipped, "fonts": fonts}


def _attr(v) -> str:
    return (str(v).replace("&", "&amp;").replace('"', "&quot;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def _text(v) -> str:
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg(spots) -> str:
    """`<g class="items">` 片段。

    每条一个 `<g>`，里面是**命中矩形 + 文字**：文字的可见笔画太细，靠它接
    `mousedown` 会点空；矩形 `fill:none`，导出时不可见，编辑器里靠 CSS
    `pointer-events:all` 让它可点（`all` 不受"是否绘制"约束）。
    """
    if not spots:
        return ""
    out = ['<g class="items">']
    for sp in spots:
        b = sp["box"]
        out.append(
            '<g class="it it-%s" data-item="%s" data-sub="%s">'
            '<rect class="it-hit" x="%.2f" y="%.2f" width="%.2f" height="%.2f"/>'
            '<text class="it-lb" x="%.2f" y="%.2f" text-anchor="%s" '
            'dominant-baseline="%s" font-size="%.1f"%s>%s</text></g>'
            % (sp["kind"], _attr(sp["id"]), _attr(sp["sub"]),
               b[0], b[1], max(0.1, b[2] - b[0]), max(0.1, b[3] - b[1]),
               sp["x"], sp["y"], sp["anchor"], sp["baseline"], sp["size"],
               # 带 fallback：Rodondo 只有拉丁字形，中文要落回系统无衬线，
               # 不写 fallback 时不同环境的中文回退结果不一样（导出图会漂）。
               (' font-family="%s, sans-serif"' % _attr(sp["font"]))
               if sp.get("font") else "",
               _text(sp["text"])))
    out.append("</g>")
    return "".join(out)
