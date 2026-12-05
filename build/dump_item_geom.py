# -*- coding: utf-8 -*-
"""生成 `web/test/fixtures/item-geom.json` —— 文本框 / 地名落位的前后端对拍数据。

**期望值由后端函数本身算出**（`regmap/items.place`），不是手抄的。
手抄只能证明"我记得当初是这样"，证明不了两份实现等价。

用例是**合成**的（不依赖某个区的具体房间形状）：取真实区域的房间矩形当障碍物
（这样避让扫描才有意义），但 items 本身是按分支挑的，覆盖：

  · 四种 `side`（top/bottom/left/right）× 自动落位；
  · 显式 `dx/dy`（含"0 与缺省是两种意思"这一条：`dx: 0` 也算显式）；
  · 自由文本框（`anchor: null`，dx/dy 是绝对坐标）× 三种 align；
  · 锚房间被其它文字挤到要扫描（自动落位走多步）；
  · 锚找不到（hidden）、空文字（skipped）、`show: false`（skipped）；
  · 字号上下限（size 2 → 夹到 4，size 200 → 夹到 96）。

跑法：`.venv/Scripts/python.exe build/dump_item_geom.py`
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.bridge import Api                      # noqa: E402
from core.regmap import items as items_mod       # noqa: E402

CODE = "SL"
SLUG = "White"
OUT = os.path.join(ROOT, "web", "test", "fixtures", "item-geom.json")


def main():
    api = Api()
    m = api.regmap_map(CODE, SLUG)
    if not m or not m.get("ok"):
        raise SystemExit("取不到 %s 的地图" % CODE)
    s = api.regmap_svg(CODE, SLUG)
    if not s or not s.get("ok"):
        raise SystemExit("取不到 %s 的 SVG" % CODE)
    scale = float(s.get("scale") or 0)
    pad = float(s.get("pad") or 0)
    ox, oy = (s.get("origin") or [0, 0])[:2]
    nodes = m.get("nodes") or []
    # 只留一份瘦身布局：place 只用 nodes 的 name/x/y/w/h
    layout = {"nodes": [{"name": n["name"], "x": n["x"], "y": n["y"],
                         "w": n["w"], "h": n["h"]} for n in nodes],
              "edges": []}
    rects = {str(n["name"]).upper(): [n["x"], n["y"], n["w"], n["h"]] for n in nodes}
    names = [n["name"] for n in nodes]
    # 挑三间**彼此挨着**的房：避让才可能真的要走几步
    a = names[len(names) // 3]
    b = names[len(names) // 3 + 1]
    c = names[len(names) // 3 + 2]

    items = [
        {"id": "top-auto", "kind": "subLabel", "sub": "Alpha", "text": "阿尔法区",
         "anchor": a, "side": "top"},
        {"id": "bottom-auto", "kind": "subLabel", "sub": "Beta", "text": "贝塔",
         "anchor": b, "side": "bottom"},
        {"id": "left-auto", "kind": "text", "text": "左边", "anchor": b, "side": "left"},
        {"id": "right-auto", "kind": "text", "text": "右边 right", "anchor": c, "side": "right"},
        # 显式偏移（dx 0 也算显式：不许再避让）
        {"id": "pin-zero", "kind": "text", "text": "钉住", "anchor": a, "side": "top",
         "dx": 0, "dy": 0},
        {"id": "pin-off", "kind": "text", "text": "挪过", "anchor": b, "side": "right",
         "dx": 3.25, "dy": -1.75},
        # 挤在一起的三条：第二、三条必须被自动落位推开
        {"id": "crowd-1", "kind": "text", "text": "同一处一", "anchor": c, "side": "top"},
        {"id": "crowd-2", "kind": "text", "text": "同一处二", "anchor": c, "side": "top"},
        {"id": "crowd-3", "kind": "text", "text": "同一处三", "anchor": c, "side": "top"},
        # 自由文本框：dx/dy 是绝对坐标，三种 align
        {"id": "free-mid", "kind": "text", "text": "自由中", "anchor": None,
         "dx": 400, "dy": 120},
        {"id": "free-end", "kind": "text", "text": "自由右对齐", "anchor": None,
         "dx": 400, "dy": 160, "side": "left"},
        {"id": "free-start", "kind": "text", "text": "自由左对齐", "anchor": None,
         "dx": 400, "dy": 200, "side": "right", "align": "start"},
        # 字号边界
        {"id": "tiny", "kind": "text", "text": "很小", "anchor": a, "side": "left",
         "size": 2},
        {"id": "huge", "kind": "text", "text": "很大", "anchor": a, "side": "right",
         "size": 200},
        # 不画的三类
        {"id": "missing", "kind": "text", "text": "锚没了", "anchor": "NO_SUCH_ROOM"},
        {"id": "blank", "kind": "text", "text": "   ", "anchor": a},
        {"id": "off", "kind": "text", "text": "关掉了", "anchor": a, "show": False},
    ]

    res = items_mod.place(layout, items, scale, pad, (ox, oy))
    expect = [{"id": sp["id"], "kind": sp["kind"], "sub": sp["sub"],
               "size": sp["size"], "anchor": sp["anchor"], "baseline": sp["baseline"],
               "lx": sp["lx"], "ly": sp["ly"], "lbox": list(sp["lbox"]),
               "x": sp["x"], "y": sp["y"]} for sp in res["spots"]]
    out = {
        "note": "由 build/dump_item_geom.py 生成；期望值是 regmap/items.place 的输出。",
        "code": CODE, "scale": scale, "pad": pad, "origin": [ox, oy],
        "rects": rects, "items": items, "expect": expect,
        "hidden": res["hidden"], "warn": res["warn"], "skipped": res["skipped"],
        "subs": sorted(res["subs"]),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print("写出 %s：%d 条落点（hidden=%d warn=%d skipped=%d）"
          % (os.path.relpath(OUT, ROOT), len(expect), res["hidden"],
             len(res["warn"]), res["skipped"]))


if __name__ == "__main__":
    main()
