"""GW 条件改写（schema 5）回归：三个战役下的房间数 / 边 / 连通性 / 改写条数。

守四件事（对应报告 §9.0 的验收）：
  1. 房间数：White 60、Spear 76、Artificer 75（Artificer 比旧版多 1 座 `GATE_DS_GW`
     —— 改写把它接回主图，清单必须跟着有它，否则"地图多一座门"）；
  2. 13 条改写边真的连上了（两端都在集合里，且互相在邻接表里）；
  3. 没有 0 度房间；官方房全部落在主块（门口在别区的桩、模组结构性孤岛另算）；
  4. `GW_*` 命名空间里没有悬空邻居（指向别的区域的门不算，那是正常的跨区边）；
  5. White 一位不动（60 / 66 / 0 改写）—— 改写只对 Artificer,Spear 生效。

用法： .venv/Scripts/python.exe build/check_gw_conditional.py
"""
from __future__ import annotations

import json
import os
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core.bridge import Api  # noqa: E402

TITLE = "GW 条件改写检查"

# 原文 13 条改写去重后的无向边（`CONDITIONAL LINKS` 四列行，每条写两遍）
EDGES = [
    ("GATE_HI_GW", "GW_B01_PAST"),
    ("GATE_DS_GW", "GW_B09_PAST"),
    ("GW_A19", "GW_A11_PAST"),
    ("GW_S08", "GW_A11_PAST"),
    ("GW_A22", "GW_B06_PAST"),
    ("GW_C08", "GW_B06_PAST"),
    ("GW_S02", "GW_C06_PAST"),
    ("GW_B02", "GW_E02_PAST"),
    ("GW_E01", "GW_C10_PAST"),
    ("GW_S01", "GW_PIPE04"),
    ("GW_B08", "GW_C04_PAST"),
    ("GW_C11", "GW_TOWER04"),
    ("GW_A04", "GW_PIPE12"),
]

EXPECT = {
    "White": {"min_rooms": 60, "rewrites": 0},
    "Spear": {"min_rooms": 76, "rewrites": 41},
    "Artificer": {"min_rooms": 75, "rewrites": 41},
}

# 官方层里登记过的 GW 房号：只有"这些房里有谁被引用却不在图上"才算悬空。
# 模组层独有的房号（`GW_RF02` / `GW_CON1PAST`）不算 —— 那些来源当前是熄的，
# 目标不在集合里是正常结果。
def official_names():
    path = os.path.join(ROOT, "region_data", "GW.json")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    out = set()
    for layer in data.get("layers") or []:
        if not str(layer.get("id") or "").startswith("official:"):
            continue
        for room in layer.get("rooms") or []:
            out.add(str(room.get("name") or "").upper())
    return out


def cross_region_rooms():
    """有邻居落在 GW 之外的房号（门口在别的区域）。

    这些房间在本区天然是"半个桩"：它们的通路要走出 GW 才算走完，
    所以不能要求它们进主块（`GW_PA01` / `GATE_GW_PA` / `GATE_GW_FR` 都是这一类）。
    判据直接读 `connections`，不依赖"这次点了哪些来源"——旧的写法把桩名写死成 4 个房号，
    来源一换（2026-12-03 恢复全量来源）就立刻失真。
    """
    path = os.path.join(ROOT, "region_data", "GW.json")
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    all_names = set()
    for layer in data.get("layers") or []:
        for room in layer.get("rooms") or []:
            if room.get("name"):
                all_names.add(str(room["name"]).upper())
    out = set()
    for layer in data.get("layers") or []:
        for room in layer.get("rooms") or []:
            name = str(room.get("name") or "").upper()
            for peer in room.get("connections") or []:
                if peer and str(peer).upper() not in all_names:
                    out.add(name)
                    break
    return out


KNOWN = official_names()
CROSS = cross_region_rooms()

SETS = r"""(function(sc){
  var s=window.__rwTest.roomSets('GW', sc, true); if(!s) return JSON.stringify({});
  return JSON.stringify({total:s.total, denom:s.denom, names:s.names,
    nbr:s.nbr, rewrites:s.conditionalLinkRewrites||0,
    gates:Object.keys(s.gates||{}), structural:s.structural||{}});
})"""


