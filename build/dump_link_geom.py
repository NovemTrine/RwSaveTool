# -*- coding: utf-8 -*-
"""生成 `web/test/fixtures/link-geom.json` —— 连线几何的前后端对拍数据。

**期望值由后端函数本身算出**（`svg._ctrl_points`），不是手抄的：
手抄的期望值只能证明"我记得当初是这样"，证明不了两条实现等价。

取 3 个区 × 每区前 10 条带端点的边，加上 2 个合成用例（straight / center 模式）。

跑法：`.venv/Scripts/python.exe build/dump_link_geom.py`
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.regmap import svg as regmap_svg       # noqa: E402
from core.bridge import Api                      # noqa: E402

CODES = ["GW", "SB", "SU"]
PER_CODE = 10
OUT = os.path.join(ROOT, "web", "test", "fixtures", "link-geom.json")

PATH_RE = re.compile(
    r'<path class="ln[^"]*" data-a="([^"]*)" data-b="([^"]*)" '
    r'data-pa="([^"]*)" data-pb="([^"]*)"[^>]*? d="([^"]*)"')


def main():
    api = Api()
    out = {"note": "由 build/dump_link_geom.py 生成；期望值是 svg._ctrl_points 的输出。",
           "cases": [], "synthetic": []}

    for code in CODES:
        m = api.regmap_map(code, "White")
        if not m or not m.get("ok"):
            print("跳过 %s（地图取不到）" % code)
            continue
        s = api.regmap_svg(code, "White")
        if not s or not s.get("ok"):
            print("跳过 %s（SVG 取不到）" % code)
            continue
        scale = float(s.get("scale") or 0)
        pad = float(s.get("pad") or 0)
        ox, oy = (s.get("origin") or [0, 0])[:2]
        curve = s.get("curve") or {}
        node = {str(n["name"]).upper(): n for n in m.get("nodes") or []}

        picked = 0
        for mm in PATH_RE.finditer(s.get("svg") or ""):
            if picked >= PER_CODE:
                break
            a, b, pa_s, pb_s, d = mm.groups()
            na = node.get(a.upper())
            nb = node.get(b.upper())
            if not na or not nb:
                continue
            pa = [float(v) for v in pa_s.split(",")]
            pb = [float(v) for v in pb_s.split(",")]
            ra = [pad + (na["x"] - ox) * scale, pad + (na["y"] - oy) * scale,
                  na["w"] * scale, na["h"] * scale]
            rb = [pad + (nb["x"] - ox) * scale, pad + (nb["y"] - oy) * scale,
                  nb["w"] * scale, nb["h"] * scale]
            p = regmap_svg._ctrl_points(pa, pb, ra, rb, curve, scale)
            out["cases"].append({
                "code": code, "a": a, "b": b,
                "pa": pa, "pb": pb, "ra": ra, "rb": rb,
                "curve": curve, "scale": scale,
                "p": [list(pt) for pt in p],
                # `d` 是 SVG 里那一行（**切段后**的第一段），拿来验证"属性没写错"；
                # `d_whole` 才是整条曲线的格式化结果，前端拖动时算的就是这一条。
                "d": d,
                "d_whole": regmap_svg._cubic_d(p),
            })
            picked += 1
        print("%s: %d 条边（scale=%.4f）" % (code, picked, scale))

    # 两个合成用例：覆盖 straight 与 center（实际数据里未必出现）
    pa, pb = [100.0, 100.0], [400.0, 260.0]
    ra, rb = [60.0, 60.0, 80.0, 80.0], [360.0, 220.0, 80.0, 80.0]
    for mode in ("straight", "center"):
        cur = {"mode": mode, "k": 0.4, "min": 2}
        p = regmap_svg._ctrl_points(pa, pb, ra, rb, cur, 3.0)
        out["synthetic"].append({
            "mode": mode, "pa": pa, "pb": pb, "ra": ra, "rb": rb,
            "curve": cur, "scale": 3.0, "p": [list(pt) for pt in p],
        })

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("写出 %s（%d 条实际边 + %d 个合成用例）"
          % (OUT, len(out["cases"]), len(out["synthetic"])))


if __name__ == "__main__":
    main()
