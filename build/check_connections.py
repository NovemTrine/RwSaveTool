"""P0 · 连接表体检：`map_<reg>.txt` 的 `Connection:` 行到底能覆盖多少条真实边。

这个脚本**只读**：不写 region_data，不改布局，不建缓存。它回答三个问题：

    1. 覆盖率 —— 区域里每一条真实出口对，有多少条能在地图表里找到对应行；
    2. 可信度 —— 找到的行里，有多少条门格坐标落在房间框外（作者改房没改表）、
       有多少条四假设"平票"（最小与次小残差太接近，判不出侧向）；
    3. 值不值得 —— 按区列出弱项，决定 P2 的开关该在哪些区生效。

口径与 `V1.40` §2 一致：

    r = [ u.x + wB − v.x,  wA − u.x + v.x,  hA − u.y + v.y,  u.y + hB − v.y ]
    idx = argmin(r)   # 0=B左 1=B右 2=B上 3=B下      margin = r.sort()[1] − r.sort()[0]

用法：

    .venv/Scripts/python.exe build/check_connections.py
    .venv/Scripts/python.exe build/check_connections.py FR GW SH --min-coverage 80
    .venv/Scripts/python.exe build/check_connections.py --json build/_conn_report.json
    .venv/Scripts/python.exe build/check_connections.py --fail-under 80   # CI：弱区超阈值就红

退出码：0 正常；1 有区低于 `--fail-under`（默认关闭）。
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import paths                       # noqa: E402

TIE_EPS = 3.0          # 残差差 ≤ 3 格单位视为平票（V1.40 §2.2）
MAP_SKIP = "map_image_"  # 贴图矩形表，与连接无关


# --------------------------------------------------------------------- 解析

def parse_connection_rows(text: str) -> tuple[list[tuple], int]:
    """`map_<reg>.txt` → [(a, b, ux, uy, vx, vy)]，以及格式异常行数。"""
    rows: list[tuple] = []
    bad = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("Connection"):
            continue
        parts = [p.strip() for p in line.partition(":")[2].split(",")]
        if len(parts) != 8:
            bad += 1
            continue
        try:
            rows.append((
                parts[0].upper(), parts[1].upper(),
                int(float(parts[2])), int(float(parts[3])),
                int(float(parts[4])), int(float(parts[5])),
            ))
        except ValueError:
            bad += 1
    return rows, bad


def map_files(layer: dict) -> list[str]:
    """该层带的 `map_*.txt`（排除 `map_image_*`），按记录顺序。"""
    out = []
    src = layer.get("source") or {}
    for item in src.get("files") or []:
        name = str(item.get("name") or "")
        if not name.lower().startswith("map_") or name.lower().startswith(MAP_SKIP):
            continue
        out.append(os.path.join(str(item.get("dir") or ""), name))
    return out


def room_size(room: dict) -> tuple[int, int] | None:
    """房间声明尺寸。优先 `map` 矩形（与 `map_<reg>.txt` 同一套坐标），
    没有就退回显式 `w` / `h`（少数层会直接写）。"""
    rect = room.get("map") or {}
    try:
        w, h = int(rect.get("w") or 0), int(rect.get("h") or 0)
    except (TypeError, ValueError):
        w = h = 0
    if w > 0 and h > 0:
        return w, h
    try:
        w, h = int(room.get("w") or 0), int(room.get("h") or 0)
    except (TypeError, ValueError):
        return None
    return (w, h) if w > 0 and h > 0 else None


# --------------------------------------------------------------------- 单区

def scan_region(code: str) -> dict:
    path = os.path.join(paths.data_dir(), f"{code}.json")
    with io.open(path, encoding="utf-8") as fh:
        data = json.load(fh)

    size: dict[str, tuple[int, int]] = {}
    world: dict[str, tuple[float, float]] = {}
    names: set[str] = set()
    exit_pairs: set[tuple[str, str]] = set()
    files: list[str] = []
    for layer in data.get("layers") or []:
        for room in layer.get("rooms") or []:
            name = str(room.get("name") or "").upper()
            if not name:
                continue
            names.add(name)
            wr = room.get("world")
            if isinstance(wr, (list, tuple)) and len(wr) >= 4:
                try:
                    world[name] = ((float(wr[0]) + float(wr[2])) / 2.0,
                                   (float(wr[1]) + float(wr[3])) / 2.0)
                except (TypeError, ValueError):
                    pass
            got = room_size(room)
            if got:
                size[name] = got
            for ex in room.get("exits") or []:
                if not isinstance(ex, dict):
                    continue
                to = str(ex.get("to") or "").upper()
                if to:
                    exit_pairs.add(tuple(sorted((name, to))))
        files.extend(map_files(layer))

    rows = 0
    bad_rows = 0
    pairs: set[tuple[str, str]] = set()
    outside = 0
    nosize = 0
    oob = 0
    ties = 0
    tie_soft = 0
    checked = 0
    agree = agree_n = 0
    seen_paths = set()

    for fp in files:
        if fp in seen_paths or not os.path.isfile(fp):
            continue
        seen_paths.add(fp)
        with io.open(fp, encoding="utf-8", errors="ignore") as fh:
            got, bad = parse_connection_rows(fh.read())
        rows += len(got)
        bad_rows += bad
        for a, b, ux, uy, vx, vy in got:
            key = tuple(sorted((a, b)))
            if a not in names or b not in names:
                outside += 1
                continue
            pairs.add(key)
            if a not in size or b not in size:
                nosize += 1
                continue
            wa, ha = size[a]
            wb, hb = size[b]
            if not (0 <= ux <= wa and 0 <= uy <= ha and 0 <= vx <= wb and 0 <= vy <= hb):
                oob += 1
                continue
            checked += 1
            res = [
                ux + wb - vx,
                wa - ux + vx,
                ha - uy + vy,
                uy + hb - vy,
            ]
            order = sorted(range(4), key=lambda i: res[i])
            margin = res[order[1]] - res[order[0]]
            if margin <= TIE_EPS:
                ties += 1
            if margin <= 2 * TIE_EPS:
                tie_soft += 1
            # 表说 B 在哪一侧 vs 作者画的房间位置（map 行前四个数）说 B 在哪一侧。
            # 两者差得多 = 这张地图本来就自相矛盾，`quad` 在那样的区不能当尺子用。
            pa, pb = world.get(a), world.get(b)
            if pa and pb:
                agree_n += 1
                dx = pb[0] - pa[0]
                dy = pb[1] - pa[1]
                # map 行是 y 向上；表侧的 idx 也是 y 向上（2=上 3=下）
                ms = ("R" if dx > 0 else "L") if abs(dx) >= abs(dy) else ("U" if dy > 0 else "D")
                if ms == "LRUD"[order[0]]:
                    agree += 1

    matched = len(pairs & exit_pairs)
    return {
        "code": code,
        "rooms": len(names),
        "sized": len(size),
        "exit_pairs": len(exit_pairs),
        "rows": rows,
        "bad_rows": bad_rows,
        "pairs": len(pairs),
        "matched": matched,
        "coverage": round(100.0 * matched / len(exit_pairs), 1) if exit_pairs else 0.0,
        "outside": outside,
        "nosize": nosize,
        "oob": oob,
        "ties": ties,
        "ties_soft": tie_soft,
        "checked": checked,
        "files": len(seen_paths),
        "usable": round(100.0 * (checked - ties) / len(pairs), 1) if pairs else 0.0,
        "agree": round(100.0 * agree / agree_n, 1) if agree_n else None,
        "agree_n": agree_n,
        "no_table": not pairs,
    }


def all_codes() -> list[str]:
    out = []
    for fp in sorted(glob.glob(os.path.join(paths.data_dir(), "*.json"))):
        code = os.path.basename(fp)[:-5]
        if code.startswith("_"):
            continue
        out.append(code.upper())
    return out


# --------------------------------------------------------------------- 输出

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="连接表覆盖率体检（只读）")
    ap.add_argument("regions", nargs="*", help="只查这些区（默认全部）")
    ap.add_argument("--json", dest="json_out", default="", help="把明细写成 JSON")
    ap.add_argument("--min-coverage", type=float, default=0.0,
                    help="只打印覆盖率低于该值的区")
    ap.add_argument("--fail-under", type=float, default=None,
                    help="有区低于该覆盖率就返回 1（默认不判）")
    ap.add_argument("--top", type=int, default=0, help="最差 N 个区优先打印")
    args = ap.parse_args(argv)

    codes = [c.upper() for c in args.regions] or all_codes()
    report = {}
    for code in codes:
        if not os.path.isfile(os.path.join(paths.data_dir(), f"{code}.json")):
            print(f"跳过 {code}：没有 region_data/{code}.json")
            continue
        report[code] = scan_region(code)

    rows = [r for r in report.values()]
    rows.sort(key=lambda r: (r["coverage"], -r["exit_pairs"]))

    shown = [r for r in rows if r["coverage"] < args.min_coverage] if args.min_coverage else rows
    if args.top:
        shown = shown[: args.top]

    print(f"{'区':<6}{'房间':>5}{'出口对':>6}{'表行':>6}{'有效对':>7}{'命中':>6}"
          f"{'覆盖%':>7}{'越界':>5}{'平票':>5}{'自洽%':>7}{'区外':>5}{'文件':>5}")
    print("-" * 74)
    for r in shown:
        print(f"{r['code']:<6}{r['rooms']:>5}{r['exit_pairs']:>6}{r['rows']:>6}"
              f"{r['pairs']:>7}{r['matched']:>6}{r['coverage']:>7.1f}"
              f"{r['oob']:>5}{r['ties']:>5}"
              f"{(('%6.1f' % r['agree']) if r['agree'] is not None else '     —'):>7}"
              f"{r['outside']:>5}{r['files']:>5}")

    has = [r for r in rows if not r["no_table"]]
    no_table = [r["code"] for r in rows if r["no_table"]]
    if has:
        pairs = sum(r["pairs"] for r in has)
        matched = sum(r["matched"] for r in has)
        exits = sum(r["exit_pairs"] for r in has)
        covs = sorted(r["coverage"] for r in has)
        mid = covs[len(covs) // 2]
        print("-" * 74)
        print(f"合计 {len(rows)} 区：有表 {len(has)}、无表 {len(no_table)}"
              f"（{', '.join(no_table) if no_table else '—'}）")
        print(f"边覆盖：命中 {matched}/{exits} = {100.0 * matched / exits:.1f}%"
              f"　中位 {mid:.1f}%　≥80% 的区 {sum(1 for c in covs if c >= 80)}/{len(has)}")
        print(f"可信度：越界 {sum(r['oob'] for r in has)}/{pairs}"
              f"（{100.0 * sum(r['oob'] for r in has) / max(pairs, 1):.1f}%）"
              f"　平票 {sum(r['ties'] for r in has)}"
              f"（{100.0 * sum(r['ties'] for r in has) / max(pairs, 1):.1f}%）"
              f"　无尺寸 {sum(r['nosize'] for r in has)}"
              f"　区外引用 {sum(r['outside'] for r in has)}"
              f"　坏行 {sum(r['bad_rows'] for r in has)}")
        ag = [r for r in has if r["agree"] is not None]
        if ag:
            weak = sorted((r["agree"], r["code"]) for r in ag)
            print(f"表↔作者地图自洽：中位 {sorted(r['agree'] for r in ag)[len(ag) // 2]:.1f}%"
                  f"　<75% 的区 {sum(1 for r in ag if r['agree'] < 75)}/{len(ag)}"
                  f"（这些区的 quad 尺子不可全信）")
            print("  最不自洽：" + "、".join(f"{c} {v:.0f}%" for v, c in weak[:6]))

    if args.json_out:
        payload = {
            "schema": 1,
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tie_eps": TIE_EPS,
            "regions": report,
        }
        out = args.json_out if os.path.isabs(args.json_out) else os.path.join(ROOT, args.json_out)
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with io.open(out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"明细已写入 {out}")

    if args.fail_under is not None:
        bad = [r["code"] for r in has if r["coverage"] < args.fail_under]
        if bad:
            print(f"未达标（<{args.fail_under}%）：{', '.join(bad)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
