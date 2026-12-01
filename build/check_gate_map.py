"""全库扫一遍：每个区域在「白猫 + 默认筛选」下能不能把大门贴上去。

判据（不满足即 exit 1）：
  1. 布局不抛异常；
  2. 图上的门节点数 = 装进来的门数（`gates_off` 之外的门都挂上了）；
  3. 门节点的 `isolated` 全是 False（孤岛会被摆到停车场，这就是不能上图的那种）；
  4. `rooms = rooms_total − Σdropped − missing` 恒等式成立；
  5. 门账平：`声明 = 图中 + 无连线 + 缺 txt`（少一项就有一座门凭空消失）。

没上图的门会按原因分类打印，清单写到 `build/_shots/gate_gaps.json`：
    · no_link        有 txt，但区内没有连线指向它（另一端在别的区，硬画会变孤岛）
    · no_txt_both    缺 txt，但两端区域都已导入 —— 模组没给资产，值得盯
    · no_txt_external 缺 txt，对端区域没导入（门外区域，属于正常）
    · no_txt_none    缺 txt，两端都没导入

    python build/check_gate_map.py            # 全库，约 2–3 分钟
    python build/check_gate_map.py --list     # 额外逐条打印每座没上图的门
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import bridge                        # noqa: E402
from core.regmap import adapter                # noqa: E402

FAILS = []
GAPS = []          # 没上图的门：(code, name, reason)。W-07 要的「缺口清单 + 原因分类」
SHOTS = os.path.join(ROOT, "build", "_shots")
WANT_LIST = "--list" in sys.argv

# 原因分类的口径：
#   no_link        有房间 txt，但本区内没有任何一条出口连线指向它 —— 另一端在别的区域，
#                  硬画会被布局当孤岛塞进「停车场」，整张图被拉宽（见 model.py:665 那段注释）
#   no_txt_*       连房间 txt 都找不到（模组只在 world 里登了名字）。再按门名 `GATE_A_B`
#                  的两端是否已导入细分：两端都装进来了却仍缺资产，和「门外区域」不是一回事
REASON_ZH = {
    "no_link": "有 txt 但区内无连线（另一端在别的区）",
    "no_txt_both": "缺 txt：两端区域都已导入",
    "no_txt_external": "缺 txt：对端区域未导入（门外区域）",
    "no_txt_none": "缺 txt：两端都没导入",
    "no_txt_odd": "缺 txt：名字不合 GATE_X_Y",
}
GATE_NAME = re.compile(r"^GATE_([A-Z0-9]+)_([A-Z0-9]+)$")


def imported_codes() -> set:
    """本机已导入的区域代码（`region_data/<CODE>.json`），用来判断门的对端在不在。"""
    out = set()
    for path in glob.glob(os.path.join(ROOT, "region_data", "*.json")):
        code = os.path.splitext(os.path.basename(path))[0]
        if not code.startswith("_"):
            out.add(code.upper())
    return out


def classify(name: str, reason: str, have: set) -> str:
    if reason == "no_link":
        return "no_link"
    m = GATE_NAME.match(str(name).upper())
    if not m:
        return "no_txt_odd"
    known = sum(1 for side in m.groups() if side in have)
    return {2: "no_txt_both", 1: "no_txt_external", 0: "no_txt_none"}[known]


def check(ok, msg):
    if not ok:
        FAILS.append(msg)
        print("  ✗ " + msg)


def main() -> int:
    rows = []
    t0 = time.time()
    for path in sorted(glob.glob(os.path.join(ROOT, "region_data", "*.json"))):
        code = os.path.splitext(os.path.basename(path))[0]
        if code.startswith("_"):
            continue
        flt = bridge._regmap_filters(code, "White")
        try:
            reg = adapter.load_rooms(code, "White", flt)
        except Exception as exc:               # noqa: BLE001
            check(False, "%s 装配失败：%s" % (code, exc))
            continue
        gates = [r for r in reg["rooms"] if r.is_gate]
        for nm in reg["gates_off"]:
            GAPS.append({"code": code, "name": nm, "reason": "no_link"})
        for nm in reg.get("gates_missing") or []:
            GAPS.append({"code": code, "name": nm, "reason": "no_txt"})
        lhs = len(reg["rooms"])
        rhs = reg["rooms_total"] - sum(reg["dropped"].values()) - len(reg["missing"])
        check(lhs == rhs, "%s 房间数不自洽：rooms=%d，total-Σdrop-missing=%d"
              % (code, lhs, rhs))
        # 门账：声明 = 图中 + 无连线 + 缺 txt。少一项就说明有一座门凭空消失。
        # （这条以前没有，`dropped["gate"]` 只是个数字，加错了看不出来。）
        drawn_n = len(gates)
        off_n = len(reg["gates_off"])
        miss_n = len(reg.get("gates_missing") or [])
        check(drawn_n + off_n + miss_n == reg["gates"],
              "%s 门账不平：图中 %d + 无连线 %d + 缺 txt %d ≠ 声明 %d"
              % (code, drawn_n, off_n, miss_n, reg["gates"]))
        if not reg["rooms"]:
            rows.append((code, 0, len(gates), off_n, off_n + miss_n, 0.0))
            continue
        try:
            res = adapter.build(code, "White", {"flt": flt}, prepare=False)
        except Exception as exc:               # noqa: BLE001
            check(False, "%s 布局失败：%s" % (code, exc))
            continue
        nodes = res["nodes"]
        gn = [n for n in nodes if n.get("gate")]
        check(len(gn) == len(gates),
              "%s 图上门数 %d ≠ 装进来的 %d（gates_off=%r）"
              % (code, len(gn), len(gates), reg["gates_off"]))
        stray = [n["name"] for n in gn if n.get("isolated")]
        check(not stray, "%s 有门被当孤岛摆到停车场：%s" % (code, stray[:4]))
        rows.append((code, len(nodes) - len(gn), len(gn),
                     len(reg["gates_off"]), reg["dropped"].get("gate", 0),
                     res["stats"].get("isolated", 0)))
    print("-" * 72)
    for r in rows:
        # r[3] = 本区没有连线被剔的门；r[4] = `dropped["gate"]`（= 无连线 + 缺 txt），别再相加
        print("%-6s 房间 %3d + 门 %2d = %3d｜没上图的门 %d（无连线 %d / 缺 txt %d）｜孤岛 %d"
              % (r[0], r[1], r[2], r[1] + r[2], r[4], r[3], r[4] - r[3], r[5]))
    tot_room = sum(r[1] for r in rows)
    tot_gate = sum(r[2] for r in rows)
    print("-" * 72)
    print("区域 %d｜房间 %d｜图中门 %d｜没上图的门 %d（无连线 %d / 缺 txt %d）｜耗时 %.1fs"
          % (len(rows), tot_room, tot_gate, sum(r[4] for r in rows),
             sum(r[3] for r in rows), sum(r[4] - r[3] for r in rows),
             time.time() - t0))

    # ---------------- W-07：缺口清单 + 原因分类 ----------------
    have = imported_codes()
    for g in GAPS:
        g["why"] = classify(g["name"], g["reason"], have)
    by_reason: dict[str, list] = {}
    for g in GAPS:
        by_reason.setdefault(g["why"], []).append(g)

    print("-" * 72)
    print("没上图的门按原因分类（已导入区域 %d 个）：" % len(have))
    for why in sorted(by_reason, key=lambda k: (-len(by_reason[k]), k)):
        items = by_reason[why]
        zones = sorted({g["code"] for g in items})
        print("  %-4d %-34s 涉及 %d 区：%s"
              % (len(items), REASON_ZH.get(why, why), len(zones),
                 " ".join(zones[:12]) + (" …" if len(zones) > 12 else "")))
    if WANT_LIST:
        print("-" * 72)
        for g in sorted(GAPS, key=lambda x: (x["why"], x["code"], x["name"])):
            print("  %-6s %-16s %s" % (g["code"], g["name"], g["why"]))

    os.makedirs(SHOTS, exist_ok=True)
    gap_json = os.path.join(SHOTS, "gate_gaps.json")
    with open(gap_json, "w", encoding="utf-8") as fh:
        json.dump({"summary": {k: len(v) for k, v in by_reason.items()},
                   "counts": {"regions": len(rows), "rooms": tot_room,
                              "gates_drawn": tot_gate,
                              "gates_missing": len(GAPS)},
                   "gaps": sorted(GAPS, key=lambda x: (x["why"], x["code"], x["name"]))},
                  fh, ensure_ascii=False, indent=1)
    print("清单已写入 %s" % os.path.relpath(gap_json, ROOT))

    if FAILS:
        print("\n失败 %d 项：" % len(FAILS))
        for m in FAILS:
            print("  - " + m)
        return 1
    print("CHECK OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
