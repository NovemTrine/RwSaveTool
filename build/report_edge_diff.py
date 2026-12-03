"""A-01 前置：**边差集报告**（只读，不改任何数据）。

为什么要有这个脚本
------------------
`region_data` 里一个区域是多层的（官方 base / Downpour / Watcher / 若干模组），
同一间房会在好几层里各出现一次。**多层怎么合成一张图，现在有两套实现，而且不一致**：

| 位置 | 现在怎么做 |
|---|---|
| 前端 `rw_gui.html` `regionRoomSets()` | **并集**：所有层的 `neighbors` 累加进同一个列表 |
| 后端 `core/regmap/model.py` `_merge_layers()` | **字段级非空覆盖**：按 `order` 升序，高层非空字段盖低层 |

并集会把互相冲突的边同时留下（过连），覆盖会丢掉「高层只写了半条记录」的信息。
两种都有代价，所以 A-01 不能凭直觉选，得先把差集量出来。

本脚本对每个区域算出三种口径，并两两比对：

  union    —— 所有参与层 neighbors 求并集（= 前端现状）
  overlay  —— 字段级非空覆盖（= 后端现状）
  replace  —— 整条替换：高层有这条房间记录就整条顶掉低层（= 设计稿草案）

判定「参与层」与产品同口径：跳过 `mapOnly`（有底图但没有 world 文件）的层。

用法
----
    .venv/Scripts/python.exe build/report_edge_diff.py                  # 全部区域，只打摘要
    .venv/Scripts/python.exe build/report_edge_diff.py GW SB CC SH UW   # 指定区域，打明细
    .venv/Scripts/python.exe build/report_edge_diff.py --detail GW      # 同上
    .venv/Scripts/python.exe build/report_edge_diff.py --json out.json  # 另存完整结果

产物默认写入 `build/_shots/edge_diff.json`（已 gitignore，不进仓库）。

**这个脚本不改 `region_data`、不写 `_REGMA_RENDER_V`、不碰缓存**；
它只是给「哪种合成口径是对的」提供证据。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
REGION_DIR = os.path.join(ROOT, "region_data")


# --------------------------------------------------------------------------
# 读取
# --------------------------------------------------------------------------
def region_files() -> list[str]:
    out = []
    for path in sorted(glob.glob(os.path.join(REGION_DIR, "*.json"))):
        name = os.path.basename(path)
        if name.startswith("_"):          # _sources.json 等旁挂文件
            continue
        out.append(path)
    return out


def active_layers(data: dict) -> list[dict]:
    """参与合成的层：跳过 mapOnly（与前端 `usableLayers()`、后端 `_layer_kept()` 同口径）。

    按 `order` 升序；`order` 相同的（模组全是同一个值）保持 `layers` 数组原序，
    也就是导入时的来源顺序（模组 id 的 ASCII 序）——**这是唯一可复现的仲裁依据**。
    """
    layers = [l for l in data.get("layers") or [] if not l.get("mapOnly")]
    return sorted(layers, key=lambda l: (l.get("order") or 0))


def room_map(layer: dict) -> dict[str, dict]:
    out = {}
    for room in layer.get("rooms") or []:
        name = str(room.get("name") or "").strip().upper()
        if name:
            out[name] = room
    return out


# --------------------------------------------------------------------------
# 三种合成口径
# --------------------------------------------------------------------------
def build_union(layers: list[dict]) -> dict[str, dict]:
    """并集：房间取并，`neighbors` 累加去重（= 前端现状）。"""
    out: dict[str, dict] = {}
    for layer in layers:
        for name, room in room_map(layer).items():
            slot = out.setdefault(name, {"neighbors": set(), "layers": []})
            slot["layers"].append(layer.get("id"))
            for nb in room.get("neighbors") or []:
                slot["neighbors"].add(str(nb).strip().upper())
    return out


def build_overlay(layers: list[dict]) -> dict[str, dict]:
    """字段级非空覆盖（= 后端 `_field_merge()` 现状）。"""
    out: dict[str, dict] = {}
    for layer in layers:
        for name, room in room_map(layer).items():
            slot = out.setdefault(name, {"neighbors": set(), "layers": []})
            slot["layers"].append(layer.get("id"))
            nbr = [str(nb).strip().upper() for nb in (room.get("neighbors") or [])]
            if nbr:                        # 非空才覆盖：高层没写 EXITS 就不清空低层
                slot["neighbors"] = set(nbr)
    return out


def build_replace(layers: list[dict]) -> dict[str, dict]:
    """整条替换（= 设计稿草案）：高层有这条房间记录，就整条顶掉低层。"""
    out: dict[str, dict] = {}
    for layer in layers:
        for name, room in room_map(layer).items():
            out[name] = {
                "neighbors": {str(nb).strip().upper() for nb in (room.get("neighbors") or [])},
                "layers": [layer.get("id")],
            }
    return out


# --------------------------------------------------------------------------
# 度量
# --------------------------------------------------------------------------
def undirected_edges(table: dict[str, dict], names: set[str]) -> set[tuple[str, str]]:
    """把 `neighbors` 对称化去重成无向边集合；只保留两端都在本区的边。

    跨区边（通向邻区房间）不计入差集比较：两端不齐，比了也没意义。
    """
    edges = set()
    for name, slot in table.items():
        if name not in names:
            continue
        for nb in slot["neighbors"]:
            if nb == name or nb not in names:
                continue
            edges.add((name, nb) if name < nb else (nb, name))
    return edges


def isolated(table: dict[str, dict], names: set[str], edges: set[tuple[str, str]]) -> list[str]:
    """度数为 0 的房间（孤岛）。并集口径下孤岛最少，但少不代表对。"""
    deg = {n: 0 for n in names}
    for a, b in edges:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    return sorted(n for n in names if deg.get(n, 0) == 0)


def gate_index(rows: list[dict], files: list[str]) -> dict:
    """跨区门节点的双向挂接体检。

    跨区边不是「A 区的房间直接连 B 区的房间」，而是两边各自连到同一个 `GATE_XX_YY` 节点。
    所以「门能不能走过去」= 两侧都有房间连着它。只挂一侧，闭包就在这儿断掉，
    而且断得很安静（房间数照样对，只是再也走不到对面）。

    分类：
      ok        ≥2 侧有房间连着 —— 正常
      one_side  只有 1 侧有房间连着。若对端区域没导入 → `peer_absent`（正常，走不到是因为没装）；
                对端区域在 → `broken`（真断点）
      orphan    门节点存在但两侧都没有房间连它 —— 谁也用不上
    """
    per_gate: dict[str, dict[str, set]] = defaultdict(dict)
    for path in files:
        code = os.path.basename(path)[:-5]
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        for layer in active_layers(data):
            for room in layer.get("rooms") or []:
                name = str(room.get("name") or "").strip().upper()
                if not name.startswith("GATE_"):
                    continue
                # 只记「连到门的房间」，门连门不算
                peers = {str(nb).strip().upper() for nb in (room.get("neighbors") or [])
                         if not str(nb).strip().upper().startswith("GATE_")}
                per_gate[name].setdefault(code, set()).update(peers)

    present = {os.path.basename(p)[:-5].upper() for p in files}
    buckets = {"ok": [], "broken": [], "peer_absent": [], "orphan": []}
    for gate, sides in sorted(per_gate.items()):
        live = {k: sorted(v) for k, v in sides.items() if v}
        ends = [p for p in gate.split("_")[1:] if p]
        if len(live) >= 2:
            buckets["ok"].append({"gate": gate, "sides": live})
        elif len(live) == 1:
            region = next(iter(live))
            # 对端区在不在：按门名的两段找，任一段有区域文件就算「该在」
            peers_present = [e for e in ends if e in present]
            item = {"gate": gate, "sides": live, "peerRegions": peers_present or ends}
            if len(peers_present) >= 2:
                buckets["broken"].append(item)
            else:
                buckets["peer_absent"].append(item)
        else:
            buckets["orphan"].append({"gate": gate, "sides": sides})

    return {
        "total": len(per_gate),
        "counts": {k: len(v) for k, v in buckets.items()},
        "broken": buckets["broken"],
        "orphan": [{"gate": i["gate"],
                    "sides": {k: sorted(v) for k, v in i["sides"].items()}}
                   for i in buckets["orphan"]],
        "peerAbsent": buckets["peer_absent"],
    }


def compare(a: set, b: set) -> dict:
    return {
        "only_a": sorted(a - b),
        "only_b": sorted(b - a),
        "same": len(a & b),
        "only_a_count": len(a - b),
        "only_b_count": len(b - a),
    }


def analyse(path: str) -> dict:
    code = os.path.basename(path)[:-5]
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    layers = active_layers(data)
    names = {n for layer in layers for n in room_map(layer)}
    if not names:
        return {"code": code, "skip": "没有参与层或没有房间"}

    tables = {
        "union": build_union(layers),
        "overlay": build_overlay(layers),
        "replace": build_replace(layers),
    }
    edges = {k: undirected_edges(v, names) for k, v in tables.items()}
    iso = {k: isolated(v, names, edges[k]) for k, v in tables.items()}

    dup = sum(1 for n in names if len(tables["union"][n]["layers"]) > 1)
    # 高层写了房间记录、但没写 neighbors 的（整条替换会把它们变孤岛）
    top_silent = []
    for name in names:
        owners = [l for l in layers if name in room_map(l)]
        if len(owners) < 2:
            continue
        top = room_map(owners[-1]).get(name) or {}
        if not (top.get("neighbors") or []):
            top_silent.append({"room": name, "top": owners[-1].get("id"),
                               "layers": [l.get("id") for l in owners]})

    return {
        "code": code,
        "layerCount": len(layers),
        "layers": [{"id": l.get("id"), "order": l.get("order"),
                    "rooms": len(room_map(l)), "kind": l.get("kind")} for l in layers],
        "rooms": len(names),
        "dupRooms": dup,
        "edges": {k: len(v) for k, v in edges.items()},
        "isolated": {k: len(v) for k, v in iso.items()},
        "isolatedRooms": {k: v[:20] for k, v in iso.items()},
        "topSilent": top_silent,
        "union_vs_overlay": compare(edges["union"], edges["overlay"]),
        "union_vs_replace": compare(edges["union"], edges["replace"]),
        "overlay_vs_replace": compare(edges["overlay"], edges["replace"]),
    }


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------
def print_summary(rows: list[dict], top: int) -> None:
    rows = [r for r in rows if not r.get("skip")]
    rows.sort(key=lambda r: -r["union_vs_overlay"]["only_a_count"])

    print("=" * 78)
    print("边差集报告 · union(前端现状) vs overlay(后端现状) vs replace(草案)")
    print("=" * 78)
    print(f"{'区':6s} {'层':>3s} {'房':>5s} {'重房':>5s} "
          f"{'边union':>8s} {'边ovl':>7s} {'边repl':>7s} "
          f"{'差U-O':>6s} {'孤岛U':>6s} {'孤岛O':>6s} {'孤岛R':>6s}")
    for r in rows:
        print(f"{r['code']:6s} {r['layerCount']:3d} {r['rooms']:5d} {r['dupRooms']:5d} "
              f"{r['edges']['union']:8d} {r['edges']['overlay']:7d} {r['edges']['replace']:7d} "
              f"{r['union_vs_overlay']['only_a_count']:6d} "
              f"{r['isolated']['union']:6d} {r['isolated']['overlay']:6d} {r['isolated']['replace']:6d}")

    tot = {k: sum(r["edges"][k] for r in rows) for k in ("union", "overlay", "replace")}
    iso = {k: sum(r["isolated"][k] for r in rows) for k in ("union", "overlay", "replace")}
    silent = sum(len(r["topSilent"]) for r in rows)
    print("-" * 78)
    print(f"合计 {len(rows)} 区：边 union {tot['union']} / overlay {tot['overlay']} / replace {tot['replace']}；"
          f"孤岛 {iso['union']} / {iso['overlay']} / {iso['replace']}")
    print(f"「高层写了房间但没写 EXITS」的房间：{silent} 间（整条替换会让它们全变孤岛）")
    print()
    print(f"差得最多的 {min(top, len(rows))} 个区（union 比 overlay 多出来的边）：")
    for r in rows[:top]:
        d = r["union_vs_overlay"]
        print(f"  {r['code']:6s} 多 {d['only_a_count']:4d} 条  union 才有 / "
              f"{d['only_b_count']:3d} 条 overlay 才有   孤岛 {r['isolated']['union']} → {r['isolated']['overlay']}")


def print_gates(gates: dict) -> None:
    c = gates["counts"]
    print()
    print("=" * 78)
    print("跨区门体检（门 = 两侧各自连到同一个 GATE_XX_YY 节点）")
    print("=" * 78)
    print(f"门节点 {gates['total']} 座：两侧都通 {c['ok']} / "
          f"对端区域未导入 {c['peer_absent']} / **真断点 {c['broken']}** / 两侧都空 {c['orphan']}")

    if gates["broken"]:
        print()
        print("真断点（对端区域在，但那一侧没有房间连到门 → 闭包会在这儿断）：")
        for item in gates["broken"]:
            print(f"  {item['gate']:18s} 有人连的一侧 {item['sides']}  区域 {item['peerRegions']}")

    if gates["orphan"]:
        print()
        print(f"两侧都空的孤儿门（{len(gates['orphan'])} 座）："
              f"{', '.join(i['gate'] for i in gates['orphan'][:12])}")


def print_detail(row: dict) -> None:
    print()
    print("=" * 78)
    print(f"[{row['code']}] 层序（自低到高）")
    print("=" * 78)
    for l in row["layers"]:
        print(f"  order={l['order']!s:5s} {str(l['kind']):9s} {str(l['id']):30s} rooms={l['rooms']}")
    print(f"  房间 {row['rooms']}，跨层同名 {row['dupRooms']}")

    for label, key in (("union vs overlay（前端现状 vs 后端现状）", "union_vs_overlay"),
                       ("union vs replace（草案整条替换）", "union_vs_replace")):
        d = row[key]
        print()
        print(f"  {label}：union 多 {d['only_a_count']} / 对方多 {d['only_b_count']} / 相同 {d['same']}")
        for a, b in d["only_a"][:8]:
            print(f"    union 才有  {a} — {b}")
        for a, b in d["only_b"][:8]:
            print(f"    对方才有    {a} — {b}")

    if row["topSilent"]:
        print()
        print(f"  高层没写 EXITS 的房间（{len(row['topSilent'])} 间，仅列前 6）：")
        for item in row["topSilent"][:6]:
            print(f"    {item['room']:22s} 最高层 {item['top']}（共 {len(item['layers'])} 层）")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A-01 边差集报告（只读）")
    ap.add_argument("regions", nargs="*", help="区域代码（如 GW SB CC）；不给就是全部")
    ap.add_argument("--detail", nargs="*", metavar="REG", help="额外打印这些区域的明细")
    ap.add_argument("--top", type=int, default=10, help="摘要里列出差得最多的几个区（默认 10）")
    ap.add_argument("--json", default=os.path.join(SHOTS, "edge_diff.json"),
                    help="完整结果写到哪（默认 build/_shots/edge_diff.json）")
    args = ap.parse_args(argv)

    files = region_files()
    if args.regions:
        want = {r.upper() for r in args.regions}
        files = [p for p in files if os.path.basename(p)[:-5].upper() in want]
    if not files:
        print("没有匹配的区域。")
        return 1

    rows = [analyse(p) for p in files]
    skipped = [r for r in rows if r.get("skip")]
    rows = [r for r in rows if not r.get("skip")]

    print_summary(rows, args.top)

    gates = gate_index(rows, files)
    print_gates(gates)

    detail_codes = {r.upper() for r in (args.detail or [])}
    if args.regions and not args.detail:
        detail_codes = {r["code"].upper() for r in rows} if len(rows) <= 5 else set()
    for row in rows:
        if row["code"].upper() in detail_codes:
            print_detail(row)

    if skipped:
        print()
        print(f"跳过 {len(skipped)} 个：{', '.join(r['code'] + '(' + r['skip'] + ')' for r in skipped)}")

    if args.json:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"regions": rows, "skipped": skipped, "gates": gates},
                      fh, ensure_ascii=False, indent=1)
        print()
        print(f"完整结果 → {os.path.relpath(args.json, ROOT)}（{len(rows)} 个区域 + {gates['total']} 座门）")

    return 0


if __name__ == "__main__":
    sys.exit(main())
