"""A-03 已探索闭包回归（真实 WebView2，隐藏窗口）。

检查内容（对应 `ui/rw_gui.html` 的 `reachClosure()`）：
    1. 守恒：可达 + 不可达 == 分母，两集不相交，且都落在分母里
    2. 空种子（整区没去过）→ 不过滤，不可达 = 0（绝不整区灰掉）
    3. 全量种子（整区都去过）→ 不可达 = 0
    4. 单调性：种子只增不减 → 不可达只减不增
    5. 纯函数：同一 (sets, visited) 调两次，结果逐字节相同
    6. 计数自洽：可达 = 种子 + 可达但没去
    7. 邻接全空的区域（BUFF / DMD / XW）→ no-graph，不做判断
    8. 跨区进入（第 ④ 类）：对端区域去过 → 该门算起点；本区自己不算；对端没去过不补
    9. 真实存档：打印几个区的种子数 / 可达 / 不可达，供人工判断是否离谱

用法：
    .venv/Scripts/python.exe build/check_reach_closure.py

产物： build/_shots/reach_closure_last.json（排查用，已 gitignore）

**这个脚本只读**：不改 config、不改 region_data、不重新解析存档以外的任何东西。
"""

from __future__ import annotations

import json
import os
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402

TITLE = "RwSaveTool 闭包检查"
# 邻接整个缺失的三个区域（实测）：闭包在这里必须主动放弃判断
NO_GRAPH = ("BUFF", "DMD", "XW")
# 真实存档抽样：两个多层区 + 一个单层区 + 一个变体区（GW 有 map_image 变体）
SAMPLE = ("GW", "SB", "CC", "TR")


