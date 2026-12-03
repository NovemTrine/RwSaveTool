"""把 `CONDITIONAL LINKS` 的四列改写给**已经落盘**的区域数据补上（schema 4 → 5）。

幂等：每次按 `layer.source.files` 里记的 world 文件重算一遍，和现有 `conditionalLinks`
一致就不写。默认只报告，`--write` 才落盘。

用法：
    .venv/Scripts/python.exe build/add_conditional_links.py           # 只报告
    .venv/Scripts/python.exe build/add_conditional_links.py --write   # 真写
"""
from __future__ import annotations

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.mod_importer import parse_conditional  # noqa: E402
from core.region_store import SCHEMA, _normalize, resolve_links_in_layers  # noqa: E402


def world_files(layer: dict) -> list[str]:
    """这一层读过哪些 world_*.txt（保序：基底在前、modify 覆盖在后）。"""
    src = layer.get("source") or {}
    out: list[str] = []
    for item in src.get("files") or []:
        name = str(item.get("name") or "").lower()
        if not (name.startswith("world_") and name.endswith(".txt")):
            continue
        path = os.path.join(item.get("dir") or src.get("path") or "", item.get("name") or "")
        if os.path.isfile(path) and path not in out:
            out.append(path)
    if out:
        return out
    # 老数据（schema 3 及以前）没有 files[].dir：退回 path / overridePaths 现拼
    cand = [src.get("path")] + list(src.get("overridePaths") or [])
    for d in cand:
        if not d or not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if name.lower().startswith("world_") and name.lower().endswith(".txt"):
                p = os.path.join(d, name)
                if p not in out:
                    out.append(p)
    return out


def links_of(layer: dict) -> list[dict]:
    links: list[dict] = []
    for path in world_files(layer):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                _rooms, part = parse_conditional(fh.read())
        except OSError:
            continue
        links.extend(part)
    # 同一层里 base 与 override 可能都写了同一出口：保留顺序（后写的生效），不去重
    return links


def same(a: list, b: list) -> bool:
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == \
           json.dumps(b, sort_keys=True, ensure_ascii=False)


def main(argv) -> int:
    write = "--write" in argv
    # 先只给指定区域补（P1 只放开 GW）；确认口径后再 `--codes ""` 全库一次性铺开。
    codes = None
    for i, a in enumerate(argv):
        if a == "--codes" and i + 1 < len(argv):
            codes = {c.strip().upper() for c in argv[i + 1].split(",") if c.strip()}
    files = 0
    touched = 0
    total = 0
    for path in sorted(glob.glob(os.path.join(ROOT, "region_data", "*.json"))):
        base = os.path.basename(path)
        if base.startswith("_"):
            continue
        if codes is not None and os.path.splitext(base)[0].upper() not in codes:
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            print("跳过（读不了）：%s %s" % (base, exc))
            continue
        if not isinstance(data, dict):
            continue
        dirty = False
        rows = []
        layers = data.get("layers") or []
        # 先解析出每层的 links（带 `n`，还没有 `exit`），再**统一**换算落点：
        # 换算必须对着「该区所有层合并后的 connections」，单层视角会把跨层的房间判成不存在
        # （`Saint : GW_PA01 : 1 : GATE_GW_FR` 里 GW_PA01 就不在 far_shore 那层）。
        parsed: dict[int, list] = {}
        old_snapshot: dict[int, list] = {}
        for index, layer in enumerate(layers):
            parsed[index] = links_of(layer)
            old_snapshot[index] = list(layer.get("conditionalLinks") or [])
            if parsed[index]:
                layer["conditionalLinks"] = parsed[index]
            else:
                layer.pop("conditionalLinks", None)
        dropped_n = resolve_links_in_layers(layers)
        for index, layer in enumerate(layers):
            links = parsed[index]
            old = old_snapshot[index]
            bad = layer.get("conditionalLinksDropped") or []
            if links:
                rows.append("      %-24s %d 条%s"
                            % (layer.get("id"), len(links),
                               ("，丢弃 %d" % len(bad)) if bad else ""))
            if not same(layer.get("conditionalLinks") or [], old):
                dirty = True
            total += len(links)
        if dropped_n:
            pass                          # 明细已在各层 conditionalLinksDropped 里
        if data.get("schema") != SCHEMA:
            data["schema"] = SCHEMA
            dirty = True
        if rows:
            print("%-8s" % base)
            print("\n".join(rows))
        if dirty:
            files += 1
            touched += 1
            if write:
                data = _normalize(data)
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, path)
    print("\n%s：%d 个文件有变化，全库改写 %d 条（schema %d）"
          % ("已写入" if write else "待写（加 --write 才落盘）", touched, total, SCHEMA))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
