"""P0 · 布局冻结：把某个引擎在全部区域上的输出钉成哈希，之后任何一次改动都拿它对照。

为什么不是 `baseline.py --only maps`
------------------------------------
`baseline.py` 的 `maps` 是**结构指纹**（房间数 / 连线数 / 门数），用来防"数据层"漂移；
这里要防的是**几何漂移**——同一份数据、同一个引擎，排出来的坐标偷偷变了。
`V1.40` 的 D1 写得死：`zq` 作为对照组必须**逐字节不变**，所以需要一把更细的尺。

它量什么
--------
每个区取 `build_rooms(engine=…)` 的结果，把 `nodes`（name/x/y/w/h）和
`edges`（a/b/kind）规范化成文本再 sha256。坐标保留 3 位小数——比这更细的差别
对观感无意义，但足以让"整体挪了 0.001"这种噪声不误报。

用法
----
    .venv/Scripts/python.exe build/check_layout_hash.py                # 对照（漂移则 exit 1）
    .venv/Scripts/python.exe build/check_layout_hash.py --update       # 重建基线（有意变更后才用）
    .venv/Scripts/python.exe build/check_layout_hash.py FR GW SH       # 只看几区
    .venv/Scripts/python.exe build/check_layout_hash.py --engine exp   # 给 exp 也建一份
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import paths                            # noqa: E402
from core.regmap import adapter, build_rooms      # noqa: E402

FIXTURE_DIR = os.path.join(ROOT, "build", "fixtures")


def all_codes() -> list[str]:
    out = []
    for fp in sorted(glob.glob(os.path.join(paths.data_dir(), "*.json"))):
        code = os.path.basename(fp)[:-5]
        if code.startswith("_"):
            continue
        out.append(code.upper())
    return out


def fingerprint(res: dict) -> str:
    nodes = sorted(
        (str(n.get("name")), round(float(n["x"]), 3), round(float(n["y"]), 3),
         round(float(n["w"]), 3), round(float(n["h"]), 3))
        for n in res.get("nodes") or []
    )
    edges = sorted(
        (str(e.get("a")), str(e.get("b")), str(e.get("kind") or ""))
        for e in res.get("edges") or []
    )
    payload = json.dumps({"nodes": nodes, "edges": edges},
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run(codes: list[str], engine: str) -> dict:
    out = {}
    for code in codes:
        path = os.path.join(paths.data_dir(), f"{code}.json")
        if not os.path.isfile(path):
            continue
        try:
            region = adapter.load_rooms(code)
            res = build_rooms(region["rooms"], region=region, code=code,
                              prepare=False, opts={"engine": engine})
        except Exception as exc:                       # noqa: BLE001
            out[code] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        st = res.get("stats") or {}
        out[code] = {
            "hash": fingerprint(res),
            "rooms": len(res.get("nodes") or []),
            "overlaps": st.get("overlaps"),
            "fallback": st.get("engine_fallback") or "",
        }
    return out


def fixture_path(engine: str) -> str:
    return os.path.join(FIXTURE_DIR, f"layout_freeze_{engine}.json")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="布局输出哈希冻结（zq 对照组）")
    ap.add_argument("regions", nargs="*", help="只查这些区（默认全部）")
    ap.add_argument("--engine", default="zq", help="zq / exp / legacy（默认 zq）")
    ap.add_argument("--update", action="store_true", help="重建基线")
    ap.add_argument("--fixture", default="", help="自定义基线文件路径")
    args = ap.parse_args(argv)

    engine = str(args.engine).lower()
    path = args.fixture or fixture_path(engine)
    codes = [c.upper() for c in args.regions] or all_codes()

    t0 = time.perf_counter()
    now = run(codes, engine)
    ms = (time.perf_counter() - t0) * 1000.0
    if not now:
        print("没有任何区域可跑")
        return 1

    if args.update:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        payload = {"schema": 1, "engine": engine,
                   "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "regions": now}
        with io.open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"基线已写入 {path}（{len(now)} 区，{ms:.0f} ms）")
        return 0

    if not os.path.isfile(path):
        print(f"没有基线：{path}\n先跑一次 --update 生成。", file=sys.stderr)
        return 1
    with io.open(path, encoding="utf-8") as fh:
        base = (json.load(fh).get("regions") or {})

    drift = []
    missing = []
    for code, rec in sorted(now.items()):
        old = base.get(code)
        if not old:
            missing.append(code)
            continue
        if rec.get("error") or old.get("error"):
            if bool(rec.get("error")) != bool(old.get("error")):
                drift.append((code, "错误状态变了", old.get("error"), rec.get("error")))
            continue
        if rec["hash"] != old["hash"]:
            drift.append((code, "坐标/连线变了", old["hash"][:10], rec["hash"][:10]))

    print(f"引擎 {engine}：核对 {len(now)} 区，{ms:.0f} ms")
    if missing:
        print(f"基线里没有（新增区？需要 --update）：{', '.join(missing)}")
    if not drift:
        print("一致 ✓")
        return 0
    print(f"漂移 {len(drift)} 区：")
    for code, why, old, new in drift[:40]:
        print(f"  {code:<6} {why}  {old} → {new}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
