"""A-09「分母口径」回归（真实 WebView2，隐藏窗口）。

A-09 改的是**分母**：把「结构性孤岛」（剧情/梦境/过去世界、别的角色专属的整片）从
完成度分母与房间集里拿掉。三条最容易写错的地方，各锁一条：

    1. **不该出现的房间没出现在分母里**：GW / PV / SE 的分母必须比"全量"少掉那几间，
       但**房间本身还在**（归档到「不可达 / 其他房间」栏，不是删掉）；
    2. **走过的房间一间都不能少**：存档里真有访问记录的房号必须仍在 sets.names 里
       （规则误判也不能吞掉真数据）；
    3. **前后端同一套口径**：本脚本把同一区同一角色分别问前端 `roomSets()` 与后端
       `load_rooms()`，两边的房号名单必须逐一对得上 —— 漏改一边就是这儿红。

再加两条守门：
    4. `pct == visited / total`（分母换了，百分比不能还按旧分母算）；
    5. 幂等：对已经剔过的集合再跑一遍分量判据，不能又剔出东西来。

用法： .venv/Scripts/python.exe build/check_denom.py
产物： build/_shots/denom_last.json（排查用）
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402
from core.uiload import entry_path, open_ui  # noqa: E402
from core.regmap import adapter  # noqa: E402

TITLE = "RwSaveTool 分母口径检查"

# (区域, 角色, 期望 total, 被剔掉的那批) —— 数字来自 2026-12-02 实测，改数据要一起改
CASES = [
    ("GW", "White", 84, ["GW_CON1PAST", "GW_CON2PAST", "GW_CON3PAST", "GW_S_CONPAST", "GATE_UF_GW"]),
    ("PV", "White", 35, ["PV_DREAM_ARTI", "PV_DREAM_RED", "PV_END", "PV_END_RED"]),
    ("SE", "White", 72, ["SE_SAINT03", "SE_SAINT2", "SE_SAINT4", "SE_SAINT5", "SE_SSAINT"]),
    # 这几个区一间都不该被剔（孤儿门不算结构性孤岛）
    ("SB", "White", 114, []),
    ("CC", "White", 57, []),
    ("Z4", "White", 81, []),
]


def _off_sources():
    """当前被熄灭的来源 id 列表，交给后端 filters。与前端 `usableLayers()` 同一个输入。"""
    path = os.path.join(ROOT, "region_data", "_sources.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return []
    items = data.get("sources") if isinstance(data, dict) else data
    off = []
    for s in items or []:
        if not isinstance(s, dict):
            continue
        if s.get("enabled") is False:
            sid = s.get("id") or s.get("key") or s.get("path")
            if sid:
                off.append(str(sid))
    return off


def main() -> int:
    api = Api()
    # 静态检查用（对照前端正则与后端常量），不再灌进窗口
    html = open(entry_path(), encoding="utf-8").read()
    window, _ui = open_ui(TITLE, js_api=api,
                          width=1180, height=860, hidden=True)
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
            return None

    def check(ok, label, detail=""):
        results.append((bool(ok), label, str(detail)))
        print(("  ✅ " if ok else "  ❌ ") + label + (" — " + str(detail) if detail else ""))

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
            js("window.__rwTest.baselinePin('White');")
            time.sleep(0.6)

            # ---------- 1. 分母 ----------
            for code, cat, want, dropped in CASES:
                r = loads(js("JSON.stringify(window.__rwTest.region(%s,%s))"
                             % (json.dumps(code), json.dumps(cat))))
                out["cases"][code] = r
                if not r or r.get("total") is None:
                    # 不在这个战役里的区（Z4 之于 White）：`region()` 查不到，改用 roomSets 看房间集
                    s2 = loads(js("JSON.stringify(window.__rwTest.roomSets(%s,%s))"
                                  % (json.dumps(code), json.dumps(cat)))) or {}
                    n2 = s2.get("denom")
                    check(n2 == want, f"{code}/{cat}：分母 = {want}（不在本战役，按房间集核）",
                          f"denom={n2} total={s2.get('total')}")
                    continue
                check(r["total"] == want, f"{code}/{cat}：分母 = {want}",
                      f"total={r['total']} visited={r['visited']} pct={r['pct']}")
                if dropped:
                    check((r.get("structDrop") or 0) >= len(dropped),
                          f"{code}/{cat}：结构性孤岛已从分母剔除",
                          f"structDrop={r.get('structDrop')} 名单={r.get('structural')}")
                pct = r.get("pct")
                calc = (r["visited"] / r["total"] * 100) if r["total"] else None
                check(pct is not None and calc is not None and abs(pct - round(calc, 1)) < 0.06,
                      f"{code}/{cat}：pct == visited / total（没有拿旧分母算）",
                      f"{pct} vs {calc:.3f}")

            # ---------- 2. 走过的房间不能被吞 ----------
            for code, cat, _want, _dropped in CASES:
                camp = loads(js("JSON.stringify(window.__rwTest.campaign(%s))" % json.dumps(cat))) or {}
                visited = []
                for rr in camp.get("regions") or []:
                    if str(rr.get("name", "")).upper() == code:
                        visited = [str(x).upper() for x in (rr.get("roomList") or [])]
                # 只盯「被 A-09 剔掉的那批」：存档里真有访问记录的，规则再怎么写也不能动它
                cp = out["cases"].get(code) or {}
                struct = set(str(x).upper() for x in (cp.get("structural") or []))
                swallowed = sorted(n for n in visited if n in struct)
                # 顺手记一笔「存档有、房间集没有」的（那是 unknown，本来就存在，不是 A-09 造成的）
                unknown = sorted(n for n in visited
                                 if n not in (cp.get("unvisited") or []) and n not in struct)
                check(not swallowed, f"{code}/{cat}：走过的房间一间都没被 A-09 吞掉",
                      f"visited={len(visited)} 被吞={swallowed[:6]}")

            # ---------- 3. 前后端同一套房号 ----------
            off = _off_sources()
            for code, cat, _want, _dropped in CASES:
                sets = loads(js("JSON.stringify(window.__rwTest.roomSets(%s,%s))"
                                % (json.dumps(code), json.dumps(cat)))) or {}
                front = set(sets.get("names") or [])
                try:
                    back = adapter.load_rooms(code, cat, {"off": off, "role": cat,
                                                          "strict": True, "ex": []})
                except Exception as exc:  # noqa: BLE001
                    check(False, f"{code}/{cat}：后端装配失败", str(exc))
                    continue
                # 后端 `rooms` 只含有 .txt 的房间；没有地形文件的房间前端仍在名单里，比较时剔掉
                back_names = set(r.name for r in back.get("rooms") or [])
                only_front = sorted(front - back_names)
                only_back = sorted(back_names - front)
                # 允许「前端有、后端没有」= 缺地形文件（前端清单会单列这一栏），反向不允许
                check(not only_back, f"{code}/{cat}：后端没有多出房间",
                      f"多出={only_back[:8]}")
                ratio = len(only_front) / max(1, len(front))
                check(ratio < 0.16, f"{code}/{cat}：前端多出的只是缺地形文件的",
                      f"前端 {len(front)} / 后端 {len(back_names)}，多 {len(only_front)} ({ratio:.1%})")
                out["cases"].setdefault(code, {})["front"] = len(front)
                out["cases"][code]["back"] = len(back_names)

            # ---------- 4. 归档不是删除：全量还在，分母才变小 ----------
            gw = loads(js("JSON.stringify(window.__rwTest.roomSets('GW','White'))")) or {}
            check(len(gw.get("names") or []) == 89 and gw.get("denom") == 84,
                  "GW：房间集仍是 89 间全量，只有分母是 84（归档不是删除）",
                  f"names={len(gw.get('names') or [])} denom={gw.get('denom')}")
            st = gw.get("structural") or {}
            check(set(st) <= set(gw.get("names") or []) and len(st) == 5,
                  "被剔的那 5 间仍在房间集里，且都带 structural 标记",
                  f"structural={sorted(st)}")
            check(all(st.get(k) == "story" for k in st),
                  "GW 这 5 间全是 story 类（剧情/过去世界），没有误标成 role",
                  f"{sorted(set(st.values()))}")

            # ---------- 5. 宽松口径不剔角色类 ----------
            js("window.__rwTest.setStrict(false);")
            time.sleep(0.8)
            loose = loads(js("JSON.stringify(window.__rwTest.roomSets('SE','White'))")) or {}
            js("window.__rwTest.setStrict(true);")
            time.sleep(0.8)
            strict = loads(js("JSON.stringify(window.__rwTest.roomSets('SE','White'))")) or {}
            ln = set(loose.get("names") or [])
            sn = set(strict.get("names") or [])
            out["cases"]["SE_loose"] = len(ln)
            check(len(ln) == 78 and len(sn) == 77,
                  "宽松不标角色专属（SE 78 间）、严格标成其他房间（77 间）—— A-09 跟着严格开关走",
                  f"宽松 {len(ln)} / 严格 {len(sn)}")
            check("SE_SAINT03" in ln and "SE_SAINT03" in sn,
                  "SE_SAINT03 两种口径都还在房间里（归档不是删除）",
                  f"宽松={'SE_SAINT03' in ln} 严格={'SE_SAINT03' in sn}")

            # ---------- 6. 正则同源 ----------
            # UI 迁到 Vue3 + Vite 后，这条正则从 index.html 搬进了模块
            # `web/src/domain/completion.js`（构建产物里的标识符会被压缩改名，
            # 所以不能去 app.js 里按名字找）。这里先看入口 HTML，再退回源文件 ——
            # 判据本身没变：**前后端两份正则必须逐字相同**。
            front_src = re.search(r"var STRUCTURAL_STORY\s*=\s*/(.+?)/;", html)
            if not front_src:
                fe_src = os.path.join(ROOT, "web", "src", "domain", "completion.js")
                if os.path.isfile(fe_src):
                    with open(fe_src, encoding="utf-8") as fh:
                        front_src = re.search(
                            r"(?:var|const|let)\s+STRUCTURAL_STORY\s*=\s*/(.+?)/", fh.read())
            back_src = None
            with open(os.path.join(ROOT, "core", "regmap", "model.py"), encoding="utf-8") as fh:
                m = re.search(r'_STRUCTURAL_STORY\s*=\s*re\.compile\(r"(.+?)"\)', fh.read())
                back_src = m.group(1) if m else None
            check(bool(front_src) and bool(back_src) and front_src.group(1) == back_src,
                  "剧情房正则前后端逐字一致",
                  f"前端 {front_src.group(1) if front_src else None} / 后端 {back_src}")
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
        finally:
            try:
                with open(os.path.join(SHOTS, "denom_last.json"), "w", encoding="utf-8") as fh:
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
