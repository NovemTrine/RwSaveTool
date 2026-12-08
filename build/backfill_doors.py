"""P1 · 回填门格：给现有 `region_data/*.json` 补 `exits[].dc / dcState`。

为什么单独一个脚本、不重导
--------------------------
`recompute_exits.py` 那套要重新扫一遍模组目录（还得模组还在、路径还对）。而
`Connection:` 的位置和路径**已经记在每层的 `source.files` 里**了 —— 直接照着读，
既不用开游戏、也不用重导，120 个区几秒钟改完，风险小得多。

导入器已经同步支持这件事（`mod_importer.attach_map_doors`），所以两条路结果一致：
以后重导也会有 `dc`，这次只是把存量补齐。

它写什么
--------
只往 `exits[]` 上加两个可选键（见 `mod_importer` 的注释）：
    "dc": [x, y]       表里的门格，y 已翻成本项目的「向下」
    "dcState": "valid" | "hint"
不删、不改任何既有字段；不动的区（无表 / 无出口）字节级不变。

用法
----
    .venv/Scripts/python.exe build/backfill_doors.py             # 只报告（默认）
    .venv/Scripts/python.exe build/backfill_doors.py --apply     # 真写（先自动备份 zip）
    .venv/Scripts/python.exe build/backfill_doors.py FR GW --apply
"""
from __future__ import annotations

import argparse
import glob
import io
import json
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import mod_importer, paths          # noqa: E402


def region_files(codes: list[str]) -> list[str]:
    out = []
    for fp in sorted(glob.glob(os.path.join(paths.data_dir(), "*.json"))):
        code = os.path.basename(fp)[:-5].upper()
        if code.startswith("_"):
            continue
        if codes and code not in codes:
            continue
        out.append(fp)
    return out


def backup(paths_: list[str]) -> str:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join(ROOT, "build", "_backup")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"region_data_doors_{stamp}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths_:
            zf.write(p, os.path.join("region_data", os.path.basename(p)))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回填 map 连接表的门格（只加可选键）")
    ap.add_argument("regions", nargs="*", help="只处理这些区（默认全部）")
    ap.add_argument("--apply", action="store_true", help="真写（默认只报告）")
    ap.add_argument("--no-backup", action="store_true", help="跳过 zip 备份（不推荐）")
    args = ap.parse_args(argv)

    codes = [c.upper() for c in args.regions]
    files = region_files(codes)
    if not files:
        print("没有可处理的区域")
        return 1

    if args.apply and not args.no_backup:
        print(f"备份 → {backup(files)}")

    print(f"{'区':<6}{'层':>4}{'行':>7}{'边':>6}{'valid':>7}{'hint':>6}{'无出口':>7}{'冲突':>5}")
    print("-" * 52)
    totals = {"layers": 0, "rows": 0, "pairs": 0, "valid": 0, "hint": 0,
              "noExit": 0, "conflict": 0, "badRows": 0}
    touched = 0
    for fp in files:
        code = os.path.basename(fp)[:-5]
        with io.open(fp, encoding="utf-8") as fh:
            data = json.load(fh)
        layers = data.get("layers") or []
        if not layers:
            continue
        before = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        dirs_list = [((layer.get("source") or {}).get("roomsDirs") or None) for layer in layers]
        stats = mod_importer.attach_map_doors(layers, dirs_list)
        for k in totals:
            totals[k] += stats.get(k, 0)
        if not stats.get("layers"):
            continue
        print(f"{code:<6}{stats['layers']:>4}{stats['rows']:>7}{stats['pairs']:>6}"
              f"{stats['valid']:>7}{stats['hint']:>6}{stats['noExit']:>7}{stats['conflict']:>5}")
        after = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if after == before:
            continue
        touched += 1
        if args.apply:
            with io.open(fp, "w", encoding="utf-8", newline="") as fh:
                json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))

    print("-" * 52)
    print(f"合计：{totals['layers']} 层 / {totals['rows']} 行 / {totals['pairs']} 条边"
          f"　valid {totals['valid']}　hint {totals['hint']}"
          f"　无出口 {totals['noExit']}　冲突 {totals['conflict']}"
          f"　坏行 {totals['badRows']}")
    print(f"{'已写入' if args.apply else '未写入（加 --apply 生效）'}：{touched} 个区有变化")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
