"""实验引擎 `exp` 的对照表：两把尺子一起量。

`quad`（`check_regmap_shape.py`）量的是「像不像游戏原图」；
本脚本另外量「读起来累不累」——连线穿房数、连线交叉数、方位违反数。
**这两个方向不是一回事**：`exp` 的定位就是「动第二个指标，别把第一个搞坏」。

用法：

    python build/check_regmap_exp.py                # 全库，zq / exp 两档
    python build/check_regmap_exp.py UW HI TX       # 只看几个区
    python build/check_regmap_exp.py --variants     # 加上 exp 的开关组合

`exp` 引擎本身在 `core/regmap/engine_exp.py`，是一个随时可以删掉的试验台。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_regmap_shape as cs                    # noqa: E402
import core.regmap as rg                           # noqa: E402
from core.regmap import adapter, engine_exp        # noqa: E402

ORIG = rg.build_rooms
CUR = {"opts": {}}


def _patched(rooms, opts=None, **kw):
    o = dict(opts or {})
    o.update(CUR["opts"])
    return ORIG(rooms, opts=o, **kw)


cs.build_rooms = _patched

BASE = [("zq", {"engine": "zq"}), ("exp", {"engine": "exp"})]
EXTRA = [("exp 单起点", {"engine": "exp", "exp_multi": 0}),
         ("exp 无表门", {"engine": "exp", "exp_map_doors": 0}),
         ("exp 大门外圈", {"engine": "exp", "exp_gate_out": 1}),
         ("exp 弹簧归一", {"engine": "exp", "exp_spring": 1})]


def one(code, variants):
    out = {"code": code}
    region = adapter.load_rooms(code)
    for name, o in variants:
        CUR["opts"] = dict(o)
        t0 = time.time()
        try:
            sc = cs.score(code)
            res = ORIG(region["rooms"], opts=dict(o), region=region, code=code, prepare=False)
            st = engine_exp._Cost(res)
            parts = st.parts()
            out[name] = {"quad": sc["quad"], "ms": int((time.time() - t0) * 1000),
                         "thru": parts["through"], "cross": parts["cross"],
                         "bad": sum(1 for f in st.bad if f),
                         "ov": parts["overlaps"]}
        except Exception as exc:                   # noqa: BLE001
            out[name] = {"err": str(exc)[:60]}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    ap.add_argument("--variants", action="store_true", help="多跑三种开关组合")
    args = ap.parse_args(argv)

    variants = BASE + (EXTRA if args.variants else [])
    codes = [c.upper() for c in args.codes] or cs.all_codes()
    codes = [c for c in codes if os.path.isfile(os.path.join(ROOT, "region_data", c + ".json"))]

    rows = []
    t0 = time.time()
    for c in codes:
        rows.append(one(c, variants))
        print("  %-6s" % c, end="\r", flush=True)
    print(" " * 12, end="\r")

    ok = [r for r in rows if all("quad" in r.get(v[0], {}) for v in variants)]
    print("区数 %d（可比 %d）  用时 %.0fs" % (len(codes), len(ok), time.time() - t0))
    print()
    print("%-13s %8s %8s %8s %8s %9s" % ("变体", "quad中位", "穿房", "交叉", "方位违反", "耗时s"))
    for name, _ in variants:
        q = [r[name]["quad"] for r in ok]
        print("%-13s %8.1f %8d %8d %8d %9.0f" % (
            name, statistics.median(q),
            sum(r[name]["thru"] for r in ok), sum(r[name]["cross"] for r in ok),
            sum(r[name]["bad"] for r in ok), sum(r[name]["ms"] for r in ok) / 1000.0))
    print()

    base = "zq"
    for name, _ in variants[1:]:
        if name not in ok[0]:
            continue
        d = [r[name]["quad"] - r[base]["quad"] for r in ok]
        thru = sum(r[base]["thru"] for r in ok) - sum(r[name]["thru"] for r in ok)
        print("%-13s quad 变好 %2d / 持平 %2d / 变差 %2d（中位差 %+.2f）｜穿房少 %d 条｜弱区 %d→%d"
              % (name, sum(1 for x in d if x > 0.05), sum(1 for x in d if abs(x) <= 0.05),
                 sum(1 for x in d if x < -0.05), statistics.median(d), thru,
                 sum(1 for r in ok if r[base]["quad"] < 80),
                 sum(1 for r in ok if r[name]["quad"] < 80)))
    worst = sorted(ok, key=lambda r: r[base]["quad"] - r["exp"]["quad"], reverse=True)[:5]
    if worst:
        print("掉得最多：" + "、".join("%s %.1f→%.1f" % (r["code"], r[base]["quad"], r["exp"]["quad"])
                                    for r in worst))

    with open(os.path.join(HERE, "_exp_cmp.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
