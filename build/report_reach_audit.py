"""A-08 存档对拍：用「同一战役、更高进度的另一份档」当真值，量闭包的误判。

为什么真值不靠玩家回忆
--------------------
闭包是确定性函数：同一份 (房集, 种子) 必得同一结果。所以"判错"只有一种可证实的形式：
**这份档说某间房不可达，但同一战役的另一份档里那间房被访问过**。管道是双向的、房间不会自己长出来，
所以"在别处访问过"就证明它可达 —— 这是唯一不需要人工的一条硬证据。

判定口径
--------
对每份**可信**存档 s、每个战役 c、每个区域 r：
    seeds(s,c,r)      = 该档里 r 的 ROOMSVISITED
    truth(c,r)        = 所有可信档里 r 的已访问房间之并集
    U(s,c,r)          = reachClosure 判为不可达的房间
    violation         = U ∩ truth            ← 真值说去过，闭包说走不到
    rate              = Σ|violation| / Σ|U|   ← 只在"判过"的条目上算（空种子/无邻接不算）

传送测试档（sav2）默认排除在真值之外：传送会让"本来走不到"的房间变成已访问，
把它算进真值，等于用人为输入去判工具错。

产物
----
build/_shots/reach_audit.json      每条案例 + 每条违规的归因
标准输出                            按战役汇总的误判率与违规明细

用法
----
    .venv/Scripts/python.exe build/report_reach_audit.py --probe
    .venv/Scripts/python.exe build/report_reach_audit.py
    .venv/Scripts/python.exe build/report_reach_audit.py --campaigns White,Saint,Winterend
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import webview

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "build", "_shots")
CAST = os.path.join(SHOTS, "reach_audit.json")
sys.path.insert(0, ROOT)

from core import save_io  # noqa: E402
from core.bridge import Api  # noqa: E402

TITLE = "RwSaveTool 对拍"

# 传送测试档：不进真值，也不参与审计（人为输入，不是工具的错）
UNTRUSTED_HINT = "sav2"


def discover(root: str) -> list[tuple[str, str, bool]]:
    """在 _test/ 下找存档文件。返回 [(标签, 路径, 是否可信)]，按路径排序。"""
    out: list[tuple[str, str, bool]] = []
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not re.fullmatch(r"sav\d*", fn):
                continue
            path = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(path) < 200 * 1024:      # 空槽约 1 KB，跳过
                    continue
            except OSError:
                continue
            parent = os.path.basename(dirpath)
            tag = fn if parent in ("_test", "") else parent.split("_")[0] + "/" + fn
            trusted = fn != UNTRUSTED_HINT
            out.append((tag, path, trusted))
    out.sort(key=lambda x: os.path.getmtime(x[1]))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(ROOT, "_test"),
                    help="存档所在目录（默认 _test/）")
    ap.add_argument("--campaigns", default="White,Saint,Winterend",
                    help="要审计的战役，逗号分隔；留空 = 所有出现过的战役")
    ap.add_argument("--probe", action="store_true", help="只列每份档里有哪些战役，不做审计")
    ap.add_argument("--timeout", type=float, default=240.0, help="单份档解析等待上限（秒）")
    args = ap.parse_args()

    saves = discover(args.root)
    if not saves:
        print("没找到存档。放到 _test/ 下（sav / sav2 / sav3 或带时间戳的备份目录）")
        return 2

    print("待处理存档：")
    for tag, path, trusted in saves:
        print(f"  {'[可信]  ' if trusted else '[不采信]'} {tag:28s} "
              f"{os.path.getsize(path) / 1024 / 1024:6.1f} MB  {path}")
    print()

    picked = {"path": saves[0][1]}
    api = Api()
    # 不弹对话框、也不写 config：直接把「选中的文件」交给 UI 的既有加载路径
    api.pick_save = lambda: save_io.read_save_file(picked["path"])

    with open(os.path.join(ROOT, "ui", "rw_gui.html"), encoding="utf-8") as fh:
        html = fh.read()
    window = webview.create_window(TITLE, html=html, js_api=api,
                                   width=1200, height=800, hidden=True)
    api.attach(window)

    errs: list[str] = []
    result: dict = {"saves": [], "cases": [], "errors": errs}

    def js(script, default=None):
        try:
            return window.evaluate_js(script)
        except Exception as exc:  # noqa: BLE001
            errs.append(f"{script[:70]}: {exc}")
            return default

    def loads(raw):
        try:
            return json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            return None

    # 「这份档加载完了吗」的指纹：战役数 : 区域条目数 : 已访问房间总数
    SIG = ("(function(){var bn=window.__rwTest&&window.__rwTest.baselineNumbers();"
           "if(!bn)return 'nr';var n=0,t=0;bn.forEach(function(c){"
           "(c.regions||[]).forEach(function(r){n++;t+=(r.visited||0);});});"
           "return bn.length+':'+n+':'+t;})()")

    def sig():
        return js(SIG)

    def wait_loaded(before: str, timeout: float) -> str:
        """等到指纹变了并稳住两次。解析 12 MB 要几秒，固定 sleep 会看心情。"""
        deadline = time.time() + timeout
        last, stable = None, 0
        while time.time() < deadline:
            cur = sig()
            if cur and cur != "nr" and cur != before:
                if cur == last:
                    stable += 1
                    if stable >= 2:
                        return cur
                else:
                    last, stable = cur, 0
            time.sleep(0.6)
        return last or ""

    def extract() -> dict:
        raw = js("JSON.stringify((function(){var bn=window.__rwTest.baselineNumbers()||[];"
                 "var o={};bn.forEach(function(c){var d=window.__rwTest.campaign(c.slugcat);"
                 "var regs={};((d&&d.regions)||[]).forEach(function(r){"
                 "regs[String(r.name).toUpperCase()]=(r.roomList||[]).map(String);});"
                 "o[c.slugcat]={regions:regs};});return o;})())")
        return loads(raw) or {}

    def worker():
        time.sleep(2.5)
        try:
            for _ in range(60):
                if js("document.querySelectorAll('#slot-list .slot').length > 0"):
                    break
                time.sleep(0.4)

            data: dict[str, dict] = {}
            prev = ""
            for tag, path, trusted in saves:
                picked["path"] = path
                js("document.getElementById('btn-open').click()")
                cur = wait_loaded(prev, args.timeout)
                if not cur:
                    errs.append(f"{tag}: 等不到解析完成")
                    continue
                prev = cur
                got = extract()
                data[tag] = got
                cats = sorted(got.keys())
                print(f"  {tag:26s} 战役 {len(cats):2d} 个  "
                      f"区域条目 {sum(len(v['regions']) for v in got.values()):3d}  "
                      f"{cats[:6]}{'…' if len(cats) > 6 else ''}")
                result["saves"].append({"tag": tag, "path": path, "trusted": trusted,
                                        "campaigns": cats})

            if args.probe:
                print("\n（--probe：只列战役，不审计）")
                return

            # 目标战役：命令行指定；留空 = 所有档里出现过的
            if args.campaigns.strip():
                targets = [x.strip() for x in args.campaigns.split(",") if x.strip()]
            else:
                seen = set()
                for tag, _p, _t in saves:
                    seen.update(data.get(tag, {}).keys())
                targets = sorted(seen)

            trusted_tags = [t for t, _p, ok in saves if ok and t in data]
            print("\n目标战役：", ", ".join(targets))
            print("真值来源（可信档）：", ", ".join(trusted_tags) or "（无）")
            print()

            # 真值：每个 (战役, 区域) 的已访问并集
            truth: dict[tuple[str, str], set[str]] = {}
            for tag in trusted_tags:
                for cat, body in data[tag].items():
                    for code, rooms in body["regions"].items():
                        key = (cat, code)
                        truth.setdefault(key, set()).update(x.upper() for x in rooms)

            sets_cache: dict[tuple[str, str], dict] = {}

            def room_sets(cat: str, code: str) -> dict:
                """当前 region_data 里这个区、这个战役的房集与邻接（判归因要用邻接）。"""
                key = (cat, code)
                if key not in sets_cache:
                    raw = js("JSON.stringify(window.__rwTest.roomSets(%s,%s,true))"
                             % (json.dumps(code), json.dumps(cat)))
                    obj = loads(raw) or {}
                    if obj.get("missing"):
                        sets_cache[key] = {"missing": True, "names": set(), "nbr": {}}
                    else:
                        sets_cache[key] = {
                            "missing": False,
                            "names": {str(n).upper() for n in obj.get("names") or []},
                            "nbr": {str(k).upper(): [str(x).upper() for x in (v or [])]
                                    for k, v in (obj.get("nbr") or {}).items()},
                        }
                return sets_cache[key]

            # 第 ④ 类「跨区进入」：每个 (档, 战役) 里这一局去过哪些区域，随 reach 一起传进去。
            # 不传的话闭包只做区内泛洪，会把「从隔壁穿门走进来」的房间判成不可达（A-08 的 2 条误判）。
            vcodes_by: dict[tuple[str, str], dict] = {}
            for tag in trusted_tags:
                for cat, body in data[tag].items():
                    vcodes_by[(tag, cat)] = {
                        code.upper(): 1 for code, rooms in body["regions"].items() if rooms
                    }

            for tag, path, trusted in saves:
                if not trusted:
                    print(f"  跳过 {tag}：传送测试档，不作真值也不参与审计")
                    continue
                for cat in targets:
                    body = data.get(tag, {}).get(cat)
                    if not body:
                        continue
                    for code, rooms in body["regions"].items():
                        seeds = [str(x) for x in rooms]
                        if not seeds:
                            continue
                        raw = js("JSON.stringify(window.__rwTest.reach(%s,%s,%s,%s))"
                                 % (json.dumps(code), json.dumps(cat), json.dumps(seeds),
                                    json.dumps(vcodes_by.get((tag, cat)) or {})))
                        got = loads(raw)
                        if not got or got.get("mode") != "filtered":
                            continue
                        unreach = [str(x).upper() for x in got.get("unreachableRooms") or []]
                        if not unreach:
                            continue
                        ref = truth.get((cat, code)) or set()
                        viol = sorted(set(unreach) & ref)
                        case = {
                            "save": tag, "cat": cat, "code": code,
                            "seeds": len(seeds), "total": got.get("total"),
                            "unreachable": len(unreach), "violations": len(viol),
                            "rooms": viol,
                            "sample": unreach[:10],
                            "crossSeeds": got.get("crossSeeds") or 0,
                        }
                        if viol:
                            info = room_sets(cat, code)
                            known = info["names"]
                            nbr = info["nbr"]
                            vset = set((vcodes_by.get((tag, cat)) or {}).keys())
                            own = code.upper()
                            detail = []
                            deferred = []
                            for room in viol:
                                if room.startswith("GATE_"):
                                    kind = "门节点"
                                elif "PAST" in room or "DREAM" in room:
                                    kind = "剧情/过去房"
                                elif known and room not in known:
                                    kind = "不在当前数据里"
                                else:
                                    # 邻接全指向门 ⇒ 这间房只能从别的区域穿门进来，
                                    # 区内泛洪永远走不到（跨区进入没建模），不算算法错。
                                    live = [x for x in nbr.get(room, []) if x in known]
                                    if not live or all(x.startswith("GATE_") for x in live):
                                        kind = "孤岛·只靠门连出去"
                                    else:
                                        kind = "图内房间·真候选"

                                # 「跨档能到」≠「本档能到」。闭包问的是后者：
                                # 如果这间房只能靠一扇门连出去，而那扇门的对端区域**本档没去过**，
                                # 那本档就是走不到，判它不可达没有错——只是别档后来走到了。
                                # 这类不算误判，单列成 deferred。对端去过的（已补种子）才可能真错。
                                gates = ([room] if room.startswith("GATE_")
                                         else [x for x in (nbr.get(room) or []) if x.startswith("GATE_")])
                                peers = set()
                                for g in gates:
                                    parts = g.split("_")
                                    if parts and parts[0] == "GATE":
                                        peers.update(parts[1:])
                                peers.discard(own)
                                if peers and not (peers & vset):
                                    kind = "跨区·本档未到过对端"
                                    deferred.append(room)

                                seen_in = [t for t in trusted_tags
                                           if room in {x.upper() for x in
                                                       (data[t].get(cat, {}).get("regions", {}).get(code) or [])}]
                                detail.append({"room": room, "kind": kind, "seenIn": seen_in})
                            case["detail"] = detail
                            case["deferred"] = len(deferred)
                            case["deferredRooms"] = deferred
                            case["violations"] = len(viol) - len(deferred)
                        result["cases"].append(case)

            cases = result["cases"]
            judged = sum(c["unreachable"] for c in cases)
            viol_n = sum(c["violations"] for c in cases)
            defer_n = sum(c.get("deferred") or 0 for c in cases)
            result["totals"] = {"cases": len(cases), "unreachable": judged,
                                "violations": viol_n, "deferred": defer_n,
                                "rate": (viol_n / judged) if judged else 0.0}

            print("=" * 78)
            print(f"{'战役':14s} {'条目':>4s} {'判不可达':>8s} {'违规':>4s} {'比例':>7s}")
            print("-" * 78)
            for cat in targets:
                sub = [c for c in cases if c["cat"] == cat]
                u = sum(c["unreachable"] for c in sub)
                v = sum(c["violations"] for c in sub)
                if not sub:
                    print(f"{cat:14s} {'—':>4s} {'（这份档里没有这个战役）':>8s}")
                    continue
                rate = (v / u * 100) if u else 0.0
                print(f"{cat:14s} {len(sub):4d} {u:8d} {v:4d} {rate:6.2f}%")
            print("-" * 78)
            rate = result["totals"]["rate"] * 100
            print(f"{'合计':14s} {len(cases):4d} {judged:8d} {viol_n:4d} {rate:6.2f}%")
            print("=" * 78)
            cross = sum(c.get("crossSeeds") or 0 for c in cases)
            cross_n = sum(1 for c in cases if (c.get("crossSeeds") or 0) > 0)
            print(f"第 ④ 类「跨区进入」补种子：{cross_n} 个案例用到，共 {cross} 扇门"
                  f"（对端区域这一局去过 → 该门算起点）")
            if defer_n:
                print(f"跨档差异（不算误判）：{defer_n} 间 —— 只能靠门连出去，"
                      f"而那扇门的对端区域**本档没去过**")
            print("=" * 78)

            bad = [c for c in cases if c["violations"]]
            if bad:
                print("\n违规明细（真值说去过，闭包说走不到）：")
                for c in sorted(bad, key=lambda x: -x["violations"]):
                    kinds: dict[str, int] = {}
                    for d in c.get("detail") or []:
                        kinds[d["kind"]] = kinds.get(d["kind"], 0) + 1
                    print(f"  {c['cat']:12s} {c['code']:5s} {c['save']:22s} "
                          f"{c['violations']}/{c['unreachable']}  " +
                          " ".join(f"{k}×{v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])))
                    for d in (c.get("detail") or [])[:6]:
                        seen = ",".join(d.get("seenIn") or [])
                        print(f"      - {d['room']:22s} {d['kind']:20s} 在 {seen} 里去过")
            else:
                print("\n没有违规：所有「真值说去过」的房间，闭包都判为可达。")

            dq = [c for c in cases if c.get("deferred")]
            if dq:
                print("\n跨档差异（本档没到过对端区域，判不可达是对的，不算误判）：")
                for c in dq:
                    print(f"  {c['cat']:12s} {c['code']:5s} {c['save']:22s} "
                          f"{c['deferred']} 间：{', '.join(c['deferredRooms'][:4])}")
        except Exception as exc:  # noqa: BLE001
            errs.append(f"worker: {exc}")
        finally:
            try:
                os.makedirs(SHOTS, exist_ok=True)
                with open(CAST, "w", encoding="utf-8") as fh:
                    json.dump(result, fh, ensure_ascii=False, indent=1)
                print(f"\n完整结果 → {os.path.relpath(CAST, ROOT)}")
            except Exception:  # noqa: BLE001
                pass
            try:
                window.destroy()
            except Exception:  # noqa: BLE001
                pass

    import threading
    threading.Thread(target=worker, daemon=True).start()
    webview.start()

    if errs:
        print("\n--- 脚本告警 ---")
        for e in errs:
            print("  " + e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
