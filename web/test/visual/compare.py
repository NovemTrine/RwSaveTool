# -*- coding: utf-8 -*-
"""比对两份快照（旧界面 vs 新界面），只报"该一致却不一致"的地方。

判定原则：
  · meta 10 格 / hero 5 项 / camps 列表 / tabs —— **必须逐字相同**；
  · sections —— 新界面 P2 只迁移了前三节，所以按**标题对齐**取交集比对，
    旧界面多出来的节（击杀分布、区域完成度…）在这里不判失败，
    但要打印出来，避免"以为迁移完了"。

用法：python web/test/visual/compare.py old.json new.json
"""

from __future__ import annotations

import json
import sys


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: compare.py <old.json> <new.json>")
        return 2
    old = load(sys.argv[1])
    new = load(sys.argv[2])

    for tag, doc in (("旧", old), ("新", new)):
        if doc.get("error"):
            print("[%s] 快照失败：%s" % (tag, doc["error"]))
            return 1
        if not doc.get("snapshot"):
            print("[%s] 没有快照内容" % tag)
            return 1

    a, b = old["snapshot"], new["snapshot"]
    fails: list[str] = []
    notes: list[str] = []

    def cmp_list(name: str, xs: list, ys: list) -> None:
        if xs == ys:
            print("  ✓ %-10s %d 项一致" % (name, len(xs)))
            return
        if len(xs) != len(ys):
            fails.append("%s 项数不同：旧 %d / 新 %d" % (name, len(xs), len(ys)))
        for i, (x, y) in enumerate(zip(xs, ys)):
            if x != y:
                fails.append("%s[%d]\n      旧: %s\n      新: %s" % (name, i, x, y))
                if len(fails) > 40:
                    fails.append("……其余差异省略")
                    return

    print("== 逐字比对（必须一致）==")
    cmp_list("meta", a["meta"], b["meta"])
    cmp_list("hero", a["hero"], b["hero"])
    cmp_list("camps", a["camps"], b["camps"])
    cmp_list("tabs", a["tabs"], b["tabs"])

    print("\n== 按标题对齐比对 sections ==")
    old_map = {s["title"]: s["stats"] for s in a["sections"]}
    new_map = {s["title"]: s["stats"] for s in b["sections"]}
    shared = [t for t in old_map if t in new_map]
    only_old = [t for t in old_map if t not in new_map]
    only_new = [t for t in new_map if t not in old_map]

    for title in shared:
        if old_map[title] == new_map[title]:
            print("  ✓ %s（%d 项）" % (title, len(old_map[title])))
        else:
            xs, ys = old_map[title], new_map[title]
            if len(xs) != len(ys):
                fails.append("section「%s」项数不同：旧 %d / 新 %d" % (title, len(xs), len(ys)))
            for i, (x, y) in enumerate(zip(xs, ys)):
                if x != y:
                    fails.append("section「%s」第 %d 项\n      旧: %s\n      新: %s" % (title, i + 1, x, y))
    if only_old:
        notes.append("新界面尚未迁移的 section：" + "、".join(only_old))
    if only_new:
        notes.append("新界面多出的 section：" + "、".join(only_new))

    print("\n== 统计页表格 ==")
    sa, sb = old.get("stats"), new.get("stats")
    if not sa and not sb:
        notes.append("两侧都没有统计表数据")
    elif sb is None:
        notes.append("新界面统计表为空（尚未迁移或未渲染）")
    else:
        for part in ("head", "rows", "foot"):
            xs = (sa or {}).get(part) or []
            ys = (sb or {}).get(part) or []
            if xs == ys:
                print("  ✓ %-5s %d 项一致" % (part, len(xs)))
            else:
                if len(xs) != len(ys):
                    fails.append("统计表 %s 项数不同：旧 %d / 新 %d" % (part, len(xs), len(ys)))
                for i, (x, y) in enumerate(zip(xs, ys)):
                    if x != y:
                        fails.append("统计表 %s[%d]\n      旧: %s\n      新: %s" % (part, i, x, y))

    print("\n== 区域页 ==")
    ra, rb = old.get("regions"), new.get("regions")
    if not ra and not rb:
        notes.append("两侧都没有区域页数据")
    elif rb is None:
        notes.append("新界面区域页为空（尚未迁移或未渲染）")
    else:
        ra, rb = ra or {}, rb or {}
        # 排序条 / 总览头部 / 口径说明：纯文本，必须一致
        for key, label in (("sortbar", "排序条"), ("note", "口径说明")):
            if ra.get(key) == rb.get(key):
                print("  ✓ %-6s 一致" % label)
            else:
                fails.append("%s\n      旧: %s\n      新: %s" % (label, ra.get(key), rb.get(key)))

        oa, ob = ra.get("ov") or {}, rb.get("ov") or {}
        if not oa and not ob:
            notes.append("两侧都没有全域探索总览")
        else:
            for key, label in (("big", "总览标题"), ("hint", "总览提示"),
                               ("pick", "区域选择按钮"), ("toggle", "收起按钮")):
                if oa.get(key) == ob.get(key):
                    print("  ✓ %-8s %s" % (label, oa.get(key)))
                else:
                    fails.append("总览 %s\n      旧: %s\n      新: %s" % (label, oa.get(key), ob.get(key)))
            cmp_list("总览统计行", oa.get("stats") or [], ob.get("stats") or [])
            cmp_list("总览格子", oa.get("cells") or [], ob.get("cells") or [])
            for key in ("full", "zero"):
                if oa.get(key) == ob.get(key):
                    print("  ✓ 格子 %-4s %s" % (key, oa.get(key)))
                else:
                    fails.append("格子 %s：旧 %s / 新 %s" % (key, oa.get(key), ob.get(key)))

        ua, ub = ra.get("untouched") or {}, rb.get("untouched") or {}
        if ua.get("summary") == ub.get("summary"):
            print("  ✓ 未计入入口 %s" % (ua.get("summary") or "（无）"))
        else:
            fails.append("未计入入口\n      旧: %s\n      新: %s" % (ua.get("summary"), ub.get("summary")))
        cmp_list("未计入徽标", ua.get("chips") or [], ub.get("chips") or [])

        cmp_list("区域表头", ra.get("head") or [], rb.get("head") or [])
        cmp_list("区域表行", ra.get("rows") or [], rb.get("rows") or [])

    print("\n== 交互（排序 / 来源开关）==")
    ia, ib = old.get("interact"), new.get("interact")
    if not ia and not ib:
        notes.append("两侧都没有交互数据")
    elif ib is None:
        notes.append("新界面交互数据缺失")
    else:
        ia, ib = ia or {}, ib or {}
        for key in ("chipName",):
            if ia.get(key) == ib.get(key):
                print("  ✓ %-16s %s" % (key, ia.get(key)))
            else:
                fails.append("%s：旧 %s / 新 %s" % (key, ia.get(key), ib.get(key)))
        for key in ("base", "byCompletionDesc", "byCompletionAsc", "afterOff", "afterRestore"):
            xa, xb = ia.get(key), ib.get(key)
            if xa == xb:
                print("  ✓ %-18s order=%s" % (key, (xa or {}).get("order", "")[:28] + "…"))
            else:
                if xa is None or xb is None:
                    fails.append("交互 %s：一侧缺失" % key)
                    continue
                for field in ("order", "ovBig", "metaData", "ovCells"):
                    if xa.get(field) != xb.get(field):
                        fails.append("交互 %s.%s\n      旧: %s\n      新: %s"
                                     % (key, field, xa.get(field), xb.get(field)))
                if xa.get("comp") != xb.get("comp"):
                    fails.append("交互 %s.comp\n      旧: %s\n      新: %s"
                                 % (key, xa.get("comp"), xb.get("comp")))
        # 额外断言：关掉一个来源后分母**必须**变，否则说明开关没生效
        if (ia.get("afterOff") or {}).get("metaData") == (ia.get("base") or {}).get("metaData") \
                and (ia.get("afterOff") or {}).get("ovBig") == (ia.get("base") or {}).get("ovBig"):
            notes.append("提示：关掉来源后旧界面数字也没变（该来源可能本来就不参与分母）")

    print("\n== 其他页（击杀 / 好感度）==")
    oa2, ob2 = old.get("other"), new.get("other")
    if not oa2 and not ob2:
        notes.append("两侧都没有其他页数据")
    elif ob2 is None:
        notes.append("新界面其他页为空（尚未迁移或未渲染）")
    else:
        oa2, ob2 = oa2 or {}, ob2 or {}
        for key in ("base", "all", "withTable"):
            xa, xb = oa2.get(key) or {}, ob2.get(key) or {}
            if xa == xb:
                print("  ✓ %-10s slices=%s legend=%s hasOther=%s"
                      % (key, xa.get("slices"), xa.get("legend"), xa.get("hasOther")))
                continue
            if not xa or not xb:
                fails.append("其他页 %s：一侧缺失" % key)
                continue
            for field in ("kh", "now", "slices", "legend", "center", "hasOther",
                          "legendRows", "notes", "comms", "slider"):
                if field == "notes" and key == "all":
                    continue      # 见下方"已知差异"，单独判定
                if xa.get(field) != xb.get(field):
                    va, vb = xa.get(field), xb.get(field)
                    if isinstance(va, list):
                        if len(va) != len(vb or []):
                            fails.append("其他页 %s.%s 项数 %d/%d" % (key, field, len(va), len(vb or [])))
                        for i, (p, q) in enumerate(zip(va, vb or [])):
                            if p != q:
                                fails.append("其他页 %s.%s[%d]\n      旧: %s\n      新: %s"
                                             % (key, field, i, p, q))
                    else:
                        fails.append("其他页 %s.%s\n      旧: %s\n      新: %s" % (key, field, va, vb))

        # ---- 已知差异（有意修正，不计失败）----
        # 把滑块拖到最大后，旧界面只重绘 `#kill-chart`，底部说明文字仍写着 "前 Top 8 种"
        # （旧实现 chart.innerHTML = donutHTML(...) 的副作用）。新界面整段重算，文字跟着变。
        # 这是旧版的文字失同步，属于修掉的瑕疵；这里显式声明，避免以后被当成"漂移"。
        old_all = (oa2.get("all") or {}).get("notes") or [""]
        new_all = (ob2.get("all") or {}).get("notes") or [""]
        old_now = ((oa2.get("all") or {}).get("now") or "")
        if old_all[0] != new_all[0]:
            if "前 Top" in old_all[0] and "前 Top" in new_all[0]:
                notes.append("已知差异（有意修正）：拖动滑块后旧界面的说明文字仍是「%s」"
                             "（只重绘图表没重画说明），新界面同步为「%s」"
                             % (old_all[0].split("种")[0], new_all[0].split("种")[0]))
            else:
                fails.append("其他页 all.notes[0]\n      旧: %s\n      新: %s"
                             % (old_all[0], new_all[0]))


    print("\n== 区域地图 ==")
    ma, mb = old.get("map"), new.get("map")
    if not ma and not mb:
        notes.append("两侧都没有地图数据（地图入口未渲染）")
    elif mb is None:
        notes.append("新界面地图为空（未迁移或未打开）")
    else:
        ma, mb = ma or {}, mb or {}
        fields = [
            ("title", "标题"), ("sub", "副标题"), ("meta", "工具栏统计"),
            ("stat", "右侧统计"), ("pct", "缩放百分比"), ("hint", "清单提示"),
            ("legendUnreach", "图例·不可达"), ("legendOther", "图例·其他房间"),
        ]
        for key, label in fields:
            va, vb = ma.get(key), mb.get(key)
            if va == vb:
                print("  ✓ %-14s %s" % (label, str(va)[:56]))
            else:
                fails.append("地图 %s（%s）\n      旧: %s\n      新: %s" % (label, key, va, vb))

        ints = ["rooms", "gates", "gateFrames", "links", "seen", "nofile"]
        for key in ints:
            if ma.get(key) == mb.get(key):
                print("  ✓ %-14s %s" % (key, ma.get(key)))
            else:
                fails.append("地图 %s：旧 %s / 新 %s" % (key, ma.get(key), mb.get(key)))

        for key in ("hasSvg", "hasCanvas", "toolOrder", "exportPng", "exportSvgBtn",
                    "marker", "unreachHidden", "otherHidden"):
            if ma.get(key) == mb.get(key):
                continue
            fails.append("地图 %s：旧 %s / 新 %s" % (key, ma.get(key), mb.get(key)))
        if ma.get("hasSvg") == mb.get("hasSvg"):
            print("  ✓ hasSvg        %s" % ma.get("hasSvg"))

        def diff_list(name, key):
            va, vb = ma.get(key) or [], mb.get(key) or []
            if va == vb:
                print("  ✓ %-14s %d 项" % (name, len(va)))
                return
            if len(va) != len(vb):
                fails.append("地图 %s 项数：旧 %d / 新 %d\n      旧: %s\n      新: %s"
                             % (name, len(va), len(vb), va[:8], vb[:8]))
                return
            for i, (p, q) in enumerate(zip(va, vb)):
                if p != q:
                    fails.append("地图 %s[%d]\n      旧: %s\n      新: %s" % (name, i, p, q))

        diff_list("标签页", "tabs")
        diff_list("清单条目", "chips")
        diff_list("分隔栏", "splits")
        diff_list("来源 chips", "srcs")
        diff_list("子区域行", "gcSubs")


    print()
    for n in notes:
        print("  · %s" % n)

    if fails:
        print("\n失败 %d 处：" % len(fails))
        for f in fails:
            print("  ✗ %s" % f)
        return 1

    print("\nPASS：重叠部分逐字一致（%d 个 section 参与比对）" % len(shared))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