def main() -> int:
    api = Api()
    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()

    window = webview.create_window(TITLE, html=html, js_api=api,
                                   width=1280, height=860, hidden=True)
    api.attach(window)

    out: dict = {"errors": [], "cases": {}}
    results: list[tuple[bool, str, str]] = []

    def js(script, default=None):
        try:
            return window.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{script[:60]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return {"raw": raw}

    def check(ok, label, detail=""):
        results.append((bool(ok), label, str(detail)))
        print(("  ✅ " if ok else "  ❌ ") + label + (" — " + str(detail) if detail else ""))

    def reach(code, cat, visited=None, regions=None):
        """visited=None → 用存档；传列表 → 用给定种子（'null' 交给 JS 处理）。
        regions = {区域码:1} → 「这一局去过这些区域」，用于跨区进入（第 ④ 类）用例。"""
        v = "null" if visited is None else json.dumps(list(visited))
        r = "null" if regions is None else json.dumps(dict(regions))
        raw = js("JSON.stringify(window.__rwTest.reach(%s, %s, %s, %s))"
                 % (json.dumps(code), json.dumps(cat), v, r))
        return loads(raw) or {}

    def names_of(code, cat):
        raw = js("JSON.stringify(window.__rwTest.roomSets(%s, %s))"
                 % (json.dumps(code), json.dumps(cat)))
        return set(str(n).upper() for n in ((loads(raw) or {}).get("names") or []))

    def worker():
        time.sleep(2.5)
        try:
            for _ in range(40):
                if js("document.querySelectorAll('#slot-list .slot').length > 0"):
                    break
                time.sleep(0.4)
            js("var b=document.querySelector('#slot-list .slot'); if(b) b.click();")
            for _ in range(80):
                time.sleep(0.5)
                if js("window.__rwTest.ready() && document.querySelectorAll('#camplist .camp').length > 0"):
                    break
            time.sleep(0.8)
            # 钉死战役与口径，否则两次跑的房间集不同
            js("window.__rwTest.baselinePin('White');")
            time.sleep(1.0)

            # ---------- 1. 真实存档：守恒 + 计数自洽 ----------
            for code in SAMPLE:
                res = reach(code, "White")
                out["cases"][code] = res
                if not res or res.get("mode") is None:
                    check(False, f"{code}: 拿不到闭包结果", str(res)[:120])
                    continue
                total = res.get("total") or 0
                rc, ur = res.get("reachable") or 0, res.get("unreachable") or 0
                seeds = res.get("seeds") or 0
                ru = res.get("reachableUnvisited") or 0
                if res.get("mode") == "no-seed":
                    check(ur == 0 and rc == total,
                          f"{code}: 空种子 → 不过滤（mode=no-seed）",
                          f"total={total} reachable={rc} unreachable={ur}")
                    continue
                check(rc + ur == total,
                      f"{code}: 可达 + 不可达 == 分母",
                      f"{rc} + {ur} = {rc + ur}，分母 {total}（mode={res.get('mode')}）")
                check(seeds + ru == rc,
                      f"{code}: 可达 == 种子 + 可达但没去",
                      f"{seeds} + {ru} = {seeds + ru}，可达 {rc}")
                overlap = set(res.get("unreachableRooms") or []) & set(res.get("reachableUnvisitedRooms") or [])
                check(not overlap, f"{code}: 两个清单不重叠", str(sorted(overlap)[:4]))

            # ---------- 2. 空种子 ----------
            code = "GW"
            allnames = names_of(code, "White")
            empty = reach(code, "White", [])
            check(empty.get("mode") in ("no-seed", "no-graph"),
                  f"{code}: 传空种子 → 不做判断",
                  f"mode={empty.get('mode')} unreachable={empty.get('unreachable')} total={empty.get('total')}")
            check((empty.get("unreachable") or 0) == 0,
                  f"{code}: 空种子时不可达必须为 0（否则整区灰掉）",
                  str(empty.get("unreachable")))

            # ---------- 3. 全量种子 ----------
            full = reach(code, "White", sorted(allnames))
            check((full.get("unreachable") or 0) == 0,
                  f"{code}: 全区都去过 → 不可达 0",
                  f"seeds={full.get('seeds')} unreachable={full.get('unreachable')}")

            # ---------- 4. 单调性 ----------
            ordered = sorted(allnames)
            prev = None
            seq = []
            mono = True
            for n in (1, 2, 4, 8, 16, 32):
                got = reach(code, "White", ordered[:n])
                ur = got.get("unreachable")
                seq.append((n, got.get("seeds"), ur))
                if prev is not None and (ur is None or ur > prev):
                    mono = False
                prev = ur
            check(mono, f"{code}: 种子增加时不可达只减不增", str(seq))

            # ---------- 5. 纯函数 ----------
            a = reach(code, "White", ordered[:5])
            b = reach(code, "White", ordered[:5])
            check(json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True),
                  f"{code}: 同参数两次调用结果完全一致",
                  "一致" if a == b else "不一致")

            # ---------- 6. 邻接全空 ----------
            for code in NO_GRAPH:
                got = reach(code, "White")
                check(got.get("mode") == "no-graph",
                      f"{code}: 邻接全空 → no-graph，不做判断",
                      f"mode={got.get('mode')} total={got.get('total')}")

            # ---------- 7. 第 ④ 类：跨区进入（对端区域去过 → 该门算起点） ----------
            # GW_PA01 的唯一活邻居就是 GATE_GW_PA，门对端在 PA 区；A-08 的两条误判正出在这儿。
            vcodes = loads(js(
                "JSON.stringify((function(){var c=window.__rwTest.campaign('White');var o={};"
                "((c&&c.regions)||[]).forEach(function(r){"
                "if((r.roomList||[]).length)o[String(r.name).toUpperCase()]=1;});return o;})())")) or {}
            gate_room = "GW_PA01"
            cross = reach("GW", "White", [], {"PA": 1})
            check(cross.get("mode") == "filtered" and (cross.get("crossSeeds") or 0) >= 1,
                  "GW: 空种子 + PA 去过 → 跨区补种子（不再判 no-seed）",
                  f"mode={cross.get('mode')} crossSeeds={cross.get('crossSeeds')} "
                  f"{cross.get('crossSeedRooms')}")
            check(gate_room not in (cross.get("unreachableRooms") or []),
                  f"GW: {gate_room} 可从 PA 穿门进入（不再判不可达）",
                  f"不可达样例 {(cross.get('unreachableRooms') or [])[:5]}")
            own = reach("GW", "White", [], {"GW": 1})
            check(own.get("mode") == "no-seed" and not (own.get("crossSeeds") or 0),
                  "GW: 只把本区标为去过 → 不许自我跨区（否则每扇门都成入口）",
                  f"mode={own.get('mode')} crossSeeds={own.get('crossSeeds')}")
            none = reach("GW", "White", [], {"ZZ": 1})
            check(none.get("mode") == "no-seed",
                  "GW: 对端区域谁都没去过 → 不补种子，保持 no-seed",
                  f"mode={none.get('mode')} crossSeeds={none.get('crossSeeds')}")

            # 界面走的口径（真实存档 + 真实跨区表）必须和上面这条一致，否则测试和产品会分叉
            live = reach("GW", "White", None, vcodes)
            bare = out["cases"].get("GW") or {}
            check((live.get("unreachable") or 0) <= (bare.get("unreachable") or 0),
                  "GW: 真实存档 + 跨区表 → 不可达不增",
                  f"无跨区 {bare.get('unreachable')} → 有跨区 {live.get('unreachable')}"
                  f"（crossSeeds={live.get('crossSeeds')} {live.get('crossSeedRooms')}）")
            check(gate_room not in (live.get("unreachableRooms") or []),
                  f"GW: 真实存档下 {gate_room} 不再判不可达",
                  f"仍不可达 {(live.get('unreachableRooms') or [])[:6]}")

            # ---------- 8. 真实存档离谱检查（只报数字，不判对错）----------
            print()
            print("  真实存档抽样（种子 / 可达 / 可达但没去 / 不可达）：")
            for code in SAMPLE:
                r = out["cases"].get(code) or {}
                print("    %-5s mode=%-9s seeds=%3s  reachable=%3s  unvisited-reach=%3s  unreachable=%3s / %s"
                      % (code, r.get("mode"), r.get("seeds"), r.get("reachable"),
                         r.get("reachableUnvisited"), r.get("unreachable"), r.get("total")))

            # ---------- 9. 分母图的连通分量（解释"不可达"从哪来，只报数字不判对错）----------
            print()
            print("  分母图的连通分量（剔除条件房间之后）：")
            for code in SAMPLE:
                raw = js("JSON.stringify(window.__rwTest.roomSets(%s, 'White', true))" % json.dumps(code))
                detail = loads(raw) or {}
                nm = {str(n).upper() for n in (detail.get("names") or [])}
                nb = {str(k).upper(): [str(x).upper() for x in (v or [])]
                      for k, v in ((detail.get("nbr") or {})).items()}
                if not nm:
                    continue
                adj = {n: set() for n in nm}
                for a, vs in nb.items():
                    if a not in nm:
                        continue
                    for b in vs:
                        if b in nm and b != a:
                            adj[a].add(b)
                            adj[b].add(a)
                seen, comps = set(), []
                for n in sorted(nm):
                    if n in seen:
                        continue
                    seen.add(n)
                    stack, cur = [n], []
                    while stack:
                        c = stack.pop()
                        cur.append(c)
                        for x in adj[c]:
                            if x not in seen:
                                seen.add(x)
                                stack.append(x)
                    comps.append(cur)
                comps.sort(key=len, reverse=True)
                out.setdefault("components", {})[code] = [len(c) for c in comps]
                tail = ""
                if len(comps) > 1:
                    tail = "；小的：" + ", ".join(
                        "%d 间(%s)" % (len(c), ",".join(sorted(c)[:3])) for c in comps[1:3])
                print("    %-5s 房间 %3d，分量 %d 个 -> %s%s"
                      % (code, len(nm), len(comps), [len(c) for c in comps][:6], tail))

        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
        finally:
            try:
                with open(os.path.join(SHOTS, "reach_closure_last.json"), "w", encoding="utf-8") as fh:
                    json.dump(out, fh, ensure_ascii=False, indent=1)
            except Exception:  # noqa: BLE001
                pass
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                pass

    import threading
    threading.Thread(target=worker, daemon=True).start()
    webview.start()

    passed = sum(1 for ok, _, _ in results if ok)
    failed = len(results) - passed
    print()
    print(f"合计 {len(results)} 项，失败 {failed} 项")
    for ok, label, detail in results:
        if not ok:
            print(f"  ❌ {label} — {detail}")
    if out["errors"]:
        print("--- 脚本告警 ---")
        for e in out["errors"]:
            print("  " + e)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
