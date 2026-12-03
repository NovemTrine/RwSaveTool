"""schema 5 条件改写的「落点」离线校验（只读，不开窗口，不依赖 WebView2）。

为什么需要它
------------
`CONDITIONAL LINKS` 里的四列行 `角色 : 房间 : N : 目标`，`N` 指的是**本房间第 N 个空口**
（`connections` 里第 N 个 `DISCONNECTED`），不是"第 N 个连接"。导入器曾经按
`connections[N-1]` 落盘，结果改写改到了**另一扇已经连着人的门**上：真实边被顶掉，
真正该接的空口还空着。这类错位不会让"边数"变化，所以只数边的回归抓不到。

三条不变量（都不需要人工提供正确答案，只看数据是否自相矛盾）
----------------------------------------------------------
1. **落点必须是空口**：`to != DISCONNECTED` 的数字型改写，`connections[落点]` 必须是 `null`。
   非空 = 这条改写要拆掉一条游戏里存在的边。
   （`old` 房号型改写**不适用**：它本来就是"替换通往 X 的那扇门"，落点必然非空。）
2. **`N` 与空口数吻合**：同一房间有 k 个空口、k 条数字型改写时，`N` 应恰好是 `1..k`。
3. **落地后两端互相指向**：`A→C` 则 `C→A`。错位会留下单边（A 改指别处，而旧邻居仍指着 A）。
   只看**改写新引入**的单边（先算改写前的基线），否则会把模组原文里本来就单边的边算进来。

已知盲区（脚本会提示，不要当成"全过 = 全对"）
------------------------------------------
* **旧数据没有 `n`**（原文编号）：只能验"落点是不是空口"，验不出"占错了空口"。
* **两边都被改掉的边**会整条消失、不留单边，因此单边数可能少于"实际被顶掉的边数"。
* **门房间**（`GATE_*`）的 `connections` 是跨区合并过的，`N` 与合并后的顺序不一定对得上；
  GW 的两条门改写用的是 `old` 写法，不受影响。将来若遇到门的数字型改写，要按"合并前本区那份"解析。
* `old` 写成 `DISCONNECTED` 的模组占位行没有可定位的槽，只记数、不判红。

用法
----
    .venv/Scripts/python.exe build/check_cond_slots.py            # 按落盘数据校验
    .venv/Scripts/python.exe build/check_cond_slots.py --codes GW # 只看一个区
    .venv/Scripts/python.exe build/check_cond_slots.py --sim      # 预演：按「第 N 个空口」重算落点
    .venv/Scripts/python.exe build/check_cond_slots.py --sim --codes GW
    .venv/Scripts/python.exe build/check_cond_slots.py --verbose  # 逐条列改写
    .venv/Scripts/python.exe build/check_cond_slots.py --file <候选.json>   # 重导前先验候选数据

`--sim` 不改任何文件：它只在内存里按新口径重算落点，用来回答"修好之后还会不会红"。
`--file` 同理（只读），给"改完导入器、还没覆盖落盘数据"这一步用。
默认跳过「来源已熄灭」的层（只记数）；`--all-sources` 连它们一起算。
退出码：0 = 全部通过；1 = 有不变量被违反。

产物： build/_shots/cond_slots_last.json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")

ISSUE_TEXT = {
    "slot-live": "落点不是空口（会顶掉真实边）",
    "slot-mismatch": "落点与 N 对不上",
    "n-oob": "本房没有第 N 个空口",
    "n-dup": "同一房间的 N 重复",
    "old-missing": "old 房号不在 connections 里",
    "old-dup": "old 房号在 connections 里出现多次",
    "old-disconnected": "old=DISCONNECTED，没有可定位的槽（跳过）",
    "asym": "改写后新增单边",
    "room-missing": "改写的房间不在本层",
}

# 模组作者自己的单向写法：改写把 A 指到 B，但 B 那边（它自己的 world 文件里）本来就没指回 A。
# 落点本身是空口、没有顶掉任何真实边，属于**数据源不对称**，不是落点错位。
# 2026-12-03 项目所有者确认：这类由模组作者负责，本工具不修，登记后只提示、不判红。
# 加新条目前先确认三件事：落点是空口、对端确实缺这条边、不是本工具改写造成的。
KNOWN_ONE_WAY = {
    ("GW_4B", "GW_C02_PAST"),         # mod:District4B
}


def _upper(value) -> str:
    return str(value or "").strip().upper()


def room_slots(layer: dict) -> dict:
    """{房号: connections 列表}；只收本层登记过的房间。"""
    out = {}
    for room in layer.get("rooms") or []:
        conns = room.get("connections")
        if conns is None:
            continue                     # 只给地图矩形、没跑过 world 的房间，跳过
        out[_upper(room.get("name"))] = [None if c is None else _upper(c) for c in conns]
    return out


def null_slots(conns: list) -> list:
    return [i for i, c in enumerate(conns) if c is None]


def plan_slot(link: dict, conns: list, sim: bool):
    """这条改写该落在哪个槽 → (slot, 用的编号, 问题码或 None)。

    sim=False：照落盘数据来（有 `n` 用 `n`，没有就把 `exit` 当绝对下标直接信）。
    sim=True ：一律按「第 N 个空口」重算 —— 用来预演修好后的结果。
    """
    if link.get("exit") is None:          # old 房号型
        old = _upper(link.get("old"))
        if old in ("", "DISCONNECTED"):
            # 少数模组写成 `: DISCONNECTED` 当占位，没有可定位的槽：不猜，直接记一笔
            return None, None, "old-disconnected"
        hit = [i for i, c in enumerate(conns) if c == old]
        if not hit:
            return None, old, "old-missing"
        if len(hit) > 1:
            return hit[0], None, "old-dup"
        return hit[0], None, None

    idx = int(link["exit"])
    n = link.get("n")
    if n is not None:                     # 新口径：落盘是真实下标，n 是原文编号
        n = int(n)
        nulls = null_slots(conns)
        if not (1 <= n <= len(nulls)):
            return None, n, "n-oob"
        expect = nulls[n - 1]
        if sim:
            return expect, n, None
        if idx != expect:
            return idx, n, "slot-mismatch"
        return idx, n, None

    if sim:                               # 旧口径：`exit` 是绝对下标，n = exit + 1
        n = idx + 1
        nulls = null_slots(conns)
        if not (1 <= n <= len(nulls)):
            return None, n, "n-oob"
        return nulls[n - 1], n, None
    return idx, idx + 1, None


def apply_links(conns: dict, origin: dict, links: list, sim: bool):
    """把改写落到 `conns` 上（原地改这个副本），返回 (issues, plan)。

    **槽位一律按 `origin`（改写前的快照）解析**：同一房间的多条改写要各自对
    "原文写就时的空口列表"定位，不能"填一个少一个"——`GW_B06_PAST` 两个空口配
    `1`/`2` 就是反例，动态口径会让第二条无口可落。
    """
    issues, plan = [], []
    for link in links:
        room = _upper(link.get("room"))
        to = _upper(link.get("to"))
        if room not in conns:
            issues.append({"kind": "room-missing", "room": room, "to": to})
            continue
        slot, n, bad = plan_slot(link, origin.get(room) or [], sim)
        if bad:
            issues.append({"kind": bad, "room": room, "n": n, "to": to,
                           "conn": origin.get(room)})
            continue
        if slot is None or slot >= len(conns[room]):
            issues.append({"kind": "n-oob", "room": room, "n": n, "to": to,
                           "conn": origin.get(room)})
            continue
        plan.append({"room": room, "slot": slot, "n": n, "to": to,
                     "was": conns[room][slot]})
        conns[room][slot] = None if to == "DISCONNECTED" else to
    return issues, plan


def asym_edges(conns: dict) -> set:
    """A 指向 B，但 B 不指回 A —— 只算两端都在本层的边。"""
    out = set()
    for a, lst in conns.items():
        for b in lst:
            if not b or b == a or b not in conns:
                continue
            if a not in conns[b]:
                out.add((a, b))
    return out


def check_layer(layer: dict, sim: bool, verbose: bool):
    """返回 (issues, 统计)。统计只记数字型改写，用于汇总表。"""
    links = layer.get("conditionalLinks") or []
    if not links:
        return [], {"links": 0, "numeric": 0, "legacy": 0, "skip": 0, "known": 0,
                    "asym0": 0, "asym1": 0}

    conns = room_slots(layer)
    if not conns:
        # 只是"地图矩形 + 改写声明"的骨架层（同内容常在 official: 与 mod: 各存一份）
        return [], {"links": 0, "numeric": 0, "legacy": 0, "skip": 0, "known": 0,
                    "asym0": 0, "asym1": 0}
    before = asym_edges(conns)
    work = {k: list(v) for k, v in conns.items()}

    # 不变量 1 / 2：逐条看落点（要用**改写前**的 connections 判空口）
    issues = []
    numeric = 0
    legacy = 0
    skip = 0
    known = 0
    by_room = {}
    for link in links:
        room = _upper(link.get("room"))
        if room not in conns:
            continue
        if link.get("exit") is None:
            continue                      # old 型不参与不变量 1
        numeric += 1
        if link.get("n") is None:
            legacy += 1                   # 旧数据：没有原文编号，见 main() 的提示
        slot, n, bad = plan_slot(link, conns[room], sim)
        if bad:
            if bad == "old-disconnected":
                skip += 1                 # 模组用 DISCONNECTED 占位，没有可定位的槽
                continue
            item = {"kind": bad, "room": room, "n": n, "to": _upper(link.get("to")),
                    "old": _upper(link.get("old")), "conn": conns[room]}
            if bad == "slot-mismatch":
                nulls = null_slots(conns[room])
                item["slot"] = int(link["exit"])
                item["expect"] = nulls[n - 1] if 1 <= n <= len(nulls) else None
                if item["slot"] < len(conns[room]):
                    item["was"] = conns[room][item["slot"]]
            issues.append(item)
            continue
        if _upper(link.get("to")) != "DISCONNECTED" and conns[room][slot] is not None:
            issues.append({"kind": "slot-live", "room": room, "n": n,
                           "to": _upper(link.get("to")), "conn": conns[room],
                           "slot": slot, "was": conns[room][slot]})
        by_room.setdefault(room, []).append(n)

    # 不变量 2：同房 k 个空口 ↔ N 恰好 1..k
    for room, ns in by_room.items():
        ns = [x for x in ns if x]
        if len(set(ns)) != len(ns):
            issues.append({"kind": "n-dup", "room": room, "n": sorted(ns),
                           "conn": conns[room]})
        k = len(null_slots(conns[room]))
        if ns and max(ns) > k and len(ns) <= k:
            issues.append({"kind": "n-oob", "room": room, "n": sorted(ns),
                           "conn": conns[room]})

    # 不变量 3：落地后新增的单边
    _iss2, plan = apply_links(work, conns, links, sim)
    after = asym_edges(work)
    for edge in sorted(after - before):
        if edge in KNOWN_ONE_WAY:
            known += 1                    # 模组作者自己的单向写法，已登记
            continue
        issues.append({"kind": "asym", "room": edge[0], "to": edge[1]})

    if verbose:
        for item in plan:
            print("      %-14s 槽%d  %-14s %s → %s" %
                  (item["room"], item["slot"], item["n"] or "-",
                   item["was"] or "空", item["to"]))

    return issues, {"links": len(links), "numeric": numeric, "legacy": legacy,
                    "skip": skip, "known": known,
                    "asym0": len(before), "asym1": len(after)}


def main() -> int:
    ap = argparse.ArgumentParser(description="schema 5 条件改写落点校验（只读）")
    ap.add_argument("--codes", default="", help="只看这些区，逗号分隔（默认全部）")
    ap.add_argument("--file", default="", help="只校验这份 JSON（重导前先验候选数据用）")
    ap.add_argument("--sim", action="store_true", help="按「第 N 个空口」重算落点，预演修好后的结果")
    ap.add_argument("--verbose", action="store_true", help="逐条打印改写落点")
    ap.add_argument("--all-sources", action="store_true",
                    help="连「来源已熄灭」的层一起算（默认只报告、不计入失败）")
    args = ap.parse_args()

    codes = {c.strip().upper() for c in args.codes.split(",") if c.strip()}
    off = set()
    try:
        with open(os.path.join(ROOT, "region_data", "_sources.json"), encoding="utf-8") as fh:
            src = json.load(fh)
        items = src.get("sources") if isinstance(src, dict) else src
        off = {str(s.get("id")) for s in (items or []) if not s.get("enabled")}
    except (OSError, ValueError, TypeError):
        off = set()
    if args.file:
        files = [os.path.abspath(args.file)]
    else:
        files = sorted(glob.glob(os.path.join(ROOT, "region_data", "*.json")))
        files = [f for f in files if not os.path.basename(f).startswith("_")]

    mode = "预演（第 N 个空口）" if args.sim else "落盘数据"
    print("== 条件改写落点校验 · %s ==" % mode)

    total_issues = 0
    rows, report = [], {}
    for path in files:
        code = os.path.splitext(os.path.basename(path))[0].upper()
        if codes and code not in codes:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            print("  ! %s 读不了：%s" % (code, exc))
            continue

        seen = set()
        region_issues, stat = [], {"links": 0, "numeric": 0, "asym0": 0, "asym1": 0,
                                   "legacy": 0, "skip": 0, "known": 0, "off": 0}
        for layer in data.get("layers") or []:
            if not layer.get("conditionalLinks"):
                continue
            if args.verbose:
                print("  -- %s / %s" % (code, layer.get("id")))
            issues, one = check_layer(layer, args.sim, args.verbose)
            layer_off = str(layer.get("id") or "") in off
            if layer_off and not args.all_sources:
                stat["off"] += len(issues)
                continue
            for key in ("links", "numeric", "legacy", "skip", "known", "asym0", "asym1"):
                stat[key] += one[key]
            for issue in issues:
                # 同一份改写常被多个层各登记一次（official: 与 mod: 同内容），去重后再报
                sig = (issue["kind"], issue.get("room"),
                       json.dumps(issue.get("n"), sort_keys=True), issue.get("to"))
                if sig in seen:
                    continue
                seen.add(sig)
                issue["layer"] = layer.get("id")
                issue["sourceOff"] = layer_off
                region_issues.append(issue)

        if stat["links"] or region_issues:
            rows.append((code, stat, len(region_issues)))
            report[code] = {"stat": stat, "issues": region_issues}
            total_issues += len(region_issues)

    print()
    print("  %-4s %8s %8s %10s %10s %8s" % ("区", "改写", "数字型", "改写前单边", "改写后单边", "问题"))
    for code, stat, bad in rows:
        print("  %-4s %8d %8d %10d %10d %8s" %
              (code, stat["links"], stat["numeric"], stat["asym0"], stat["asym1"],
               ("%d" % bad) if bad else "✅"))

    off_n = sum(stat.get("off", 0) for _c, stat, _b in rows)
    if off_n:
        print("\n  （另有 %d 处问题出在「来源已熄灭」的层，默认不计入失败；加 --all-sources 可看）"
              % off_n)
    skip_n = sum(stat.get("skip", 0) for _c, stat, _b in rows)
    if skip_n:
        print("  ! %d 条 old 改写写成 `DISCONNECTED`（模组占位写法），没有可定位的槽，已跳过。" % skip_n)
    known_n = sum(stat.get("known", 0) for _c, stat, _b in rows)
    if known_n:
        print("  · %d 条已登记的模组单向写法（%s）：落点是空口，只是对端没指回来，不判红。"
              % (known_n, "、".join("%s→%s" % e for e in sorted(KNOWN_ONE_WAY))))
    legacy_n = sum(stat.get("legacy", 0) for _c, stat, _b in rows)
    if legacy_n:
        print("  ! %d 条数字型改写是旧数据（没有 n 字段）：只能验「落点是不是空口」，"
              "验不出「占错了空口」——重导后才会带上 n。" % legacy_n)

    for code, item in report.items():
        if not item["issues"]:
            continue
        print("\n  %s：" % code)
        for issue in item["issues"]:
            kind = issue["kind"]
            extra = ""
            if kind in ("slot-live", "n-oob", "n-dup"):
                extra = " N=%s 落点=%s 现状=%s" % (
                    issue.get("n"),
                    issue.get("slot", "-"),
                    issue.get("was", "-"))
                extra += "  connections=%s" % json.dumps(issue.get("conn"), ensure_ascii=False)
            elif kind == "slot-mismatch":
                extra = " N=%s 存 exit=%s（应为 %s）  该槽现在=%s  connections=%s" % (
                    issue.get("n"), issue.get("slot"), issue.get("expect"),
                    issue.get("was") or "空",
                    json.dumps(issue.get("conn"), ensure_ascii=False))
            elif kind == "asym":
                extra = " %s → %s（对方没指回来）" % (issue["room"], issue["to"])
            elif kind == "old-missing":
                extra = " old=%s 不在 connections 里" % issue.get("old")
            print("    ❌ %-14s %s%s" % (issue.get("room") or "-", ISSUE_TEXT.get(kind, kind), extra))

    os.makedirs(SHOTS, exist_ok=True)
    out = os.path.join(SHOTS, "cond_slots_last.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"mode": "sim" if args.sim else "raw",
                   "codes": sorted(codes) or "all",
                   "issues": total_issues, "regions": report}, fh,
                  ensure_ascii=False, indent=1)

    print()
    if total_issues:
        print("❌ 共 %d 处问题（明细见 %s）" % (total_issues, os.path.relpath(out, ROOT)))
        print("   修法见《GW条件连接管口错位核查_v1.3.4.md》§10.2；`--sim` 可预演修好后的结果。")
        return 1
    print("✅ 全部通过：落点都是空口、N 与空口数吻合、改写没有新增单边")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
