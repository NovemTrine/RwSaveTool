"""P0 · 人工层硬闸：精校区被引擎挪动 / 被别的房间压住，一律算失败。

`V1.40` 的 D3 写的是"人工层锁死"，所以这条闸不是"看看有没有问题"，而是**必须全绿**：

    1. `settle()` 之后，pinned 房间的 `x / y` 与文件里的值**完全相等**（1e-6）；
    2. pinned 房间不参与任何重叠（别的房间压到它 → 红）；
    3. `region_data/_editmaps/*.json` 在整次运行前后**字节级不变**（哈希对照）。

为什么单独成脚本
----------------
`check_regmap_shape.py` 只看"图像不像话"，看不到"人工位置有没有被偷偷挪两格"。
而这类漂移最阴：图整体看着还行，作者打开却发现自己的精校白做了。

用法
----
    .venv/Scripts/python.exe build/check_editmap_pin.py              # 两个引擎都测
    .venv/Scripts/python.exe build/check_editmap_pin.py --engine exp
    .venv/Scripts/python.exe build/check_editmap_pin.py --update     # 重建哈希基线（改过精校层才用）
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

from core import editmap, paths                     # noqa: E402
from core.regmap import adapter, build_rooms        # noqa: E402

FIXTURE = os.path.join(ROOT, "build", "fixtures", "editmap_pin.json")
EPS = 1e-6
OV_EPS = 0.5          # 与 editmap._overlaps 同口径


def _hash_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _pinned_files() -> list[str]:
    out = []
    for fp in sorted(glob.glob(os.path.join(editmap.user_dir(), "*.json"))):
        if fp.endswith(".draft.json"):
            continue          # 草稿是编辑中的临时层，不参与冻结
        out.append(fp)
    return out


def _overlaps(nodes: list[dict], involves: set[str]) -> dict:
    """重叠分类统计。

    `pin_free` 才是引擎的错（锚点被自由房间压住）——`settle()` 的职责就是把自由房间推开。
    `pin_pin` 是**作者自己**摆重了，引擎无权也没法修（两边都不许动），只能报出来。
    """
    rect = []
    for n in nodes:
        try:
            rect.append((str(n["name"]), float(n["x"]), float(n["y"]),
                         float(n["w"]), float(n["h"])))
        except (KeyError, TypeError, ValueError):
            continue
    out = {"pin_pin": [], "pin_free": [], "free_free": 0}
    for i in range(len(rect)):
        na, ax, ay, aw, ah = rect[i]
        for j in range(i + 1, len(rect)):
            nb, bx, by, bw, bh = rect[j]
            ox = min(ax + aw, bx + bw) - max(ax, bx)
            oy = min(ay + ah, by + bh) - max(ay, by)
            if ox <= OV_EPS or oy <= OV_EPS:
                continue
            a_pin, b_pin = na in involves, nb in involves
            if a_pin and b_pin:
                out["pin_pin"].append((na, nb, round(min(ox, oy), 1)))
            elif a_pin or b_pin:
                out["pin_free"].append((na, nb, round(min(ox, oy), 1)))
            else:
                out["free_free"] += 1
    return out


def check(code: str, engine: str) -> dict:
    pin = editmap.pinned(code)
    if not pin:
        return {"code": code, "engine": engine, "skip": "no_pin"}
    region = adapter.load_rooms(code)
    res = build_rooms(region["rooms"], region=region, code=code,
                      prepare=False, opts={"engine": engine})
    nodes = res.get("nodes") or []
    pos = {str(n.get("name")): (float(n["x"]), float(n["y"])) for n in nodes if "x" in n}

    orphan = sorted(set(pin) - set(pos))
    editmap.settle(res, code)

    moved = []
    for name, want in pin.items():
        if name not in pos:
            continue
        got = (float(next(n for n in nodes if str(n.get("name")) == name)["x"]),
               float(next(n for n in nodes if str(n.get("name")) == name)["y"]))
        if abs(got[0] - float(want[0])) > EPS or abs(got[1] - float(want[1])) > EPS:
            moved.append((name, want, got))
    ov = _overlaps(nodes, set(pin))
    st = res.get("stats") or {}
    return {
        "code": code,
        "engine": engine,
        "pinned": len(pin),
        "orphan": orphan,
        "moved": moved,
        "pin_pin": ov["pin_pin"],
        "pin_free": ov["pin_free"],
        "free_free": ov["free_free"],
        "editOverlaps": st.get("editOverlaps"),
        "fallback": st.get("engine_fallback") or "",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="人工层冻结硬闸")
    ap.add_argument("regions", nargs="*", help="只查这些区（默认全部有编辑层的区）")
    ap.add_argument("--engine", default="", help="zq / exp；留空 = 两个都测")
    ap.add_argument("--update", action="store_true", help="重建哈希基线")
    args = ap.parse_args(argv)

    files = _pinned_files()
    digest_before = {os.path.basename(fp): _hash_file(fp) for fp in files}
    codes = [c.upper() for c in args.regions] or [os.path.basename(fp)[:-5] for fp in files]
    engines = [args.engine.lower()] if args.engine else ["zq", "exp"]

    if args.update:
        os.makedirs(os.path.dirname(FIXTURE), exist_ok=True)
        payload = {"schema": 1, "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
                   "files": digest_before}
        with io.open(FIXTURE, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"哈希基线已写入 {FIXTURE}（{len(digest_before)} 份）")

    base = {}
    if os.path.isfile(FIXTURE):
        with io.open(FIXTURE, encoding="utf-8") as fh:
            base = (json.load(fh).get("files") or {})

    print(f"{'区':<6}{'引擎':<5}{'锚点':>5}{'挪动':>5}{'压到锚点':>9}{'锚点互压':>9}{'其余重叠':>9}{'ms':>7}")
    print("-" * 60)
    fails = []
    warns = []
    for code in codes:
        for engine in engines:
            t0 = time.perf_counter()
            rec = check(code, engine)
            ms = (time.perf_counter() - t0) * 1000.0
            if rec.get("skip"):
                print(f"{code:<6}{engine:<5}    —（没有锚点）")
                continue
            print(f"{code:<6}{engine:<5}{rec['pinned']:>5}{len(rec['moved']):>5}"
                  f"{len(rec['pin_free']):>9}{len(rec['pin_pin']):>9}"
                  f"{rec['free_free']:>9}{ms:>7.0f}")
            if rec["moved"] or rec["pin_free"] or rec["fallback"]:
                fails.append((code, engine, rec))
            elif rec["orphan"] or rec["pin_pin"]:
                warns.append((code, engine, rec))

    print("-" * 60)
    digest_after = {os.path.basename(fp): _hash_file(fp) for fp in _pinned_files()}
    changed = [k for k in digest_after if k in digest_before and digest_after[k] != digest_before[k]]
    drifted = [k for k in digest_before if k in base and digest_before[k] != base[k]]

    if changed:
        print(f"运行期间被写入：{', '.join(changed)}", file=sys.stderr)
    if drifted:
        print(f"与基线哈希不一致（改过精校层？需要 --update）：{', '.join(drifted)}", file=sys.stderr)

    if warns:
        print(f"提醒 {len(warns)} 项（不算失败，但该处理）：")
        for code, engine, rec in warns[:10]:
            bits = []
            if rec["orphan"]:
                bits.append(f"锚点没有对应房间：{', '.join(rec['orphan'][:4])}"
                            f"（多半是模组被卸载 / 来源关掉了）")
            if rec["pin_pin"]:
                bits.append(f"两个锚点互压 {len(rec['pin_pin'])} 处，作者自己摆重了")
            print(f"  {code}/{engine}：" + "；".join(bits))

    if fails:
        print(f"不合规 {len(fails)} 项：")
        for code, engine, rec in fails[:12]:
            bits = []
            if rec["moved"]:
                n, want, got = rec["moved"][0]
                bits.append(f"{n} 期望({float(want[0]):.3f},{float(want[1]):.3f}) "
                            f"实得({got[0]:.3f},{got[1]:.3f})")
            if rec["pin_free"]:
                a, b, depth = rec["pin_free"][0]
                bits.append(f"{a}/{b} 压 {depth} 格")
            if rec["fallback"]:
                bits.append(f"引擎回退：{rec['fallback']}")
            print(f"  {code}/{engine}：" + "；".join(bits))
        return 1
    if changed or drifted:
        return 1
    print("全部锚点未动、未被自由房间压住、文件未被写 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
