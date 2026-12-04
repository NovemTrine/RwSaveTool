# -*- coding: utf-8 -*-
"""导出对拍用的区域数据 fixture。

为什么要有这个脚本：前端拿到的 `rd` 不是 region_data/*.json 的原样内容 ——
`region_store._decorate()` 会在读取时补上 `enabled` / `mapOnly` / `sourceName` 等
运行时字段，而 domain 层的 `usableLayers()` 正是靠 `enabled` 决定"这个来源算不算数"。
直接读 json 文件会对拍出一个假的差异（全部 layer 被当成未启用）。

所以 fixture 必须走 get_region()，与 RPC 给前端的完全同源。

用法：
    python web/test/fixtures/dump.py            # 全部区域
    python web/test/fixtures/dump.py GW CC SI   # 指定区域
产物：web/test/fixtures/.cache/regions.json（已被 .gitignore 忽略）
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, ROOT)

from core import region_store  # noqa: E402

# 只保留 domain 层真正读取的字段。其余（karma / world / exits / exitNumbering …）
# 一律不带，既缩小体积也保证「对拍比的是同一批输入」。
ROOM_KEYS = ("name", "shelter", "gate", "map", "neighbors", "subregion",
             "exclusive", "hidden", "connections")
LAYER_KEYS = ("id", "label", "order", "sourceName", "enabled", "mapOnly", "rooms", "variants")


def trim_room(room: dict) -> dict:
    out = {}
    for k in ROOM_KEYS:
        if k in room and room[k] not in (None, [], {}, ""):
            out[k] = room[k]
    return out


def trim_layer(layer: dict) -> dict:
    out = {}
    for k in LAYER_KEYS:
        if k == "rooms":
            out[k] = [trim_room(r) for r in (layer.get("rooms") or [])]
        elif k == "variants":
            vs = layer.get("variants") or {}
            out[k] = {
                suf: {"rooms": (v or {}).get("rooms") or {}}
                for suf, v in vs.items()
            }
        elif k in layer and layer[k] is not None:
            out[k] = layer[k]
    links = layer.get("conditionalLinks")
    if links:
        out["conditionalLinks"] = links
    return out


def main() -> int:
    all_codes = [s["code"] for s in region_store.summary()]
    codes = [c.upper() for c in sys.argv[1:]] or all_codes
    out = {}
    missing = []
    for code in codes:
        region = region_store.get_region(code)
        if not region:
            missing.append(code)
            continue
        out[code] = {
            "code": region.get("code") or code,
            "layers": [trim_layer(L) for L in (region.get("layers") or [])],
        }

    dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
    os.makedirs(dest, exist_ok=True)
    path = os.path.join(dest, "regions.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))

    size = os.path.getsize(path)
    print("已导出 %d 个区域 -> %s (%.1f KB)" % (len(out), path, size / 1024.0))
    if missing:
        print("未找到：", ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