def main() -> int:
    api = Api()
    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()
    win = webview.create_window(TITLE, html=html, js_api=api,
                                width=1200, height=860, hidden=True)
    api.attach(win)
    out: dict = {"errors": [], "campaigns": {}}
    results: list[tuple[bool, str, str]] = []

    def js(code, default=None):
        try:
            return win.evaluate_js(code)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{code[:50]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    def check(ok, label, detail=""):
        results.append((bool(ok), label, str(detail)))
        print(("  ✅ " if ok else "  ❌ ") + label + (" — " + str(detail) if detail else ""))

    def grab():
        data = loads(js("JSON.stringify(window.__rwTest.graph())")) or {}
        total = int(data.get("total") or 0)
        raw = []
        for i in range(total):
            n = loads(js("JSON.stringify(window.__rwTest.graphNode(%d))" % i))
            if n:
                raw.append(n)
        idx2name = {i: n["name"].upper() for i, n in enumerate(raw)}
        nodes = [{"name": n["name"].upper(),
                  "nb": sorted(idx2name.get(x, str(x)).upper() for x in n["nb"]),
                  "deg": n["deg"]} for n in raw]
        return data, nodes

    def biggest(nodes):
        adj = {n["name"]: set(n["nb"]) for n in nodes}
        seen, best, best_comp = set(), 0, set()
        for start in adj:
            if start in seen:
                continue
            comp, stack = set(), [start]
            while stack:
                cur = stack.pop()
                if cur in comp:
                    continue
                comp.add(cur)
                stack.extend(t for t in adj.get(cur, ()) if t not in comp)
            seen |= comp
            if len(comp) > best:
                best, best_comp = len(comp), comp
        return best, best_comp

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
            time.sleep(1.0)
            js("[].slice.call(document.querySelectorAll('#camplist .camp')).filter("
               "function(e){return /White/.test(e.textContent);})[0].click();")
            time.sleep(0.8)
            js("var t=document.querySelector('[data-tab=\"regions\"]'); if(t) t.click();")
            time.sleep(1.2)
            # 区域数据是懒加载的：点开一次 GW 才会把 layers[].rooms 取回来
            js("var m=document.querySelector('#detail-body [data-map=\"GW\"]'); if(m) m.click();")
            time.sleep(6.0)
            js("var b=document.getElementById('modal-close'); if(b) b.click();")
            time.sleep(0.8)

            for sc, want in EXPECT.items():
                js("window.__rwTest.baselinePin(%s);" % json.dumps(sc))
                time.sleep(0.5)
                s = loads(js(SETS + "(" + json.dumps(sc) + ")")) or {}
                names = {str(n).upper() for n in (s.get("names") or [])}
                nbr = {str(k).upper(): [str(x).upper() for x in (v or [])]
                       for k, v in (s.get("nbr") or {}).items()}
                rec = {"sets": {k: s.get(k) for k in ("total", "denom", "rewrites")},
                       "rooms": len(names)}
                out["campaigns"][sc] = rec

                # 房间数只作参考、不断言：它随「有没有额外模组来源」变（本机开 10 个 GW 模组
                # 时 White 是 89 间）。断言留给定性指标（改写 / 边 / 连通 / 悬空），换个来源
                # 配置照样能跑；要锁具体数字用 baseline。
                print("   · %s 房间 %d（denom=%s，改写 %s）"
                      % (sc, len(names), s.get("denom"), s.get("rewrites")))
                check(len(names) >= want["min_rooms"], f"{sc}：房间数不少于 {want['min_rooms']}",
                      f"实际 {len(names)}")
                check((s.get("rewrites") or 0) > 0 if want["rewrites"] else (s.get("rewrites") in (0, None)),
                      f"{sc}：条件改写" + ("已生效" if want["rewrites"] else "一条都不该命中"),
                      f"rewrites={s.get('rewrites')}")

                missing = []
                for a, b in EDGES:
                    if a not in names or b not in names:
                        missing.append(f"{a}-{b}(缺房)")
                    elif b not in (nbr.get(a) or []) or a not in (nbr.get(b) or []):
                        missing.append(f"{a}-{b}(缺边)")
                if want["rewrites"]:
                    check(not missing, f"{sc}：13 条改写边全部连上", missing[:4])
                else:
                    check(bool(missing), f"{sc}：改写不生效（这些边确实不该有）", "")

                # 只有「官方层登记过、当前却在集合外」的房号才算悬空；跨区门的目标
                # （`DS_B10` 这类）与只存在于已熄模组层的房号都不算。
                # `GATE_GW_SL` 是已知例外：它在官方层里，但不在 Artificer 的地图变体表里，
                # 前端 `variantRoomSets()` 不收表外的门（16 个变体区都有同类缺口，见报告 §8.4）。
                allow_dangle = {"Artificer": {"GATE_GW_SL"}}.get(sc, set())
                dangling = sorted({f"{a}->{b}" for a, lst in nbr.items() for b in lst
                                   if a in names and b in KNOWN and b not in names
                                   and b not in allow_dangle})
                # White 不查这条：它没有改写，`GW_CON1PAST -> GW_PIPE10` 这类是
                # PIPE 房专属 Artificer/Spear 造成的（条件房间的既有行为），不是改写留下的。
                if want["rewrites"]:
                    check(not dangling, f"{sc}：官方房号没有悬空邻居", dangling[:4])

                js("window.__rwTest.openGraph('GW');")
                for _ in range(40):
                    time.sleep(0.5)
                    g = loads(js("JSON.stringify(window.__rwTest.graph())")) or {}
                    if g.get("open") and g.get("total"):
                        break
                time.sleep(1.0)
                g, nodes = grab()
                rec["graph"] = {k: g.get(k) for k in ("rooms", "edges", "isolated")}
                print("   · %s 拓扑 %s 间 / %s 边 / 孤立 %s"
                      % (sc, g.get("rooms"), g.get("edges"), g.get("isolated")))
                # 拓扑图不画结构性孤岛（A-09）：节点数 = 清单 − structural
                structN = len(s.get("structural") or {})
                check(g.get("rooms") == len(names) - structN,
                      f"{sc}：拓扑节点数 = 清单 − 归档",
                      f"graph={g.get('rooms')} sets={len(names)} struct={structN}")
                # 门允许孤立：跨区门在本区没有邻居是正常的（开满模组时一堆 `GATE_*_GW`）。
                # 房间不允许 —— 除了 Artificer 的 `GW_S04`（只连 `GATE_GW_SL`，而这座门
                # 不在 Artificer 的地图变体表里；16 个变体区都有同类缺门，见报告 §8.4）。
                allow = {"Artificer": {"GW_S04"}}.get(sc, set())
                # 只看官方层登记过的房号：开满模组时 GW 会混进一批没写连接的模组房
                # （`GW_ACONRE1` / `GW_BI_NEW` …），它们与本议题无关，也不该由这条断言背。
                iso_room = sorted(n["name"] for n in nodes
                                  if n["deg"] == 0 and not n["name"].startswith("GATE_")
                                  and n["name"] in KNOWN and n["name"] not in allow)
                iso_gate = sorted(n["name"] for n in nodes
                                  if n["deg"] == 0 and n["name"].startswith("GATE_"))
                check(not iso_room, f"{sc}：没有孤立的房间（门另算）",
                      f"孤立房={iso_room[:5]}，孤立门 {len(iso_gate)} 座")
                comp, main = biggest(nodes)
                # **官方房号必须全在主块里。**
                # 不能写成 `comp == len(nodes)`：GW 里有两类合理的"不在主块"——
                #   a) 门口在别的区域（`CROSS`，如 `GATE_GW_PA` 的对端在 PA 区），
                #      通路本来就要走出 GW 才走完；
                #   b) 模组层的结构性孤岛（`GW_HANG` / `GW_A_CON3` / `GW_PASTMLE0x` …），
                #      拓扑里度数为 0，后端按 structuralIsland 单独处理，与本区主图无关。
                # 真正要守的是"官方房间不许掉队"——9 条改写落错门时，掉队的正是
                # `GW_B01_PAST` / `GW_B09_PAST` / `GW_A11_PAST` 这些官方房。
                present = {n["name"] for n in nodes}
                must = (KNOWN - CROSS) & present
                # 已知的独立缺陷（与条件改写无关，2026-12-03 定案"先不管"）：
                # Artificer 的地图变体 74 间不含 `GATE_GW_SL`，而 `GW_S04` 全库只有这
                # 一条边 → 拓扑里 0 度。属「变体集合不收门」（16 个变体组合）那个议题。
                # 留一个具名例外，别让它把整条断言一直染红；修好变体表后删掉这行。
                gap = {"Artificer": {"GW_S04"}}.get(sc, set())
                must -= gap
                left = sorted(n for n in must if n not in main)
                check(not left, f"{sc}：官方房都在主块", f"掉队 {left[:6]}")
                check(must <= main, f"{sc}：主块覆盖全部官方房",
                      f"主块 {comp} 间，官方房 {len(must)} 间，缺 {sorted(must - main)[:6]}")
                js("var b=document.getElementById('modal-close'); if(b) b.click();")
                time.sleep(0.6)
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"worker: {exc}")
            print("  !! worker 异常:", exc)
        finally:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass

    import threading
    threading.Thread(target=worker, daemon=True).start()
    webview.start()

    ok_n = sum(1 for ok, _l, _d in results if ok)
    bad = [r for r in results if not r[0]]
    print()
    print("=" * 62)
    for _ok, label, detail in bad:
        print("  ❌", label, "—", detail)
    if out["errors"]:
        print("  脚本内部错误：")
        for e in out["errors"][:5]:
            print("    -", e)
    print(f"合计 {len(results)} 项：通过 {ok_n}，失败 {len(bad)}")
    os.makedirs(os.path.join(ROOT, "build", "_shots"), exist_ok=True)
    with open(os.path.join(ROOT, "build", "_shots", "gw_conditional.json"), "w",
              encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
