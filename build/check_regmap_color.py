"""W1 · 单房间上色自检：把地形 + 覆盖层按 wiki 配色画成 PNG，并能逐类对账。

它验的是「缩略载荷 → 像素」这一段：数据来自 `thumbnail.prepare()`（地图页用的同一份），
画法与前端 SVG 同构（`svg._bar_path` 的 1/3 格几何）。

    python build/check_regmap_color.py UW UW_C07 HI HI_A04
    python build/check_regmap_color.py UW --top 6           # 随便挑 6 间大的
    python build/check_regmap_color.py UW --top 3 --verify  # 顺带逐类召回 / 精度

**v1.3.3 W-04 的两处改动**（都为「换台机器也能跑」+「量尺别再丢信息」）：

1. 原来为了一张 PNG 去 import 兄弟工作区里的 `region_map.raster`，路径按本机目录写死，
   换机器就 import 失败；而仓库里本来就有 `core.room_render.encode_png`。
   现在自带一个极简画布，零外部依赖。
2. 覆盖层改用**位掩码**（`thumbnail.over_mask_grid`）。早先取 `over_grid()` 的字符，
   一格只能留一个类，`b`+`B` 同格时会被压成一个——于是「精度」里 b 永远差一截。
   那不是画错了，是量尺本身把信息扔了。`over_grid()` 已随之删除。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from bisect import bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.regmap import adapter            # noqa: E402
from core.room_render import encode_png    # noqa: E402

OUT = os.path.join(HERE, "_shots", "color")

# 配色取自主人给的游戏内地图截图（2026-11-21，`clipboard-2026-11-21T04-25-22`）：
#   室外纯黑 #000000 32.8% ｜ 可通行 #75ced5 12.3% ｜ 岩壁 #1a2031 5.9%+一票近邻色 ｜ 墙面 #589aa0 2.7%
# 墙面（可攀爬面）是压在岩壁上的一层中青，不是另一种独立地形——所以它要画在 solid **之后**。
PALETTE = {
    "outside": "#000000",   # 房间外
    "air": "#75ced5",       # 可通行
    "solid": "#1a2031",     # 岩壁
    "s": "#2b3444",         # 斜面 / 局部格（比岩壁略亮，能看出坡）
    "c": "#3f7f88",         # 背景结构（密集、压在空气上，只能当底纹，画亮就成条纹噪声）
    "b": "#d5f4f7",         # 竖杆 / 绳（截图里是一条条**亮**线）
    "B": "#d5f4f7",         # 横杆（同色，只差合并方向）
    "p": "#e8c65a",         # 管道
    "x": "#5ec46e",         # 出口
    "d": "#c07ae0",         # 巢穴
    "k": "#6f9bff",         # 生物通道
}
# 叠放顺序（下 → 上）：空气 → 岩壁 → 背景结构 → 斜面 → 杆子 → 管道 → 出口 → 巢穴 → 生物通道
DRAW_ORDER = ("c", "s", "b", "B", "p", "x", "d", "k")


def _rgba(color: str) -> bytes:
    """`#rrggbb` → 4 字节 RGBA（不透明）。"""
    c = color.lstrip("#")
    return bytes((int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255))


class Canvas:
    """极简 RGBA 画布：只做「填充矩形」和「导出 PNG」。

    替代原先从 demo 借来的 `region_map.raster.Canvas`。坐标是浮点（格宽常不是整数），
    这里按四舍五入落到像素，相邻矩形才不会互相啃掉半列。
    """

    def __init__(self, w: int, h: int, bg: str = "#000000"):
        self.w, self.h = w, h
        self.buf = bytearray(_rgba(bg) * (w * h))

    def fill_rect(self, x: float, y: float, w: float, h: float, color: str) -> None:
        x0 = max(0, int(round(x)))
        y0 = max(0, int(round(y)))
        x1 = min(self.w, int(round(x + w)))
        y1 = min(self.h, int(round(y + h)))
        if x1 <= x0 or y1 <= y0:
            return
        row = _rgba(color) * (x1 - x0)
        stride = self.w * 4
        for yy in range(y0, y1):
            off = yy * stride + x0 * 4
            self.buf[off:off + len(row)] = row

    def to_png(self) -> bytes:
        return encode_png(self.w, self.h, bytes(self.buf))


def draw_over(cv, node, px, py, cw, ch):
    """把覆盖层画上去：面铺满格，杆子/管道缩到格宽 1/3 的纯色矩形。

    与 `core/regmap/svg.py` 的 `_bar_path` 同一套几何（A+C）：
    竖杆纵向合并成条、横杆逐行成段（绝不纵向合并）、管道按块形状，全部缩到 1/3 格。
    改一处必须同时改另一处，否则 PNG 对照图与工具里的 SVG 会走形。
    """
    from core.regmap.svg import _merge_blocks

    for kind in DRAW_ORDER:
        segs = (node.get("over") or {}).get(kind) or []
        if not segs:
            continue
        if kind in ("b", "B", "p"):
            blocks = ([(y, y + 1, a, b) for (y, a, b) in segs] if kind == "B"
                      else _merge_blocks(segs))
            for (r0, r1, x0, x1) in blocks:
                ww = (x1 - x0) * cw
                hh = (r1 - r0) * ch
                if kind == "B" or ww >= hh * 1.2:      # 横条
                    cv.fill_rect(px + x0 * cw, py + (r0 + r1) * 0.5 * ch - ch / 6,
                                 ww, ch / 3, PALETTE[kind])
                elif hh >= ww * 1.2:                   # 竖条
                    cv.fill_rect(px + (x0 + x1) * 0.5 * cw - cw / 6, py + r0 * ch,
                                 cw / 3, hh, PALETTE[kind])
                else:                                  # 近方 → 中心 1/3 方块
                    cv.fill_rect(px + (x0 + x1) * 0.5 * cw - cw / 6,
                                 py + (r0 + r1) * 0.5 * ch - ch / 6,
                                 cw / 3, ch / 3, PALETTE[kind])
        else:
            for (ry, x0, x1) in segs:
                cv.fill_rect(px + x0 * cw, py + ry * ch, (x1 - x0) * cw, ch, PALETTE[kind])


def render_room(node, scale=4.0):
    """把一间房的缩略数据画成画布。画法即前端要照做的那一套。"""
    tw, th = node["thumbW"], node["thumbH"]
    w = max(8, int(round(tw * scale)))
    h = max(8, int(round(th * scale)))
    cv = Canvas(w, h, PALETTE["outside"])
    bw, bh = w / max(1, tw), h / max(1, th)

    # 1) 可通行：先铺空气，房间轮廓就是这一层的外沿
    for (y, x0, x1) in node.get("runsAir") or []:
        cv.fill_rect(x0 * bw, y * bh, (x1 - x0) * bw, bh, PALETTE["air"])
    # 2) 岩壁
    for (y, x0, x1) in node.get("runs") or []:
        cv.fill_rect(x0 * bw, y * bh, (x1 - x0) * bw, bh, PALETTE["solid"])
    # 3) 覆盖层（墙面要压在岩壁上，杆子/管道压在墙面上）
    draw_over(cv, node, 0, 0, bw, bh)
    return cv


def verify(node):
    """量三件真事（不逐格比——缩略图是 1.3~3 倍降采样，逐格相等没有意义）：

    - `面积`：显示层实心格占比 vs 源实心格占比，给的是百分点差；
    - `召回`：源里每一类，有多少被画出来了（同块被同类或更高优先类盖住都算）；
    - `精度`：显示层标成某类的格，块里是否真有那一类（防无中生有）。

    覆盖层一律用**位掩码**读：一格可以同时是 `b` 和 `c`，用字符读会吞掉其中一个。
    """
    from core.regmap import thumbnail as th

    room = node["room"]
    tw, thn = node["thumbW"], node["thumbH"]
    w, h = room.w, room.h
    bx0, by0, bw, bh = th.crop_size(room, node.get("effBox"))
    grid = th.over_mask_grid(room)

    # 块起点表：与 `to_over_mask_rows` 的 `x0 = min(bw-1, ox*bw//tw)` 同口径。
    # 反查必须按这张表来（拿 `sx*tw//bw` 是错的，两者不是互逆的整数划分）。
    x0s = [min(bw - 1, ox * bw // tw) for ox in range(tw)]
    y0s = [min(bh - 1, oy * bh // thn) for oy in range(thn)]

    def block_of(sx, sy):
        """源格（bbox 内相对坐标）→ 它落进的显示格。"""
        return (max(0, bisect_right(y0s, sy) - 1),
                max(0, bisect_right(x0s, sx) - 1))

    # 显示格 → 块内源掩码的并集（OR，与载荷的降采样口径一致）
    disp_bits = {}
    for oy in range(thn):
        ya = (oy * bh) // thn
        yb = min(bh, max(ya + 1, ((oy + 1) * bh) // thn))
        for ox in range(tw):
            xa = x0s[ox]
            xb = min(bw, max(xa + 1, (ox + 1) * bw // tw))
            acc = 0
            for y in range(ya, yb):
                base = (by0 + y) * w + bx0
                for x in range(xa, xb):
                    acc |= grid[base + x]
            disp_bits[(oy, ox)] = acc

    # 显示层实际画了哪些类（从载荷的 runs 来，不是从源来）
    drawn = {}
    drawn_bits = {}
    for k, segs in (node.get("over") or {}).items():
        bit = th.OVER_BITS[k]
        s = set()
        for (y, a, b) in segs:
            for x in range(a, b):
                s.add((y, x))
                drawn_bits[(y, x)] = drawn_bits.get((y, x), 0) | bit
        drawn[k] = s

    solid = set()
    for (y, x0, x1) in node.get("runs") or []:
        for x in range(x0, x1):
            solid.add((y, x))

    src_area = sum(1 for y in range(bh) for x in range(bw)
                   if room.cells[(by0 + y) * w + bx0 + x] != "0")
    disp_area = len(solid)
    src_frac = 100.0 * src_area / max(1, bw * bh)
    disp_frac = 100.0 * disp_area / max(1, tw * thn)

    recall, prec = {}, {}
    for k in th.MAP_KINDS:
        bit = th.OVER_BITS[k]
        cells = [(sx, sy) for sy in range(bh) for sx in range(bw)
                 if grid[(by0 + sy) * w + bx0 + sx] & bit]
        if cells:
            # 注意：这里查的是**实际画出来的**掩码，不是源并集。
            # 用源并集会变成同义反复（源里有就一定"通过"），删掉一半杆子也不掉数。
            got = sum(1 for (sx, sy) in cells
                      if th.covers(drawn_bits.get(block_of(sx, sy), 0), k))
            recall[k] = (got, len(cells))
        segs = drawn.get(k) or set()
        if segs:
            ok = sum(1 for d in segs if disp_bits.get(d, 0) & bit)
            prec[k] = (ok, len(segs))

    return {"src_area": src_area, "disp_area": disp_area,
            "src_frac": src_frac, "disp_frac": disp_frac,
            "rel": disp_frac - src_frac, "recall": recall, "prec": prec}


def main(argv=None):
    ap = argparse.ArgumentParser(description="单房间上色自检")
    ap.add_argument("targets", nargs="+", help="区代码，或 区代码+房间名（如 UW_C07）")
    ap.add_argument("--top", type=int, default=0, help="每区挑最大的前 N 间")
    ap.add_argument("--scale", type=float, default=4.0, help="每显示格几像素")
    ap.add_argument("--verify", action="store_true", help="顺带做逐类对账")
    args = ap.parse_args(argv)

    os.makedirs(OUT, exist_ok=True)
    codes = sorted({t.split("_")[0].upper() for t in args.targets})
    wants = {t.upper() for t in args.targets if "_" in t}
    made = []
    for code in codes:
        layout = adapter.build(code)
        nodes = layout["nodes"]
        if wants:
            picked = [n for n in nodes if n["name"].upper() in wants]
        elif args.top:
            picked = sorted(nodes, key=lambda n: -(n["w"] * n["h"]))[:args.top]
        else:
            picked = nodes[:1]
        for n in picked:
            cv = render_room(n, args.scale)
            data = cv.to_png()
            with open(os.path.join(OUT, "%s.png" % n["name"]), "wb") as fh:
                fh.write(data)
            kinds = {k: len(v) for k, v in (n.get("over") or {}).items()}
            info = ("%dx%d  %.0f KB  runs %d  over %s"
                    % (cv.w, cv.h, len(data) / 1024.0, len(n.get("runs") or []),
                       json.dumps(kinds, ensure_ascii=False)))
            if args.verify:
                v = verify(n)
                rec = "／".join("%s %d/%d" % (k, a, b) for k, (a, b) in sorted(v["recall"].items()))
                prc = "／".join("%s %d/%d" % (k, a, b) for k, (a, b) in sorted(v["prec"].items()))
                info += ("  ‖ 实心占比 %.1f%% / 源 %.1f%%（%+.1f 点）  召回 %s  精度 %s"
                         % (v["disp_frac"], v["src_frac"], v["rel"], rec, prc))
            made.append((n["name"], info))
    for name, info in made:
        print("%-16s %s" % (name, info))
    print("图在 %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
